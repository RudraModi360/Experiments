"""EvaluationTraceAdapter: evaluation-only representations of an untouched execution.

Sits between ``Recorder`` + ``RunResult`` (untouched full execution data) and
``metrics.py`` / ``judge.py`` (metric-specific payloads):

- ``full_trace``: full original execution data (debugging / archival)
- ``compact_trace``: ordered trajectory carrying dynamic SUT ``step_hint``
  intent phrases (with deterministic fallback descriptions), ``step_type``,
  ``achieved`` outcome summaries, and explicit waste signals for trajectory judges
- ``tool_events``: structured tool call records for tool metrics
- ``evidence_bundle``: workspace diff, extracted deliverables, and verification
  evidence for ``GEval`` / ``Faithfulness``

Generated purely from recorded events—zero extra LLM inference cost.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from . import optimize
from .views import EvalViews, build_views

_TEMP_SCRIPT_RE = re.compile(
    r"(?:^|/)(?:analyze|compute|calc|helper|tmp|temp|verify|check|inspect|parse|process|run)[^/]*\.py$",
    re.I,
)
_TEST_CMD_RE = re.compile(r"\b(?:pytest|unittest|node\s+--test|npm\s+test|verify_|test_)\b", re.I)
_RM_CMD_RE = re.compile(r"^\s*rm\s+", re.I)


def _norm_path(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    return os.path.normpath(s).lstrip("./")


def _summarize_achieved(tool: str, ok: bool, output: str) -> str:
    text = " ".join((output or "").split())
    if not ok:
        return optimize.truncate_text(text or "failed", 180)
    if not text:
        return "completed with no output"
    return optimize.truncate_text(text, 160)


def _classify_step_type(
    record: Any,
    deliverable_files: set[str],
    written_helpers: set[str],
) -> str:
    """Deterministic coarse category for grouping and fallback hint synthesis."""
    name = str(getattr(record, "name", "") or "")
    args = getattr(record, "args", None) or {}
    path = _norm_path(args.get("path"))
    cmd = str(args.get("command") or "")

    if name in {"update_plan", "save_note"}:
        return "planning"
    if name in {"list_files", "search_files", "search_text", "web_search", "fetch_url"}:
        return "discovery"
    if name == "read_file":
        if path and path in deliverable_files:
            return "verification"
        return "discovery"
    if name in {"write_file", "edit_file"}:
        if path and path in deliverable_files:
            return "deliverable"
        if path and (_TEMP_SCRIPT_RE.search(path) or (path.endswith(".py") and path not in deliverable_files)):
            written_helpers.add(path)
            return "computation"
        return "edit"
    if name == "bash":
        if _RM_CMD_RE.match(cmd):
            return "cleanup"
        if _TEST_CMD_RE.search(cmd):
            return "verification"
        if "python" in cmd and (any(h in cmd for h in written_helpers) or _TEMP_SCRIPT_RE.search(cmd)):
            return "computation"
        if re.match(r"^\s*(?:ls|find|head|tail|wc|file|cat|grep)\b", cmd):
            return "discovery"
        return "computation"
    return "discovery"


def _derive_step_hint(record: Any, step_type: str, deliverable_files: set[str]) -> tuple[str, str]:
    """Return ``(step_hint, hint_source)`` using SUT hint first, else deterministic phrase."""
    meta = getattr(record, "meta", None) or {}
    args = getattr(record, "args", None) or {}
    raw_sut = meta.get("step_hint") or args.get("step_hint")
    if isinstance(raw_sut, str) and raw_sut.strip():
        return " ".join(raw_sut.split())[:160], "sut"

    name = str(getattr(record, "name", "") or "")
    path = _norm_path(args.get("path"))
    cmd = " ".join(str(args.get("command") or "").split())

    if name == "list_files":
        target = _norm_path(args.get("directory")) or "."
        return f"List workspace directory '{target}' to locate relevant files", "inferred"
    if name == "search_files":
        return f"Search filenames matching '{args.get('pattern', '')}'", "inferred"
    if name == "search_text":
        return f"Search text pattern '{args.get('pattern', '')}' in '{args.get('path', '.')}'", "inferred"
    if name == "read_file":
        if step_type == "verification":
            return f"Verify generated deliverable '{path}'", "inferred"
        return f"Read input file '{path}' to gather required data", "inferred"
    if name == "write_file":
        if path in deliverable_files:
            return f"Write requested deliverable '{path}'", "inferred"
        if step_type == "computation":
            return f"Write temporary computation script '{path}' to process data accurately", "inferred"
        return f"Write file '{path}'", "inferred"
    if name == "edit_file":
        return f"Edit '{path}' to apply targeted fix", "inferred"
    if name == "bash":
        if step_type == "cleanup":
            return f"Clean up temporary helper script via `{cmd[:80]}`", "inferred"
        if step_type == "verification":
            return f"Run verification/test command `{cmd[:80]}`", "inferred"
        if step_type == "computation":
            return f"Run computation command `{cmd[:80]}`", "inferred"
        return f"Inspect workspace via `{cmd[:80]}`", "inferred"
    if name == "update_plan":
        return "Update execution plan", "inferred"
    if name == "save_note":
        return f"Save durable note '{args.get('key', '')}'", "inferred"
    return f"Execute {name}", "inferred"


@dataclass(frozen=True)
class EvaluationTraceAdapter:
    """Produces metric-specific evaluation payloads without altering RunResult."""

    views: EvalViews
    full_trace: dict[str, Any]
    compact_trace: dict[str, Any]
    tool_events: tuple[dict[str, Any], ...]
    evidence_bundle: tuple[str, ...]

    @classmethod
    def from_run(cls, case: Any, result: Any, checks: Any = None, views: EvalViews | None = None) -> "EvaluationTraceAdapter":
        resolved_views = views or build_views(case, result, checks)

        diff = getattr(result, "diff", None) or {}
        deliverable_files = {
            _norm_path(p)
            for p in list(diff.get("added") or []) + list(diff.get("modified") or [])
            if p
        }
        written_helpers: set[str] = set()
        read_cache: dict[tuple[str, Any, Any], int] = {}
        seen_failed_cmds: dict[str, int] = {}
        file_version_epoch = 0

        trajectory: list[dict[str, Any]] = []
        waste_signals: list[str] = []

        for idx, rec in enumerate(getattr(result, "tool_calls", []) or [], start=1):
            name = str(getattr(rec, "name", "") or "")
            args = dict(getattr(rec, "args", None) or {})
            ok = bool(getattr(rec, "ok", False))
            output = str(getattr(rec, "output", "") or "")
            step_type = _classify_step_type(rec, deliverable_files, written_helpers)
            step_hint, hint_source = _derive_step_hint(rec, step_type, deliverable_files)

            # Mutating actions invalidate read cache epoch
            if name in {"write_file", "edit_file"} or (
                name == "bash" and ok and not re.match(r"^\s*(?:ls|find|cat|head|pwd)\b", str(args.get("command") or ""))
            ):
                file_version_epoch += 1

            flags: list[str] = []
            if "[loop-guard BLOCKED]" in output:
                flags.append("loop_blocked")
                waste_signals.append(f"step {idx}: loop-guard blocked repeated {name}")
            if not ok:
                sig = f"{name}:{sorted((k, v) for k, v in args.items() if k not in ('step_hint', 'step_type'))}"
                seen_failed_cmds[sig] = seen_failed_cmds.get(sig, 0) + 1
                if seen_failed_cmds[sig] >= 2:
                    flags.append("failed_retry")
                    waste_signals.append(f"step {idx}: repeated failing {name}")
            if name == "read_file" and ok:
                key = (_norm_path(args.get("path")), args.get("offset"), args.get("limit"))
                if read_cache.get(key) == file_version_epoch:
                    flags.append("duplicate_read")
                    waste_signals.append(f"step {idx}: duplicate read of unmodified {_norm_path(args.get('path'))}")
                else:
                    read_cache[key] = file_version_epoch

            compact_args = {
                k: optimize.truncate_text(v, 180) if isinstance(v, str) else v
                for k, v in args.items()
                if k not in ("step_hint", "step_type")
            }
            entry: dict[str, Any] = {
                "step": idx,
                "type": "planning" if step_type == "planning" else "tool_call",
                "step_type": step_type,
                "step_hint": step_hint,
                "hint_source": hint_source,
                "tool": name,
                "arguments": compact_args,
                "status": "success" if ok else "failed",
                "achieved": _summarize_achieved(name, ok, output),
            }
            if flags:
                entry["flags"] = flags
            trajectory.append(entry)

        verification_evidence: list[str] = []
        if checks is not None:
            for item in getattr(checks, "results", []) or []:
                mark = "PASS" if getattr(item, "passed", False) else "FAIL"
                verification_evidence.append(
                    f"[{mark}] {getattr(item, 'name', '')}: {optimize.truncate_text(getattr(item, 'detail', ''), 180)}"
                )

        compact_trace = {
            "task": resolved_views.task,
            "expected_outcome": resolved_views.expected_outcome,
            "steps_taken": getattr(result, "steps", 0),
            "max_steps": getattr(getattr(case, "workspace", None), "max_steps", None),
            "truncated": bool(getattr(result, "truncated", False)),
            "trajectory": trajectory,
            "waste_signals": waste_signals,
            "final_output": optimize.truncate_text(resolved_views.final_output, 1500),
            "verification_evidence": verification_evidence,
        }

        full_trace = {
            "case_id": getattr(case, "id", ""),
            "result": result.to_dict() if hasattr(result, "to_dict") else {},
            "history": getattr(result, "history", []) or [],
        }

        return cls(
            views=resolved_views,
            full_trace=full_trace,
            compact_trace=compact_trace,
            tool_events=resolved_views.tool_events,
            evidence_bundle=resolved_views.evidence,
        )
