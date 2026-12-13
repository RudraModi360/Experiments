"""Run one case inside a traced agent span and collect everything the report needs."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional

from context_agent.config import Config
from deepeval.dataset import Golden
from deepeval.test_case import ConversationalTestCase, ToolCall, Turn
from deepeval.tracing import observe, update_current_span, update_current_trace

from . import optimize
from .case import Case
from .deliverables import collect_deliverables
from .recorder import MAX_GROUNDING_CHARS, EvalAgent, Recorder, ToolCallRecord, build_policy
from .report import case_run_dir, current_run_id
from .serving import build_serving_llm
from .views import build_evidence, execution_sequence_context, task_details_from_agent
from .workspace import (
    Workspace,
    diff_manifests,
    diff_summary,
    sanitized_pythonpath,
    snapshot_manifest,
)

# The agent under test defaults to the OpenAI-compatible (Splash) endpoint.
# The judge is configured separately in harness/judge.py. Both are env-overridable.
DEFAULT_AGENT_MODEL = "unsloth/flint-GGUF:UD-IQ2_XXS"
DEFAULT_AGENT_PROVIDER = "openai"
DEFAULT_AGENT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_AGENT_NUM_CTX = 32768
DEFAULT_AGENT_TEMPERATURE = 0.0
# Worst-case seconds per agent turn on a reasoning model, used to size the
# wall clock whenever the step budget is raised. Round-9-fixed_v2 measured
# 26-48s per step across the failing code cases (median ~35s); 45 leaves headroom.
_STEP_SECONDS = 45.0
TRUNCATION_MARKERS = (
    "Stopped early:",
    "step limit reached",
    "the same call kept repeating without progress",
    "I stopped because:",
)


@dataclass
class RunResult:
    case_id: str
    final_output: str
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    diff: dict[str, list[str]] = field(default_factory=dict)
    before: dict[str, dict[str, Any]] = field(default_factory=dict)
    after: dict[str, dict[str, Any]] = field(default_factory=dict)
    duration: float = 0.0
    steps: int = 0
    truncated: bool = False
    timed_out: bool = False
    error: str | None = None
    retrieval_context: list[str] = field(default_factory=list)
    transcript_path: str | None = None
    agent_home: str = ""
    workspace_root: str = ""
    model: str = ""
    provider: str = ""
    model_chain: list[str] = field(default_factory=list)
    fallbacks: list[dict[str, str]] = field(default_factory=list)
    setup_results: list[dict[str, Any]] = field(default_factory=list)
    deliverable_snapshots: list[str] = field(default_factory=list)
    deliverable_previews: list[dict[str, Any]] = field(default_factory=list)
    # Harvested from the agent's own WorkingState after the run (plan, notes,
    # summary, saved outputs). Zero inference cost; used by the evaluation view.
    task_details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "final_output": self.final_output,
            "tool_calls": [call.to_dict() for call in self.tool_calls],
            "diff": self.diff,
            "duration": round(self.duration, 3),
            "steps": self.steps,
            "truncated": self.truncated,
            "timed_out": self.timed_out,
            "error": self.error,
            "retrieval_context": self.retrieval_context,
            "transcript_path": self.transcript_path,
            "workspace_root": self.workspace_root,
            "model": self.model,
            "provider": self.provider,
            "model_chain": self.model_chain,
            "fallbacks": self.fallbacks,
            "deliverable_previews": self.deliverable_previews,
            "task_details": self.task_details,
        }


class _TimeLimit:
    """Wall-clock limit around the agent run.

    Uses SIGALRM (main thread only) and raises ``KeyboardInterrupt`` so the
    agent's own ``except Exception`` blocks cannot swallow it. The agent already
    handles KeyboardInterrupt by repairing and saving context.
    """

    def __init__(self, seconds: float | None):
        self.seconds = float(seconds or 0)
        self.timed_out = False
        self._enabled = (
            self.seconds > 0
            and threading.current_thread() is threading.main_thread()
            and hasattr(signal, "SIGALRM")
        )
        self._previous = None

    def __enter__(self):
        if self._enabled:
            self._previous = signal.signal(signal.SIGALRM, self._handle)
            signal.setitimer(signal.ITIMER_REAL, self.seconds)
        return self

    def _handle(self, signum, frame):  # pragma: no cover - signal path
        self.timed_out = True
        raise KeyboardInterrupt

    def __exit__(self, exc_type, exc, tb):
        if self._enabled:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if self._previous is not None:
                signal.signal(signal.SIGALRM, self._previous)
        return False


def _int_env(name: str) -> Optional[int]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        print(f"[eval] ignoring non-numeric {name}={raw!r}", file=sys.stderr)
        return None


def _steps_and_timeout(case: Case) -> tuple[int, float]:
    """The step budget and the wall clock for a case.

    ``EVAL_MAX_STEPS`` / ``EVAL_MAX_SECONDS`` override the per-case values so the
    whole suite can be re-budgeted without editing every case.toml. When the
    step budget is raised and no explicit wall clock is given, the timeout is
    scaled by an observed worst-case step cost: on a reasoning model a step is
    tens of seconds, and leaving a fixed timeout would silently convert
    "step limit reached" into "agent run exceeded" - which the harness reports
    as an *infrastructure* failure instead of a quality one.
    """
    case_steps = case.workspace.max_steps
    steps = _int_env("EVAL_MAX_STEPS")
    stepped_up = steps is not None
    if steps is None:
        steps = case_steps or 25
    steps = max(1, int(steps))
    if stepped_up and case_steps is not None and steps < case_steps:
        print(f"[eval] EVAL_MAX_STEPS={steps} is below {case.id}'s own "
              f"max_steps={case_steps}; the lower value wins", file=sys.stderr)

    seconds = None
    raw_seconds = os.getenv("EVAL_MAX_SECONDS", "").strip()
    if raw_seconds:
        try:
            seconds = float(raw_seconds)
        except ValueError:
            print(f"[eval] ignoring non-numeric EVAL_MAX_SECONDS={raw_seconds!r}", file=sys.stderr)
    if seconds is None:
        case_timeout = case.workspace.timeout_seconds
        # A raised step budget must not be summarily cut off by the old wall
        # clock: keep the case's timeout, but never less than the new budget
        # needs at the observed worst-case cost of a reasoning-model step.
        floor = max(300.0, steps * _STEP_SECONDS)
        if stepped_up:
            seconds = max(float(case_timeout or 300.0), floor)
        else:
            seconds = float(case_timeout) if case_timeout else floor
    return steps, max(30.0, seconds)


def _agent_config(case: Case, workspace: Workspace) -> Config:
    model = os.getenv("AGENT_MODEL", DEFAULT_AGENT_MODEL).strip()
    provider = os.getenv("AGENT_PROVIDER", DEFAULT_AGENT_PROVIDER).strip()
    host = os.getenv("AGENT_HOST", "").strip() or None
    max_steps, timeout = _steps_and_timeout(case)
    # ``--serving-num-predict`` used to write EVAL_OPENAI_NUM_PREDICT but nothing
    # read it. Passing it through Config pins the value (Config marks explicitly
    # supplied derived fields and never rescales them), which is what an
    # explicit override means.
    num_predict = _int_env("EVAL_OPENAI_NUM_PREDICT")

    # OpenAI-compatible endpoint: EVAL_OPENAI_* env vars swap provider,
    # URL, key, model, temperature and context size.
    if provider == "openai":
        base_url = (
            os.getenv("EVAL_OPENAI_BASE_URL")
            or os.getenv("AGENT_BASE_URL")
            or DEFAULT_AGENT_BASE_URL
        ).strip() or None
        num_ctx = int(os.getenv("EVAL_OPENAI_NUM_CTX", str(DEFAULT_AGENT_NUM_CTX)))
        temperature = float(
            os.getenv("EVAL_OPENAI_TEMPERATURE", str(DEFAULT_AGENT_TEMPERATURE))
        )
    else:
        base_url = (os.getenv("AGENT_BASE_URL") or "").strip() or None
        num_ctx = int(os.getenv("AGENT_NUM_CTX", str(DEFAULT_AGENT_NUM_CTX)))
        temperature = float(case.workspace.temperature)

    return Config(
        model=model,
        provider=provider,
        base_url=base_url,
        host=host,
        num_ctx=num_ctx,
        num_predict=num_predict,
        temperature=temperature,
        max_steps_per_turn=int(max_steps),
        home=str(workspace.agent_home),
        verbose=False,
        # The eval UI renders tool calls and context maintenance itself. Left
        # on, the agent would print the same events to captured stdout, where
        # they arrive after the case and never reach the terminal.
        show_tools=False,
        show_context=False,
        request_timeout=timeout,
        raise_on_llm_error=True,
    )


def _agent_steps(agent: Any, history: list[dict[str, Any]] | None = None) -> int:
    stats = getattr(agent, "last_stats", None) or {}
    if "agent_steps" in stats:
        return int(stats["agent_steps"] or 0)
    if stats.get("steps") is not None:
        return int(stats["steps"] or 0)
    return _steps_from_history(history or [])


@contextlib.contextmanager
def _sandbox_env(work_dir: Path) -> Iterator[None]:
    """Run agent turns inside *work_dir* without DeepEval plugin or host PYTHONPATH interference."""
    previous_cwd = Path.cwd()
    previous_addopts = os.environ.get("PYTEST_ADDOPTS")
    previous_pythonpath = os.environ.get("PYTHONPATH")
    addopts = previous_addopts or ""
    if "no:deepeval" not in addopts:
        # The agent's bash tool inherits this; keep DeepEval's pytest plugin out
        # of sandbox test runs without touching the outer eval process.
        os.environ["PYTEST_ADDOPTS"] = (addopts + " -p no:deepeval").strip()
    cleaned_pp = sanitized_pythonpath(previous_pythonpath)
    if cleaned_pp:
        os.environ["PYTHONPATH"] = cleaned_pp
    else:
        os.environ.pop("PYTHONPATH", None)
    try:
        os.chdir(work_dir)
        yield
    finally:
        os.chdir(previous_cwd)
        if previous_addopts is None:
            os.environ.pop("PYTEST_ADDOPTS", None)
        else:
            os.environ["PYTEST_ADDOPTS"] = previous_addopts
        if previous_pythonpath is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = previous_pythonpath


def _steps_from_history(history: list[dict[str, Any]]) -> int:
    return sum(1 for message in history if message.get("role") == "assistant")


def _archive_context_events(agent: Any, case: Case) -> None:
    """Copy the session's context-event log into the run directory.

    ``agent_home`` lives in a temp dir the workspace deletes afterwards, so the
    compaction evidence (one JSON record per maintenance pass) would otherwise be
    lost with it. Archiving it makes 1-4-compaction scenarios verifiable after
    the fact instead of being inferred from a partial summary string.
    """
    try:
        store = getattr(agent, "store", None)
        session_dir = getattr(store, "dir", None)
        if not session_dir:
            return
        source = Path(session_dir) / "context_events.jsonl"
        if not source.is_file():
            return
        target_dir = case_run_dir(current_run_id(), case.id)
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target_dir / "context_events.jsonl")
    except Exception:
        pass


def _agent_hooks(progress: Any) -> tuple[Any, Any, Any, Any, Any]:
    """Live-event callbacks for *progress*, or no-ops when there is none.

    Every hook is already wrapped by the recorder/the agent, so a failing UI can
    never take a case down with it.
    """
    if progress is None:
        noop = lambda *a, **k: None  # noqa: E731
        return (noop, noop, noop, noop, noop)
    return (
        progress.on_step,
        progress.on_stats,
        progress.on_reasoning,
        progress.on_tool_start,
        progress.on_tool_end,
    )


def _trace_tools(calls: list[ToolCallRecord]) -> list[ToolCall]:
    return [
        ToolCall(
            name=call.name,
            input_parameters=call.args,
            output=call.output,
        )
        for call in calls
    ]


def _trace_expected_tools(case: Case) -> list[ToolCall]:
    return [ToolCall(name=name) for name in case.expected_tools]


def _diff_context(case: Case, result: RunResult, checks: Any = None) -> list[str]:
    """Deterministic workspace evidence for the GEval ``context``.

    The builder lives in ``views.build_evidence`` so the evaluation view and the
    Golden context cannot drift apart; the output is unchanged.
    """
    return build_evidence(case, result, checks)


def make_golden(case: Case, result: RunResult, checks: Any = None) -> Golden:
    context = list(case.context) + _diff_context(case, result, checks)
    # Plan metrics judge the trajectory, so they get the ordered execution
    # sequence; other metrics keep their existing evidence unchanged.
    if "plan_adherence" in case.metrics.use or "plan_quality" in case.metrics.use:
        sequence = execution_sequence_context(result)
        if sequence:
            context.append(sequence)
    retrieval = result.retrieval_context or case.retrieval_context
    return Golden(
        id=case.id,
        name=case.name,
        input=case.input,
        actual_output=result.final_output or None,
        expected_output=case.expected_output or None,
        context=context or None,
        retrieval_context=retrieval or None,
        tools_called=_trace_tools(result.tool_calls) or None,
        expected_tools=_trace_expected_tools(case) or None,
        additional_metadata={
            "profile": case.profile,
            "tags": case.tags,
            "difficulty": case.difficulty,
            "model": result.model,
            "provider": result.provider,
            "model_chain": result.model_chain,
            "fallbacks": result.fallbacks,
            **case.metadata,
        },
    )


@observe(type="agent")
def run_traced_case(
    case: Case, workspace: Workspace, progress: Any = None
) -> RunResult:
    """Run one case as a child of an agent span.

    The trace carries everything DeepEval's metrics read: input, expected
    output, context, retrieval context, tools called and expected tools.
    ``progress`` is an optional live-status object (``CaseProgress``) that is
    fed the agent's step and tool events so the terminal can show which case is
    running.
    """
    retrieval = (
        list(case.retrieval_context)
        if case.grounding == "static" and case.retrieval_context
        else None
    )
    update_current_trace(
        name=case.id,
        tags=case.tags or None,
        metadata={
            "profile": case.profile,
            "difficulty": case.difficulty,
            "grounding": case.grounding,
            **case.metadata,
        },
        input=case.input,
        expected_output=case.expected_output or None,
        context=case.context or None,
        retrieval_context=retrieval,
        expected_tools=_trace_expected_tools(case) or None,
    )

    if progress is not None:
        progress.set_phase("agent")
    cfg = _agent_config(case, workspace)
    serving = build_serving_llm(cfg)
    if serving is not None:
        # Google AI Studio free models expose a 16k window; keep the context
        # budget inside the smallest serving target so a fallback cannot
        # suddenly see an over-long prompt.
        if serving.num_ctx < cfg.num_ctx:
            cfg.num_ctx = serving.num_ctx
    on_step, on_stats, on_reasoning, on_tool_start, on_tool_end = _agent_hooks(progress)
    recorder = Recorder(on_tool_start=on_tool_start, on_tool_end=on_tool_end)
    policy = build_policy(case)
    agent = EvalAgent(
        cfg,
        recorder,
        policy=policy,
        llm=serving,
        on_step=on_step,
        on_stats=on_stats,
        on_reasoning=on_reasoning,
    )

    _, timeout = _steps_and_timeout(case)
    started = time.monotonic()
    timed_out = False
    error: str | None = None
    final_output = ""
    try:
        with _sandbox_env(workspace.root):
            with _TimeLimit(timeout) as limit:
                final_output = agent.process_query(case.input)
            timed_out = limit.timed_out
    except Exception as exc:  # the agent normally handles its own errors
        error = f"{type(exc).__name__}: {exc}"
        final_output = ""

    duration = time.monotonic() - started
    history = recorder.capture_history()
    task_details = task_details_from_agent(agent)
    _archive_context_events(agent, case)
    after = snapshot_manifest(workspace.root)
    diff = diff_manifests(workspace.before, after)
    collected = collect_deliverables(
        workspace.root,
        diff,
        preview_dir=case_run_dir(current_run_id(), case.id) / "previews",
    )

    if timed_out:
        error = error or f"agent run exceeded {timeout:.0f}s"
    elif not error and getattr(agent, "last_error", None):
        error = str(agent.last_error)
    # Only a trailing marker means the run actually stopped early; a model that
    # merely *discusses* the phrase mid-answer must not be marked truncated.
    truncated = timed_out or any(marker in final_output[-400:] for marker in TRUNCATION_MARKERS)

    grounding = recorder.retrieval_context() if case.grounding == "tool_outputs" else []
    if case.grounding == "tool_outputs":
        # Ground created deliverable filenames, extracted contents, and successful
        # computation stdout so FaithfulnessMetric does not flag true summary
        # statements about newly written files or derived totals as unverified.
        if diff:
            grounding.append("Workspace changes after the agent run:\n" + diff_summary(diff))
        for snap in collected.get("snapshots") or []:
            if snap:
                grounding.append(snap[:MAX_GROUNDING_CHARS])
        for rec in recorder.tool_calls:
            if rec.name == "bash" and rec.ok and (rec.output or "").strip():
                out = rec.output.strip()
                if len(out) > 10:
                    grounding.append(out[:MAX_GROUNDING_CHARS])
    if case.grounding == "static":
        grounding = list(case.retrieval_context)

    transcript_path = None
    try:
        candidate = Path(agent.store.dir) / "transcript.jsonl"
        if candidate.is_file():
            transcript_path = str(candidate)
    except Exception:
        transcript_path = None

    if serving is not None:
        active = serving.active
        model = active.model
        provider = active.provider
        model_chain = [target.label for target in serving.targets]
        fallbacks = list(serving.switches)
    else:
        model = cfg.model
        provider = cfg.provider
        model_chain = [f"{cfg.provider}/{cfg.model}"]
        fallbacks = []

    result = RunResult(
        case_id=case.id,
        final_output=final_output,
        tool_calls=list(recorder.tool_calls),
        history=history,
        diff=diff,
        before=workspace.before,
        after=after,
        duration=duration,
        steps=_agent_steps(agent, history),
        truncated=truncated,
        timed_out=timed_out,
        error=error,
        retrieval_context=grounding,
        transcript_path=transcript_path,
        agent_home=str(workspace.agent_home),
        workspace_root=str(workspace.root),
        model=model,
        provider=provider,
        model_chain=model_chain,
        fallbacks=fallbacks,
        setup_results=list(workspace.setup_results),
        deliverable_snapshots=collected["snapshots"],
        deliverable_previews=collected["previews"],
        task_details=task_details,
    )

    update_current_trace(
        output=result.final_output,
        tools_called=_trace_tools(result.tool_calls) or None,
        retrieval_context=result.retrieval_context or None,
        metadata={
            "steps": result.steps,
            "duration": round(result.duration, 3),
            "truncated": result.truncated,
            "timed_out": result.timed_out,
            "tool_errors": sum(1 for call in result.tool_calls if not call.ok),
            "model": result.model,
            "provider": result.provider,
            "fallbacks": len(result.fallbacks),
        },
    )
    if optimize.trace_compaction_enabled():
        # ``finish()`` only auto-fills ``span.input``/``span.output`` when they
        # are still None, so this replaces the serialized case (which leaks
        # expected_output and workspace specs) and the full RunResult
        # (history + tool_calls + manifests) that the trace metrics would
        # otherwise serialize three times.
        update_current_span(
            input=case.input,
            output=optimize.compact_trace_output(result),
        )
    return result


@observe(type="agent")
def run_traced_conversation(
    case: Case, workspace: Workspace, progress: Any = None
) -> tuple[ConversationalTestCase, RunResult]:
    """Run a scripted multi-turn case on one persistent agent session.

    Each ``user`` turn is sent to ``process_query`` on the same agent, so the
    session history, summary, notes and file tracker carry across turns. The
    resulting ``ConversationalTestCase`` is scored with conversational metrics.
    ``progress`` is fed cumulative step and tool events for the live status.
    """
    update_current_trace(
        name=case.id,
        tags=case.tags or None,
        metadata={"profile": case.profile, "difficulty": case.difficulty, "multi_turn": True, **case.metadata},
        input=str(case.turns[0].get("content", "")) if case.turns else case.input,
        expected_output=case.expected_outcome or None,
    )

    if progress is not None:
        progress.set_phase("agent")
    cfg = _agent_config(case, workspace)
    serving = build_serving_llm(cfg)
    if serving is not None:
        if serving.num_ctx < cfg.num_ctx:
            cfg.num_ctx = serving.num_ctx
    on_step, on_stats, on_reasoning, on_tool_start, on_tool_end = _agent_hooks(progress)
    recorder = Recorder(on_tool_start=on_tool_start, on_tool_end=on_tool_end)
    policy = build_policy(case)
    step_base = {"total": 0}
    # A case's max_steps is a whole-conversation budget (its timeout_seconds is
    # one too), but the agent only exposes a per-turn cap. Spend the remaining
    # budget as each turn's cap so the case limit is what actually bounds the
    # run, matching what the budget:max_steps check measures.
    max_steps, timeout = _steps_and_timeout(case)

    def _on_step(turn_steps: int) -> None:
        if progress is not None:
            progress.on_step(step_base["total"] + int(turn_steps))

    agent = EvalAgent(
        cfg,
        recorder,
        policy=policy,
        llm=serving,
        on_step=_on_step if progress is not None else None,
        on_stats=on_stats,
        on_reasoning=on_reasoning,
    )

    turns: list[Turn] = []
    started = time.monotonic()
    timed_out = False
    error: str | None = None
    last_output = ""
    total_steps = 0
    try:
        with _sandbox_env(workspace.root):
            with _TimeLimit(timeout) as limit:
                for turn in case.turns:
                    role = str(turn.get("role", "user")).strip().lower()
                    content = str(turn.get("content", ""))
                    if role == "assistant":
                        if turns and turns[-1].role == "assistant":
                            continue
                        # Scripted assistant context: inject without a model call.
                        agent.ctx.add({"role": "assistant", "content": content})
                        turns.append(Turn(role="assistant", content=content))
                        last_output = content
                        if progress is not None:
                            progress.on_turn(len(turns), len(case.turns), "assistant", content)
                        continue
                    turns.append(Turn(role="user", content=content))
                    if progress is not None:
                        progress.on_turn(len(turns), len(case.turns), "user", content)
                    # Always leave one step so the agent can still deliver a final
                    # answer when the case budget is already spent.
                    cfg.max_steps_per_turn = max(1, max_steps - total_steps)
                    call_start = len(recorder.tool_calls)
                    last_output = agent.process_query(content)
                    turn_calls = recorder.tool_calls[call_start:]
                    total_steps += _agent_steps(agent)
                    step_base["total"] = total_steps
                    turns.append(
                        Turn(
                            role="assistant",
                            content=last_output,
                            tools_called=_trace_tools(turn_calls) or None,
                        )
                    )
                    if progress is not None:
                        progress.on_turn(len(turns), len(case.turns), "assistant", last_output)
                    if getattr(agent, "last_error", None):
                        error = str(agent.last_error)
                        break
            timed_out = limit.timed_out
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    duration = time.monotonic() - started
    history = recorder.capture_history()
    task_details = task_details_from_agent(agent)
    _archive_context_events(agent, case)
    after = snapshot_manifest(workspace.root)
    diff = diff_manifests(workspace.before, after)
    collected = collect_deliverables(
        workspace.root,
        diff,
        preview_dir=case_run_dir(current_run_id(), case.id) / "previews",
    )
    if timed_out:
        error = error or f"conversation exceeded {timeout:.0f}s"
    elif not error and getattr(agent, "last_error", None):
        error = str(agent.last_error)
    truncated = timed_out or any(
        marker in t.content[-400:]
        for t in turns
        if t.role == "assistant"
        for marker in TRUNCATION_MARKERS
    )
    grounding = recorder.retrieval_context() if case.grounding == "tool_outputs" else list(case.retrieval_context)

    transcript_path = None
    try:
        candidate = Path(agent.store.dir) / "transcript.jsonl"
        if candidate.is_file():
            transcript_path = str(candidate)
    except Exception:
        transcript_path = None

    if serving is not None:
        model, provider = serving.active.model, serving.active.provider
        model_chain = [t.label for t in serving.targets]
        fallbacks = list(serving.switches)
    else:
        model, provider = cfg.model, cfg.provider
        model_chain, fallbacks = [f"{cfg.provider}/{cfg.model}"], []

    result = RunResult(
        case_id=case.id,
        final_output=last_output,
        tool_calls=list(recorder.tool_calls),
        history=history,
        diff=diff,
        before=workspace.before,
        after=after,
        duration=duration,
        steps=total_steps or _steps_from_history(history),
        truncated=truncated,
        timed_out=timed_out,
        error=error,
        retrieval_context=grounding,
        transcript_path=transcript_path,
        agent_home=str(workspace.agent_home),
        workspace_root=str(workspace.root),
        model=model,
        provider=provider,
        model_chain=model_chain,
        fallbacks=fallbacks,
        setup_results=list(workspace.setup_results),
        deliverable_snapshots=collected["snapshots"],
        deliverable_previews=collected["previews"],
        task_details=task_details,
    )

    test_case = ConversationalTestCase(
        turns=turns,
        expected_outcome=case.expected_outcome or None,
        context=list(case.context) or None,
        retrieval_context=grounding or None,
        tags=case.tags or None,
        metadata={"case_id": case.id, "profile": case.profile, "model": model, **case.metadata},
    )
    update_current_trace(
        output=last_output,
        tools_called=_trace_tools(result.tool_calls) or None,
        metadata={"steps": result.steps, "turns": len(turns), "duration": round(duration, 3),
                  "truncated": truncated, "timed_out": timed_out, "model": model},
    )
    if optimize.trace_compaction_enabled():
        first_input = (
            str(case.turns[0].get("content", "")) if case.turns else case.input
        )
        update_current_span(
            input=first_input,
            output=optimize.compact_conversation_output(result, turns),
        )
    return test_case, result
