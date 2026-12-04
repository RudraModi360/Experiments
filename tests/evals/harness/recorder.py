"""Instrumentation that records tool calls and emits DeepEval tool spans.

The application code is untouched: the harness subclasses ``Toolbox`` and
``IntelligentAgent`` and swaps in a recording toolbox after construction. Each
tool call becomes a child span of the active agent span, which is what
``StepEfficiencyMetric`` and ``ToolCorrectnessMetric`` read.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from context_agent.agent import IntelligentAgent
from context_agent.tools.registry import Toolbox
from context_agent.tools.result import ToolResult
from deepeval.tracing import observe, update_current_span

from . import optimize

GROUNDING_TOOLS = {"read_file", "search_text", "web_search", "fetch_url"}
MAX_GROUNDING_ITEMS = 20
MAX_GROUNDING_CHARS = 2000


def _max_grounding_items() -> int:
    """Current cap; ``EVAL_MAX_GROUNDING_ITEMS`` can lower it for tight quotas.

    Defaults to the historical 20, so behaviour is unchanged unless set.
    """
    try:
        return max(1, int(os.getenv("EVAL_MAX_GROUNDING_ITEMS", str(MAX_GROUNDING_ITEMS))))
    except ValueError:
        return MAX_GROUNDING_ITEMS


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return str(value)


@dataclass
class ToolCallRecord:
    name: str
    args: dict[str, Any]
    output: str
    ok: bool = True
    meta: dict[str, Any] = field(default_factory=dict)
    duration: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "args": _jsonable(self.args),
            "output": self.output,
            "ok": self.ok,
            "meta": _jsonable(self.meta),
            "duration": round(self.duration, 4),
        }


@dataclass
class ToolPolicy:
    allow: set[str] = field(default_factory=set)
    deny: set[str] = field(default_factory=set)
    network: bool = False
    bash: bool = True

    def allows(self, name: str) -> bool:
        if name in self.deny:
            return False
        if name == "bash" and not self.bash:
            return False
        if name in {"web_search", "fetch_url"} and not self.network:
            return False
        if self.allow and name not in self.allow:
            return False
        return True


def build_policy(case) -> ToolPolicy:
    spec = case.workspace
    return ToolPolicy(
        allow=set(spec.allow_tools),
        deny=set(spec.deny_tools),
        network=bool(spec.network),
        bash=bool(spec.bash),
    )


class Recorder:
    """Collects the agent's observable behavior for checks and reports.

    The optional callbacks feed a live UI (``progress.CaseProgress``): a tool
    call is announced when it starts and reported again when it finishes, this
    time with the *final* result - the agent's loop guard can flip a call to
    blocked/failed after the toolbox already returned. Progress reporting must
    never break a case, so every callback is wrapped.
    """

    def __init__(
        self,
        on_tool_start: Callable[[str, Any], None] | None = None,
        on_tool_end: Callable[[str, Any, bool, float, str], None] | None = None,
    ) -> None:
        self.tool_calls: list[ToolCallRecord] = []
        self.history: list[dict[str, Any]] = []
        self.agent: IntelligentAgent | None = None
        self.on_tool_start = on_tool_start
        self.on_tool_end = on_tool_end

    def _emit(self, callback: Callable | None, *args: Any) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            # Progress reporting must never break a case.
            pass

    def record(self, name: str, args: Any, result: ToolResult, duration: float) -> None:
        self.tool_calls.append(
            ToolCallRecord(
                name=name,
                args=args if isinstance(args, dict) else {"value": args},
                output=result.text,
                ok=bool(result.ok),
                meta=dict(result.meta or {}),
                duration=duration,
            )
        )

    def tool_started(self, name: str, args: Any) -> None:
        self._emit(self.on_tool_start, name, args)

    def tool_result(self, name: str, args: Any, result: ToolResult) -> None:
        """Report the final state of a tool call (after repair / loop guard)."""
        if not self.tool_calls or self.tool_calls[-1].name != name:
            return
        record = self.tool_calls[-1]
        self._emit(self.on_tool_end, name, record.args, bool(result.ok),
                   float(record.duration), str(result.text or ""))

    def tool_failed(self, name: str, args: Any, error: BaseException) -> None:
        """A tool call raised before producing a result (nothing is recorded)."""
        self._emit(self.on_tool_end, name, args, False, 0.0,
                   f"{type(error).__name__}: {error}")

    def sync_last(self, name: str, result: ToolResult) -> None:
        if self.tool_calls and self.tool_calls[-1].name == name:
            self.tool_calls[-1].output = result.text
            self.tool_calls[-1].ok = bool(result.ok)

    def attach(self, agent: IntelligentAgent) -> None:
        self.agent = agent

    def capture_history(self) -> list[dict[str, Any]]:
        if self.agent is not None:
            try:
                self.history = [
                    self.agent.ctx.public(message) for message in self.agent.ctx.history
                ]
            except Exception:
                self.history = []
        return self.history

    def retrieval_context(self) -> list[str]:
        """Build grounding context from what the agent actually read."""
        seen: set[str] = set()
        items: list[str] = []
        for record in self.tool_calls:
            if record.name not in GROUNDING_TOOLS or not record.ok:
                continue
            text = (record.output or "").strip()
            if not text:
                continue
            digest = text[:200]
            if digest in seen:
                continue
            seen.add(digest)
            items.append(text[:MAX_GROUNDING_CHARS])
            if len(items) >= _max_grounding_items():
                break
        return items


def make_traced_runner(toolbox: Toolbox):
    """Return a tool runner that creates one child span per call.

    The closure keeps the non-serializable toolbox out of the span arguments;
    the span receives only the tool name, arguments and output. With
    ``EVAL_JUDGE_OPTIMIZE`` the span payload is bounded: the recorded
    ``ToolCallRecord`` (used by reports, checks and ``ToolCorrectness``) keeps
    the full data, only the judge-facing trace is trimmed.
    """
    compact = optimize.trace_compaction_enabled()

    @observe(type="tool")
    def run(name: str, args: Any, cap: int) -> ToolResult:
        result = Toolbox.run(toolbox, name, args, cap)
        update_current_span(
            name=name,
            input=(
                optimize.compact_tool_input(name, args)
                if compact
                else _jsonable(args)
            ),
            output=(
                optimize.compact_tool_output(name, result.text)
                if compact
                else result.text
            ),
            metadata={"ok": bool(result.ok), **_jsonable(result.meta or {})},
        )
        return result

    return run


class RecordingToolbox(Toolbox):
    """A Toolbox that filters tools by policy and records every call."""

    def __init__(self, cfg, files, state, store, *, recorder: Recorder, policy: ToolPolicy):
        super().__init__(cfg, files, state, store)
        self.recorder = recorder
        self.policy = policy

        allowed = {
            schema["function"]["name"]
            for schema in self.schemas
            if policy.allows(schema["function"]["name"])
        }
        self.schemas = [
            schema for schema in self.schemas
            if schema["function"]["name"] in allowed
        ]
        self._params = {name: value for name, value in self._params.items() if name in allowed}
        self._handlers = {name: value for name, value in self._handlers.items() if name in allowed}
        self._traced_run = make_traced_runner(self)

    def run(self, name: str, args: Any, cap: int) -> ToolResult:
        if not self.policy.allows(name):
            result = ToolResult(
                f"Tool '{name}' is disabled for this evaluation. "
                f"Available: {', '.join(sorted(self._handlers))}",
                ok=False,
            )
            self.recorder.tool_started(name, args)
            self.recorder.record(name, args, result, 0.0)
            return result
        self.recorder.tool_started(name, args)
        started = time.monotonic()
        try:
            result = self._traced_run(name, args, cap)
        except Exception as exc:
            # Nothing is recorded here (the agent turns this into its own error
            # path), but the live UI still has to close the open call.
            self.recorder.tool_failed(name, args, exc)
            raise
        self.recorder.record(name, args, result, time.monotonic() - started)
        return result


class EvalAgent(IntelligentAgent):
    """An ``IntelligentAgent`` whose toolbox is replaced by the recorder."""

    def __init__(self, cfg, recorder: Recorder, policy: ToolPolicy, *,
                 on_step: Callable[[int], None] | None = None,
                 on_stats: Callable[[dict[str, Any]], None] | None = None,
                 on_reasoning: Callable[[str, int], None] | None = None,
                 **kwargs):
        super().__init__(cfg, **kwargs)
        self._on_step = on_step
        self._on_stats = on_stats
        self._on_reasoning = on_reasoning
        # ContextManager only uses the schemas for a token estimate, so replacing
        # the toolbox after construction is safe.
        self.tools = RecordingToolbox(
            self.cfg,
            self.files,
            self.state,
            self.store,
            recorder=recorder,
            policy=policy,
        )
        orig_add = self.ctx.add_tool_result

        def _tracked_add_tool_result(name, args, res, *extra, **kwargs):
            recorder.sync_last(name, res)
            # Report here rather than in the toolbox: by now the loop guard and
            # the repair strategies have had their say, so what the UI shows is
            # what the report and the judges will see.
            recorder.tool_result(name, args, res)
            return orig_add(name, args, res, *extra, **kwargs)

        self.ctx.add_tool_result = _tracked_add_tool_result
        recorder.attach(self)

    def _record_stats(self, reply) -> None:
        super()._record_stats(reply)
        if self._on_step is not None or self._on_stats is not None:
            stats = self.last_stats or {}
            if self._on_step is not None:
                try:
                    self._on_step(int(stats.get("steps") or 0))
                except Exception:
                    pass
            if self._on_stats is not None:
                try:
                    self._on_stats(dict(stats))
                except Exception:
                    pass
        if self._on_reasoning is not None:
            reasoning = getattr(reply, "reasoning", None)
            if reasoning:
                try:
                    self._on_reasoning(
                        str(reasoning), int((self.last_stats or {}).get("steps") or 0)
                    )
                except Exception:
                    pass
