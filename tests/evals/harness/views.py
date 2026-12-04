"""Evaluation-only representations of a recorded run.

The adapter is a *pure builder*: it reads the already-recorded ``RunResult``
(and optionally the deterministic ``CheckReport``) and produces bounded,
allowlisted views for the judge. The live DeepEval trace is never modified and
the full execution is never truncated for debugging.

Representations
---------------
``full_trace``
    Debugging / archival. Never sent to a judge.
``trajectory``
    Ordered steps derived from the recorded ``tool_calls`` log. One step per
    action, including repeated, failed and blocked calls, so the efficiency
    rubric sees the same cardinality and the *true* execution order. The SUT's
    history is never used for ordering because its context manager rewrites and
    compresses messages mid-run.
``tool_events``
    One row per tool call (name, arguments, ok, duration) for the deterministic
    tool metrics and the report.
``evidence``
    Workspace diff, extracted deliverables, verification commands and the
    deterministic check rows. The exact same list the GEval judges already get
    as ``context``.
``judge_trace``
    A synthetic span tree with an explicit allowlist: task, final output and
    the ordered steps. It deliberately omits ``expected_output``, the workspace
    spec and the captured call arguments that the live trace leaks.
``task_details`` / ``task_list``
    The agent's own working memory (``WorkingState``: plan, notes, summary,
    saved outputs). Harvested after the run, never requested from the model.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

from . import optimize
from .workspace import diff_summary

# Bounds: enough for the judge to see *what happened*, not the payload.
REASONING_CHARS = 400
TOOL_ARG_CHARS = 240
TOOL_PREVIEW_CHARS = 240
PLAN_ITEM_CHARS = 300
MAX_PLAN_ITEMS = 40
MAX_TRAJECTORY_STEPS = 120


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return str(value)


def _clip(value: Any, limit: int) -> str:
    return optimize.truncate_text(value, limit)


def _compact_args(args: Any) -> dict[str, Any]:
    value = _jsonable(args if isinstance(args, dict) else {"value": args})
    if not isinstance(value, dict):
        return {"value": value}
    return {str(k): _clip(v, TOOL_ARG_CHARS) if isinstance(v, str) else v
            for k, v in value.items()}


def _preview(text: Any) -> str:
    value = "" if text is None else str(text)
    if not value:
        return ""
    return _clip(value, TOOL_PREVIEW_CHARS)


def _clip_log(value: Any, limit: int) -> str:
    """Keep the head and the tail of a log; summaries live at the end."""
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    head = max(1, limit // 3)
    tail = limit - head
    omitted = len(text) - limit
    return f"{text[:head]}\n... [{omitted} chars omitted] ...\n{text[-tail:]}"


@dataclass
class TrajectoryStep:
    index: int
    type: str  # "reasoning" | "tool"
    tool: str | None = None
    args: dict[str, Any] | None = None
    status: str = "ok"  # ok | failed | unknown
    result_preview: str | None = None
    reasoning: str | None = None
    duration: float | None = None
    turn: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.index,
            "type": self.type,
            "tool": self.tool,
            "arguments": self.args,
            "status": self.status,
            "result_preview": self.result_preview,
            "reasoning": self.reasoning,
            "duration": self.duration,
            "turn": self.turn,
        }


@dataclass(frozen=True)
class EvalViews:
    task: str
    expected_outcome: str
    final_output: str
    trajectory: tuple[TrajectoryStep, ...]
    tool_events: tuple[dict[str, Any], ...]
    evidence: tuple[str, ...]
    task_details: dict[str, Any]
    task_list: tuple[dict[str, Any], ...]
    judge_trace: dict[str, Any]
    assistant_notes: tuple[str, ...] = ()
    stats: dict[str, Any] = field(default_factory=dict)

    def trajectory_dicts(self) -> list[dict[str, Any]]:
        return [step.to_dict() for step in self.trajectory]

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "expected_outcome": self.expected_outcome,
            "final_output": self.final_output,
            "stats": self.stats,
            "task_details": self.task_details,
            "task_list": list(self.task_list),
            "tool_events": list(self.tool_events),
            "trajectory": self.trajectory_dicts(),
            "assistant_notes": list(self.assistant_notes),
            "evidence": list(self.evidence),
            "judge_trace": self.judge_trace,
        }


def task_details_from_agent(agent: Any) -> dict[str, Any]:
    """Harvest the agent's own working memory; never ask the model for it."""
    try:
        data = agent.state.to_dict()
    except Exception:
        return {}
    details = {
        "summary": data.get("summary") or "",
        "plan": data.get("plan") or "",
        "notes": _jsonable(data.get("notes") or {}),
        "saved": _jsonable(data.get("saved") or []),
        "urls": _jsonable(data.get("urls") or {}),
    }
    details.update(context_telemetry_from_agent(agent))
    return details


def context_telemetry_from_agent(agent: Any) -> dict[str, Any]:
    """Harvest the context-maintenance telemetry for the report.

    Context compaction is the behaviour under test, so the per-pass counters (and
    the budgets they were computed against) must land in ``result.json``: without
    them a run cannot be scored for drift at all, which is exactly what made the
    round-9-fixed_v2 cases uninterpretable.
    """
    try:
        ctx = getattr(agent, "ctx", None)
        telemetry = getattr(ctx, "telemetry", None)
        if telemetry is None:
            return {}
        totals = dict(telemetry.totals or {})
        totals.pop("last", None)
        lim = ctx.limits() if hasattr(ctx, "limits") else None
        return {
            "context_telemetry": _jsonable(totals),
            "context_budget": _jsonable({
                "window": getattr(ctx.cfg, "num_ctx", None),
                "reserve_out": getattr(ctx.cfg, "num_predict", None),
                "tools": getattr(ctx, "tools_tokens", None),
                "prompt_limit": getattr(lim, "prompt_limit", None),
                "trigger": getattr(lim, "trigger", None),
                "clear_target": getattr(lim, "clear_target", None),
                "keep": getattr(lim, "keep", None),
            }),
            "actual_prompt_tokens": getattr(ctx, "actual_prompt_tokens", None),
        }
    except Exception:
        return {}


def _parse_plan(plan: str) -> list[dict[str, Any]]:
    """Turn ``update_plan`` text into task-list items (deterministic, no LLM)."""
    items: list[dict[str, Any]] = []
    for raw in (plan or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        done: bool | None = None
        lowered = line.lower()
        if lowered.startswith(("- [x]", "[x]", "* [x]")):
            done = True
        elif lowered.startswith(("- [ ]", "[ ]", "* [ ]")):
            done = False
        text = re.sub(r"^\s*[-*]\s*(\[[ xX]\]\s*)?", "", line)
        text = re.sub(r"^\s*\d+[.)]\s*", "", text).strip()
        if not text:
            continue
        items.append({"text": _clip(text, PLAN_ITEM_CHARS), "done": done})
        if len(items) >= MAX_PLAN_ITEMS:
            break
    return items


def _tool_step(record: Any, index: int, turn: int) -> TrajectoryStep:
    return TrajectoryStep(
        index=index,
        type="tool",
        tool=str(getattr(record, "name", "") or ""),
        args=_compact_args(getattr(record, "args", {})),
        status="ok" if getattr(record, "ok", False) else "failed",
        result_preview=_preview(getattr(record, "output", "")),
        duration=round(float(getattr(record, "duration", 0.0) or 0.0), 3),
        turn=turn,
    )


def _merge_trajectory(result: Any) -> list[TrajectoryStep]:
    """One step per recorded action, in execution order.

    ``tool_calls`` is the authoritative chronological log: the recorder appends
    to it as each call completes, including calls the policy blocked and calls
    that failed. ``history`` is deliberately **not** used for ordering — the
    SUT's context manager rewrites, stubs and compresses messages mid-run, so
    replaying it produces a scrambled action order (edits before the reads that
    informed them, retries out of sequence). A judge that reads that order will
    mis-score directness even when the underlying log is correct.
    """
    steps: list[TrajectoryStep] = []
    for position, record in enumerate(getattr(result, "tool_calls", []) or []):
        if len(steps) >= MAX_TRAJECTORY_STEPS:
            break
        steps.append(_tool_step(record, position + 1, turn=0))
    return steps


def _assistant_notes(result: Any) -> list[str]:
    """Human-facing reasoning snippets, kept out of the judge trace."""
    notes: list[str] = []
    for message in getattr(result, "history", []) or []:
        if str(message.get("role") or "") != "assistant":
            continue
        text = str(message.get("content") or "").strip()
        if text:
            notes.append(_clip(text, REASONING_CHARS))
        if len(notes) >= MAX_PLAN_ITEMS:
            break
    return notes


def _tool_events(result: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in getattr(result, "tool_calls", []) or []:
        rows.append(
            {
                "name": str(getattr(record, "name", "") or ""),
                "args": _compact_args(getattr(record, "args", {})),
                "ok": bool(getattr(record, "ok", False)),
                "duration": round(float(getattr(record, "duration", 0.0) or 0.0), 3),
            }
        )
    return rows


def execution_sequence_context(result: Any, limit: int = 60) -> str:
    """Bounded, ordered tool-call sequence for plan metrics.

    Plan adherence/quality are trajectory judgements, but the generic GEval
    context only carries workspace evidence. This renders the ordered run (tool
    name, ok/failed, brief output shape) so those metrics judge what actually
    happened instead of the final prose.
    """
    calls = list(getattr(result, "tool_calls", None) or [])
    if not calls:
        return ""
    rows = []
    for index, call in enumerate(calls[:limit], start=1):
        name = getattr(call, "name", None) or (call.get("name") if isinstance(call, dict) else "")
        ok = getattr(call, "ok", None)
        if ok is None and isinstance(call, dict):
            ok = call.get("ok")
        if ok is None and isinstance(call, dict):
            ok = bool(call.get("output") is not None and not call.get("error"))
        status = "ok" if ok else "failed"
        out = getattr(call, "output", None)
        if out is None and isinstance(call, dict):
            out = call.get("output")
        chars = len(str(out or ""))
        args = getattr(call, "args", None)
        if args is None and isinstance(call, dict):
            args = call.get("args") or {}
        rows.append(f"{index:>3}. {name} [{status}] args={_clip_log(json.dumps(args, default=str), 120)} out={chars}c")
    if len(calls) > limit:
        rows.append(f"    ... and {len(calls) - limit} more calls")
    return "Execution sequence (ordered tool calls actually made):\n" + "\n".join(rows)


def build_evidence(case: Any, result: Any, checks: Any = None) -> list[str]:
    """Workspace evidence already used as GEval ``context``.

    Kept byte-for-byte equivalent to the previous ``runner._diff_context`` so
    GEval prompts do not change; the adapter only gives it a single home.
    """
    context: list[str] = []
    if getattr(result, "diff", None):
        context.append("Workspace changes after the agent run:\n" + diff_summary(result.diff))
    if getattr(result, "deliverable_snapshots", None):
        context.append(
            "Extracted deliverable contents:\n" + "\n\n".join(result.deliverable_snapshots)
        )
    if checks is not None:
        rows = []
        for command in getattr(checks, "command_results", []) or []:
            stdout = (command.get("stdout") or "").strip()
            stderr = (command.get("stderr") or "").strip()
            combined = stdout + (("\n" + stderr) if stderr else "")
            rows.append(
                f"$ {command.get('command')} (exit {command.get('exit_code')})\n"
                f"{_clip_log(combined, 2000)}"
            )
        if rows:
            context.append("Verification commands:\n" + "\n\n".join(rows))
        evidence = []
        for item in getattr(checks, "results", []) or []:
            if getattr(item, "kind", "") == "infra":
                continue
            mark = "ok" if getattr(item, "passed", False) else "ISSUE"
            detail = (getattr(item, "detail", "") or "")[:300]
            name = str(getattr(item, "name", ""))
            # Procedural tool-count expectations are not quality defects: render
            # them as neutral observations so a judge cannot turn "used bash
            # instead of edit_file" into a consistency/correctness penalty (this
            # is what scored ctx-config-migration-drift-108 down on
            # CrossFileConsistency with a fully correct deliverable).
            if name.startswith("tool:"):
                mark = "procedure"
            elif name.startswith("budget:"):
                mark = "budget"
            evidence.append(f"[{mark}] {name}: {detail}")
        if evidence:
            context.append(
                "Deterministic evidence (for the judge to weigh, not an automatic gate):\n"
                + "\n".join(evidence[:40])
            )
    return context


def _judge_trace(case: Any, result: Any, steps: list[TrajectoryStep]) -> dict[str, Any]:
    """Synthetic span tree with an explicit allowlist (no expected_output!)."""
    children: list[dict[str, Any]] = []
    for step in steps:
        if step.type == "tool":
            span: dict[str, Any] = {
                "name": step.tool or "tool",
                "type": "tool",
                "input": {"inputParameters": step.args or {}},
                "output": step.result_preview or "(no output)",
            }
            if step.status == "failed":
                span["error"] = step.result_preview or "failed"
            children.append(span)
        else:
            children.append(
                {
                    "name": "assistant",
                    "type": "llm",
                    "input": "reasoning",
                    "output": step.reasoning or "",
                }
            )
    failed = sum(1 for step in steps if step.status == "failed")
    return {
        "name": getattr(case, "id", "") or "agent_run",
        "type": "agent",
        "input": getattr(case, "input", "") or "",
        "output": getattr(result, "final_output", "") or "",
        "description": (
            f"steps={getattr(result, 'steps', 0)} "
            f"tool_calls={len(getattr(result, 'tool_calls', []) or [])} "
            f"failed_tool_calls={failed} "
            f"truncated={bool(getattr(result, 'truncated', False))} "
            f"timed_out={bool(getattr(result, 'timed_out', False))}"
        ),
        "children": children,
    }


def _stats(views: EvalViews, judge_trace: dict[str, Any], steps: list[TrajectoryStep]) -> dict[str, Any]:
    serialized = json.dumps(judge_trace, ensure_ascii=False, default=str)
    return {
        "steps": len(steps),
        "tool_calls": len(views.tool_events),
        "failed_tool_calls": sum(1 for step in steps if step.status == "failed"),
        "judge_trace_chars": len(serialized),
        "judge_trace_tokens_est": len(serialized) // 4,
        "evidence_items": len(views.evidence),
        "task_list_items": len(views.task_list),
    }


def build_views(case: Any, result: Any, checks: Any = None) -> EvalViews:
    """Build every evaluation representation for one recorded run."""
    steps = _merge_trajectory(result)
    judge_trace = _judge_trace(case, result, steps)
    details = getattr(result, "task_details", None) or {}

    views = EvalViews(
        task=getattr(case, "input", "") or "",
        expected_outcome=getattr(case, "expected_output", "")
        or getattr(case, "expected_outcome", "")
        or "",
        final_output=getattr(result, "final_output", "") or "",
        trajectory=tuple(steps),
        tool_events=tuple(_tool_events(result)),
        evidence=tuple(build_evidence(case, result, checks)),
        task_details=details,
        task_list=tuple(_parse_plan(details.get("plan", ""))),
        judge_trace=judge_trace,
        assistant_notes=tuple(_assistant_notes(result)),
    )
    return replace(views, stats=_stats(views, judge_trace, steps))
