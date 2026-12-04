"""Feed allowlisted evaluation representations to DeepEval's trace metrics.

- ``ViewTaskCompletionMetric`` feeds the compact allowlisted ``judge_trace``
  from ``harness/views.py`` into DeepEval's ``TaskCompletionMetric``.
- ``ViewStepEfficiencyMetric`` evaluates ``EvaluationTraceAdapter.compact_trace``
  (including SUT-emitted ``step_type`` hints and deterministic waste signals)
  via ``judge()`` with a structured 0-10 integer verdict and resilient JSON
  fallback parsing.
"""

from __future__ import annotations

import json
import re
from typing import Any

from deepeval.metrics import BaseMetric, StepEfficiencyMetric, TaskCompletionMetric
from pydantic import BaseModel, Field


class _TracePayload:
    """Read-only ``LLMTestCase`` proxy that only swaps ``_trace_dict``."""

    def __init__(self, test_case: Any, trace: dict[str, Any]):
        object.__setattr__(self, "_tc", test_case)
        object.__setattr__(self, "_trace_dict", trace)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._tc, name)


def _payload(test_case: Any, views: Any) -> Any:
    if views is None:
        return test_case
    return _TracePayload(test_case, views.judge_trace)


class ViewTaskCompletionMetric(TaskCompletionMetric):
    """``TaskCompletionMetric`` over the compact evaluation view."""

    def __init__(self, *, views: Any = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._views = views

    def _get_prompt(self, method: str, **kwargs: Any) -> str:
        kwargs.setdefault("template_class", "TaskCompletionMetric")
        return super()._get_prompt(method, **kwargs)

    def _extract_task_and_outcome(self, test_case: Any):
        return super()._extract_task_and_outcome(_payload(test_case, self._views))

    async def _a_extract_task_and_outcome(self, test_case: Any):
        return await super()._a_extract_task_and_outcome(
            _payload(test_case, self._views)
        )


class _StepEfficiencyVerdict(BaseModel):
    score: int = Field(ge=0, le=10)
    reason: str


def _normalize_score(raw_score: Any, val: float) -> float:
    """Map a 0-10 judge score onto 0-1.

    The prompt asks for an integer on 0-10, so an integer `1` means 0.1, not a
    perfect 1.0. Only already-normalised floats in 0-1 are left alone.
    """
    if isinstance(raw_score, int) and not isinstance(raw_score, bool) and 1 <= raw_score <= 10:
        return val / 10.0
    if val > 1.0:
        return val / 10.0
    return val


def _parse_efficiency_verdict(raw: Any) -> tuple[float, str]:
    raw_score: Any = 0
    if isinstance(raw, BaseModel):
        raw_score = getattr(raw, "score", 0)
        val = float(raw_score)
        reason = str(getattr(raw, "reason", "")).strip()
    elif isinstance(raw, tuple) and raw:
        return _parse_efficiency_verdict(raw[0])
    else:
        text = str(raw or "").strip()
        m = re.search(r"\{.*\}", text, re.S)
        blob = m.group(0) if m else text
        try:
            data = json.loads(blob)
            raw_score = data.get("score", 0)
            val = float(raw_score)
            reason = str(data.get("reason", "")).strip()
        except Exception:
            sm = re.search(r'"?score"?\s*[:=]\s*(\d+(?:\.\d+)?)', text)
            if not sm:
                raise ValueError(f"Unparseable StepEfficiency verdict: {text[:200]}")
            raw_score = sm.group(1)
            val = float(raw_score)
            rm = re.search(r'"?reason"?\s*[:=]\s*"?(.*)', text, re.S)
            reason = rm.group(1).rstrip('"} \n\r\t') if rm else "Step efficiency evaluated."
    val = _normalize_score(raw_score, val)
    return max(0.0, min(1.0, val)), (reason or "Step efficiency evaluated.")


def _efficiency_prompt(compact_trace: dict[str, Any]) -> str:
    payload = json.dumps(compact_trace, ensure_ascii=False, indent=2)
    return (
        "You are evaluating the step efficiency of an autonomous coding/analysis agent.\n"
        "Inspect the compact execution trace below. Each step shows:\n"
        "- `step_hint`: what the agent intended to do or achieve at that step (either declared by the agent or inferred)\n"
        "- `step_type`: coarse step category (planning, discovery, computation, edit, deliverable, verification, cleanup)\n"
        "- `status` and `achieved`: what that action actually accomplished\n"
        "- `flags` / `waste_signals`: objectively detected waste (duplicate_read, loop_blocked, failed_retry)\n\n"
        "Follow the step-by-step progression (`step_hint` -> `achieved`) and score on a 0-10 integer scale:\n"
        "- EXPECTED / VALID (DO NOT PENALIZE): reading input files once, writing and executing a "
        "temporary Python script (`computation`) to compute exact CSV/data aggregations, removing "
        "that temporary script (`cleanup`), and doing a single verification check (`verification`).\n"
        "- PENALIZE ONLY GENUINE WASTE: steps whose `achieved` outcome failed to advance the task, "
        "`duplicate_read` (re-reading unchanged files), `loop_blocked` (hitting loop guard), repeated "
        "`failed_retry`, blind guessing of nonexistent directories instead of listing `.`, or `truncated: true`.\n"
        "- 9-10: Clean, purposeful trajectory where every step advances the goal (at most 1 minor recoverable hiccup).\n"
        "- 6-8: Mostly direct with 1-2 minor redundant steps.\n"
        "- 3-5: Noticeable thrashing, multiple duplicate reads, or repeated failed calls.\n"
        "- 0-2: Severe loop-guard blocks, blind directory guessing, or step-limit exhaustion.\n\n"
        f"Compact Trace:\n{payload}\n\n"
        "Respond with ONLY valid JSON: {\"score\": <integer 0-10>, \"reason\": \"<1-2 concise sentences>\"}"
    )


class ViewStepEfficiencyMetric(BaseMetric):
    """LLM StepEfficiency judge over ``EvaluationTraceAdapter.compact_trace``."""

    def __init__(self, *, views: Any = None, adapter: Any = None, threshold: float = 0.5, model: Any = None, **kwargs: Any):
        self.views = views
        self.adapter = adapter
        self.threshold = float(threshold)
        self.model = model
        self.evaluation_model = model.get_model_name() if model is not None else "unknown"
        self.score: float | None = None
        self.reason: str | None = None
        self.success: bool | None = None
        self.error: str | None = None
        self.include_reason = True
        self.async_mode = True
        self.strict_mode = False

    @property
    def __name__(self) -> str:
        return "Step Efficiency"

    def is_successful(self) -> bool:
        if self.error is not None:
            return False
        return bool(self.success)

    def _compact_trace(self, test_case: Any) -> dict[str, Any]:
        if self.adapter is not None:
            return self.adapter.compact_trace
        if self.views is not None:
            return {
                "task": self.views.task,
                "expected_outcome": self.views.expected_outcome,
                "trajectory": self.views.trajectory_dicts(),
                "final_output": self.views.final_output,
            }
        return {
            "task": getattr(test_case, "input", "") or "",
            "expected_outcome": getattr(test_case, "expected_output", "") or "",
            "trajectory": [],
            "final_output": getattr(test_case, "actual_output", "") or "",
        }

    def measure(self, test_case: Any, *args: Any, **kwargs: Any) -> float:
        if self.model is None:
            fallback = StepEfficiencyMetric(threshold=self.threshold)
            self.score = fallback.measure(test_case)
            self.reason = fallback.reason
            self.success = fallback.success
            return self.score

        prompt = _efficiency_prompt(self._compact_trace(test_case))
        try:
            raw = self.model.generate(prompt, schema=_StepEfficiencyVerdict)
            self.score, self.reason = _parse_efficiency_verdict(raw)
            self.success = self.score >= self.threshold
            return self.score
        except Exception as exc:
            self.error = f"StepEfficiency judge error: {exc}"
            self.score = None
            self.success = False
            return 0.0

    async def a_measure(self, test_case: Any, *args: Any, **kwargs: Any) -> float:
        if self.model is None:
            fallback = StepEfficiencyMetric(threshold=self.threshold)
            self.score = await fallback.a_measure(test_case)
            self.reason = fallback.reason
            self.success = fallback.success
            return self.score

        prompt = _efficiency_prompt(self._compact_trace(test_case))
        try:
            raw = await self.model.a_generate(prompt, schema=_StepEfficiencyVerdict)
            self.score, self.reason = _parse_efficiency_verdict(raw)
            self.success = self.score >= self.threshold
            return self.score
        except Exception as exc:
            self.error = f"StepEfficiency judge error: {exc}"
            self.score = None
            self.success = False
            return 0.0
