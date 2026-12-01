"""Opt-in, additive judge optimizations.

Everything in this module is gated by ``EVAL_JUDGE_OPTIMIZE`` (default **off**).
When the flag is unset the callers keep their original payloads and retry
behaviour, so existing runs are byte-for-byte unchanged.

Three independent levers are provided:

``trace compaction``
    ``TaskCompletionMetric`` and ``StepEfficiencyMetric`` serialize the whole
    ``@observe(type="agent")`` span. By default that span's output is the full
    ``RunResult`` (``history`` + ``tool_calls`` + manifests), and every tool
    payload is repeated again in ``toolsCalled`` and the child tool spans. The
    helpers below replace the span output with a bounded, decision-relevant
    summary and truncate tool arguments/outputs. The report and deterministic
    checks keep using the untouched ``RunResult``; only the judge-facing trace
    changes.

``evaluation-step cache``
    A ``GEval``/``ConversationalGEval`` normally spends one request deriving
    ``evaluation_steps`` from its static criteria before the real evaluation.
    The steps are a pure function of ``(name, criteria, evaluation_params,
    model)``, so they are cached to disk and replayed on later cases/runs.

``request pacing``
    A process-wide rolling-window limiter keeps judge calls inside a configured
    requests-per-minute and estimated tokens-per-minute budget, which prevents
    the 429 storm that re-sends the whole trace on every retry.

``evaluation views``
    ``TaskCompletionMetric`` and ``StepEfficiencyMetric`` read the live DeepEval
    trace, which also carries the ``@observe``-captured call arguments (the
    whole ``Case``, including ``expected_output``). The view adapter builds an
    allowlisted, bounded trace from the recorded ``RunResult`` and feeds that to
    the judges instead. It fixes the answer leak and shrinks the payload without
    changing the prompts, metric classes or thresholds. See ``harness/views.py``.

Use ``EVAL_JUDGE_OPTIMIZE=1`` to enable all four. Individual levers can be
turned off with ``EVAL_JUDGE_TRACE_COMPACT=0``, ``EVAL_JUDGE_STEPS_CACHE=0``,
``EVAL_JUDGE_PACE=0`` or ``EVAL_JUDGE_VIEWS=0``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Iterable, Optional

EVALS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = EVALS_ROOT.parents[1]
DEFAULT_STEPS_CACHE = REPO_ROOT / ".deepeval" / "eval_steps_cache.json"

# Bounds for the compact trace. They are deliberately generous: the judge keeps
# the final answer, the step count, the action log and a usable slice of each
# tool result, while the multi-hundred-kilobyte duplicates are dropped.
TRACE_SNAPSHOT_CHARS = 4000
TRACE_SNAPSHOT_TOTAL_CHARS = 12000
TOOL_ARG_CHARS = 600
TOOL_OUTPUT_CHARS = 1500

_TRUE = {"1", "true", "yes", "on"}


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in _TRUE


def _feature(name: str, default_when_optimized: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return optimizations_enabled() and default_when_optimized
    return _truthy(raw)


def optimizations_enabled() -> bool:
    """True when the opt-in optimization bundle is active."""
    return _truthy(os.getenv("EVAL_JUDGE_OPTIMIZE"))


def trace_compaction_enabled() -> bool:
    return _feature("EVAL_JUDGE_TRACE_COMPACT", True)


def steps_cache_enabled() -> bool:
    return _feature("EVAL_JUDGE_STEPS_CACHE", True)


def pacing_enabled() -> bool:
    return _feature("EVAL_JUDGE_PACE", True)


def views_enabled() -> bool:
    """True when trace-based metrics consume the allowlisted evaluation view.

    When off, ``TaskCompletion`` and ``StepEfficiency`` read the live DeepEval
    trace exactly as before.
    """
    return _feature("EVAL_JUDGE_VIEWS", True)


# ---------------------------------------------------------------------------
# Trace compaction
# ---------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return str(value)


def truncate_text(text: Any, limit: int) -> str:
    """Keep a head and tail slice, marking exactly how much was omitted."""
    value = "" if text is None else str(text)
    if limit <= 0 or len(value) <= limit:
        return value
    head = (limit * 2) // 3
    tail = limit - head
    omitted = len(value) - limit
    return f"{value[:head]}\n... [{omitted} chars omitted] ...\n{value[-tail:]}"


def _compact_value(value: Any, limit: int) -> Any:
    if isinstance(value, str):
        return truncate_text(value, limit)
    if isinstance(value, list):
        return [_compact_value(item, limit) for item in value]
    if isinstance(value, dict):
        return {str(k): _compact_value(v, limit) for k, v in value.items()}
    return value


def compact_tool_input(name: str, args: Any) -> Any:
    """Shrink one tool call's arguments without losing the action's identity."""
    del name  # kept for symmetry with compact_tool_output and future tuning
    return _compact_value(_jsonable(args), TOOL_ARG_CHARS)


def compact_tool_output(name: str, text: Any) -> str:
    """Bound a tool result to a head+tail slice, keeping it non-empty."""
    del name
    value = "" if text is None else str(text)
    if not value:
        return "(no output)"
    return truncate_text(value, TOOL_OUTPUT_CHARS)


def _snapshot_budget(snapshots: Iterable[Any]) -> list[str]:
    kept: list[str] = []
    used = 0
    for snapshot in snapshots or []:
        text = truncate_text(snapshot, TRACE_SNAPSHOT_CHARS)
        if used + len(text) > TRACE_SNAPSHOT_TOTAL_CHARS:
            remaining = TRACE_SNAPSHOT_TOTAL_CHARS - used
            if remaining > 200:
                kept.append(truncate_text(text, remaining))
            break
        kept.append(text)
        used += len(text)
    return kept


def compact_trace_output(result: Any) -> dict[str, Any]:
    """The bounded replacement for the ``RunResult`` captured as span output.

    The fields kept here are the ones ``TaskCompletion`` and ``StepEfficiency``
    actually reason about: what was asked, what the agent answered, how many
    steps it took, what changed on disk, and the extracted deliverables.
    ``history`` and ``tool_calls`` are intentionally absent: the action log is
    carried once by the child tool spans, and their payloads are truncated by
    :func:`compact_tool_input` / :func:`compact_tool_output`.
    """
    return {
        "case_id": getattr(result, "case_id", ""),
        "final_output": getattr(result, "final_output", ""),
        "steps": getattr(result, "steps", 0),
        "duration_seconds": round(float(getattr(result, "duration", 0.0) or 0.0), 3),
        "truncated": bool(getattr(result, "truncated", False)),
        "timed_out": bool(getattr(result, "timed_out", False)),
        "error": getattr(result, "error", None),
        "workspace_changes": _jsonable(getattr(result, "diff", {}) or {}),
        "deliverable_previews": _jsonable(
            getattr(result, "deliverable_previews", []) or []
        ),
        "deliverable_snapshots": _snapshot_budget(
            getattr(result, "deliverable_snapshots", []) or []
        ),
        "model": getattr(result, "model", ""),
        "provider": getattr(result, "provider", ""),
    }


def compact_conversation_output(result: Any, turns: Any = None) -> dict[str, Any]:
    """Compact span output for the multi-turn suite (conversation metrics are
    not trace-based, so this only keeps the stored trace small and JSON-safe)."""
    payload = compact_trace_output(result)
    if turns:
        payload["turns"] = [
            {
                "role": getattr(turn, "role", ""),
                "content": truncate_text(getattr(turn, "content", ""), 1200),
            }
            for turn in turns
        ]
    return payload


# ---------------------------------------------------------------------------
# GEval evaluation-step cache
# ---------------------------------------------------------------------------

_STEPS_LOCK = threading.Lock()
_STEPS: Optional[dict[str, list[str]]] = None


def steps_cache_path() -> Path:
    raw = (os.getenv("EVAL_STEPS_CACHE") or "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_STEPS_CACHE


def _load_steps() -> dict[str, list[str]]:
    global _STEPS
    if _STEPS is not None:
        return _STEPS
    data: dict[str, list[str]] = {}
    path = steps_cache_path()
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if (
                        isinstance(value, list)
                        and value
                        and all(isinstance(item, str) for item in value)
                    ):
                        data[str(key)] = list(value)
    except Exception:
        data = {}
    _STEPS = data
    return data


def _save_steps() -> None:
    path = steps_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(
            json.dumps(_load_steps(), indent=2, ensure_ascii=False, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        temp.replace(path)
    except Exception:
        # The cache is an optimization; never fail a judge run because of it.
        pass


def _params_key(params: Any) -> list[str]:
    result: list[str] = []
    for param in params or []:
        result.append(str(getattr(param, "value", param)))
    return result


def steps_key(
    name: str,
    criteria: str,
    params: Any,
    model: str,
) -> str:
    payload = {
        "name": name or "",
        "criteria": criteria or "",
        "params": _params_key(params),
        "model": model or "",
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def cached_evaluation_steps(
    name: str,
    criteria: str,
    params: Any,
    model: str,
) -> Optional[list[str]]:
    """Return previously generated steps, or ``None`` to let DeepEval derive
    them exactly as it does today."""
    if not steps_cache_enabled() or not criteria:
        return None
    key = steps_key(name, criteria, params, model)
    with _STEPS_LOCK:
        steps = _load_steps().get(key)
        return list(steps) if steps else None


def remember_evaluation_steps(
    name: str,
    criteria: str,
    params: Any,
    model: str,
    steps: Any,
) -> None:
    if not steps_cache_enabled() or not criteria or not steps:
        return
    values = [str(step) for step in steps if str(step).strip()]
    if not values:
        return
    key = steps_key(name, criteria, params, model)
    with _STEPS_LOCK:
        data = _load_steps()
        if data.get(key) == values:
            return
        data[key] = values
        _save_steps()


def remember_metric_steps(metrics: Iterable[Any]) -> None:
    """Persist the steps DeepEval generated for any GEval metrics in *metrics*."""
    for metric in metrics or []:
        try:
            name = getattr(metric, "name", None) or type(metric).__name__
            criteria = getattr(metric, "criteria", None)
            params = getattr(metric, "evaluation_params", None)
            model = getattr(metric, "evaluation_model", None) or ""
            steps = getattr(metric, "evaluation_steps", None)
            remember_evaluation_steps(name, criteria, params, str(model), steps)
        except Exception:
            continue


def reset_steps_cache() -> None:
    """Drop the in-process view so the next lookup re-reads disk (tests)."""
    global _STEPS
    with _STEPS_LOCK:
        _STEPS = None


# ---------------------------------------------------------------------------
# Request pacing
# ---------------------------------------------------------------------------


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(float(raw))
    except ValueError:
        return default


class RequestBudget:
    """A rolling 60-second limiter for judge requests and estimated tokens.

    ``rpm``/``tpm`` of zero disable that dimension. The estimate is
    ``len(prompt) / 4 + 500``: deliberately coarse, but stable and good enough
    to keep a large trace from being re-sent while the previous one is still in
    the minute window.
    """

    WINDOW = 60.0

    def __init__(self, rpm: int = 0, tpm: int = 0):
        self.rpm = max(0, int(rpm))
        self.tpm = max(0, int(tpm))
        self._lock = threading.Lock()
        self._events: deque[tuple[float, int]] = deque()

    def estimate(self, prompt: str) -> int:
        return max(1, len(prompt or "") // 4 + 500)

    def _trim(self, now: float) -> None:
        while self._events and now - self._events[0][0] >= self.WINDOW:
            self._events.popleft()

    def _wait(self, now: float, estimate: int) -> float:
        if self.rpm <= 0 and self.tpm <= 0:
            return 0.0
        self._trim(now)
        wait = 0.0
        if self.rpm > 0 and len(self._events) >= self.rpm:
            wait = max(wait, self.WINDOW - (now - self._events[0][0]) + 0.1)
        if self.tpm > 0:
            total = sum(tokens for _, tokens in self._events)
            if total + estimate > self.tpm and self._events:
                consumed = 0
                for timestamp, tokens in self._events:
                    consumed += tokens
                    if total - consumed + estimate <= self.tpm:
                        wait = max(wait, self.WINDOW - (now - timestamp) + 0.1)
                        break
        return wait

    def acquire(self, estimate: int) -> None:
        if not pacing_enabled() or (self.rpm <= 0 and self.tpm <= 0):
            return
        while True:
            with self._lock:
                now = time.monotonic()
                wait = self._wait(now, estimate)
                if wait <= 0:
                    self._events.append((now, max(0, int(estimate))))
                    return
            time.sleep(min(max(wait, 0.05), 10.0))

    async def aacquire(self, estimate: int) -> None:
        if not pacing_enabled() or (self.rpm <= 0 and self.tpm <= 0):
            return
        while True:
            with self._lock:
                now = time.monotonic()
                wait = self._wait(now, estimate)
                if wait <= 0:
                    self._events.append((now, max(0, int(estimate))))
                    return
            await asyncio.sleep(min(max(wait, 0.05), 10.0))


def _new_budget() -> RequestBudget:
    return RequestBudget(
        rpm=_int_env("EVAL_JUDGE_RPM", 14),
        tpm=_int_env("EVAL_JUDGE_TPM", 240000),
    )


_BUDGET = _new_budget()


def budget() -> RequestBudget:
    return _BUDGET


def reset_budget() -> None:
    """Rebuild the limiter from the current environment (tests)."""
    global _BUDGET
    _BUDGET = _new_budget()
