"""Feed the allowlisted evaluation view to DeepEval's trace metrics.

``TaskCompletionMetric`` and ``StepEfficiencyMetric`` read
``test_case._trace_dict`` directly. Instead of mutating the live trace (which is
shared, concurrent and needed for debugging), these thin subclasses pass a
read-only proxy whose ``_trace_dict`` is the synthetic view built by
``harness/views.py``.

Original behaviour is untouched: when no view is supplied the classes fall back
to the live test case, the prompts are the same, and thresholds/reporting still
belong to each metric.
"""

from __future__ import annotations

from typing import Any

from deepeval.metrics import StepEfficiencyMetric, TaskCompletionMetric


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
        # DeepEval resolves the template bundle by class name; borrow the base
        # metric's templates instead of registering a new bundle.
        kwargs.setdefault("template_class", "TaskCompletionMetric")
        return super()._get_prompt(method, **kwargs)

    def _extract_task_and_outcome(self, test_case: Any):
        return super()._extract_task_and_outcome(_payload(test_case, self._views))

    async def _a_extract_task_and_outcome(self, test_case: Any):
        return await super()._a_extract_task_and_outcome(
            _payload(test_case, self._views)
        )


class ViewStepEfficiencyMetric(StepEfficiencyMetric):
    """``StepEfficiencyMetric`` over the compact evaluation view."""

    def __init__(self, *, views: Any = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._views = views

    def _get_prompt(self, method: str, **kwargs: Any) -> str:
        kwargs.setdefault("template_class", "StepEfficiencyMetric")
        return super()._get_prompt(method, **kwargs)

    def _extract_task_from_trace(self, test_case: Any) -> str:
        return super()._extract_task_from_trace(_payload(test_case, self._views))

    async def _a_extract_task_from_trace(self, test_case: Any) -> str:
        return await super()._a_extract_task_from_trace(
            _payload(test_case, self._views)
        )

    def _get_score(self, task: str, test_case: Any):
        return super()._get_score(task, _payload(test_case, self._views))

    async def _a_get_score(self, task: str, test_case: Any):
        return await super()._a_get_score(task, _payload(test_case, self._views))
