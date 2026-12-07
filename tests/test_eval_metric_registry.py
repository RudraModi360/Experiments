"""The metric registry and the cases must agree.

Round-9-fixed_v2 lost seven of ten cases to a single wiring gap: seven
``case.toml`` files declared ``plan_adherence``, the case validator accepted it
(it is in ``KNOWN_METRICS``), and ``metrics.build_metric`` then raised
``ValueError: unknown single-turn metric`` - *after* the agent had already run,
so no report was written for any of them. These tests close that gap: every
metric a single-turn case may declare is buildable, and every active case builds
all of its metrics through the builder its own suite uses.

Run with plain ``pytest tests/test_eval_metric_registry.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.evals.harness.case import CONVERSATIONAL_METRICS, KNOWN_METRICS  # noqa: E402
from tests.evals.harness.case import discover_cases, load_case  # noqa: E402
from tests.evals.metrics import (  # noqa: E402
    DEFAULT_THRESHOLDS,
    build_conversational_metric,
    build_metric,
    resolve_metric_keys,
)

# Declared in the case schema but deliberately not buildable yet (documented as
# "optional / phase 2" in DESIGN.md). They must stay out of cases rather than be
# accepted and then crash after the agent has already run.
NOT_YET_BUILDABLE = {"json_correctness"}


def test_every_single_turn_metric_is_buildable():
    """build_metric() must not accept a name it cannot build (the round-9 bug)."""
    unbuildable = sorted(
        name for name in KNOWN_METRICS
        if name not in CONVERSATIONAL_METRICS
        and name not in NOT_YET_BUILDABLE
        and _single_turn_build_fails(name)
    )
    assert not unbuildable, f"build_metric() has no branch for: {unbuildable}"


def test_every_conversational_metric_is_buildable():
    unbuildable = sorted(name for name in CONVERSATIONAL_METRICS
                         if _conversational_build_fails(name))
    assert not unbuildable, f"build_conversational_metric() has no branch for: {unbuildable}"


def test_not_yet_buildable_metrics_are_not_used_by_any_case():
    offenders = []
    for case in discover_cases():
        used = set(case.metrics.use) & NOT_YET_BUILDABLE
        if used:
            offenders.append(f"{case.id}: {sorted(used)}")
    assert not offenders, f"cases use unbuildable metrics: {offenders}"


def test_every_active_case_builds_all_of_its_metrics():
    """No case may reach metric construction and raise (that also loses its report)."""
    problems = []
    for case in discover_cases():
        keys = resolve_metric_keys(case)
        builder = build_conversational_metric if case.turns else build_metric
        for key in keys:
            try:
                builder(key, case)
            except Exception as exc:
                problems.append(f"{case.id}/{key}: {type(exc).__name__}: {exc}")
    assert not problems, "\n".join(problems)


def test_plan_metrics_resolve_to_a_scored_geval():
    """``plan_adherence`` must be a scored metric, not a silent pass."""
    case = _stub_case("plan_adherence")
    assert resolve_metric_keys(case) == ["plan_adherence"]
    metric = build_metric("plan_adherence", case)
    assert 0.0 < float(metric.threshold) <= 1.0, metric.threshold
    assert getattr(metric, "name", None) == "PlanAdherence", metric


def test_every_buildable_metric_has_a_default_threshold():
    case = _stub_case("correctness")
    missing = []
    for key in KNOWN_METRICS:
        if key in CONVERSATIONAL_METRICS or key in NOT_YET_BUILDABLE:
            continue
        case.metrics.use = [key]
        try:
            build_metric(key, case)
        except Exception:
            continue
        if key not in DEFAULT_THRESHOLDS:
            missing.append(key)
    assert not missing, f"buildable but no default threshold: {missing}"


# ------------------------------------------------------------------ helpers
def _stub_case(name: str):
    """A real case with its metric list narrowed to exactly one key."""
    cases = discover_cases(strict=False)
    if not cases:
        raise AssertionError("no discovered cases available for the metric-registry test")
    case = cases[0]
    case.metrics.use = [name]
    case.metrics.disable = []
    case.metrics.profile = "none"
    case.profile = "none"
    return case


def _single_turn_build_fails(name: str) -> bool:
    """True only for the round-9 failure class: the registry has no branch.

    A build that fails for a data reason (an empty ``prompt_instructions``
    list, say) is the stub case's problem, not the registry's, so those are
    ignored here and covered per-case by
    ``test_every_active_case_builds_all_of_its_metrics``.
    """
    try:
        build_metric(name, _stub_case(name))
    except ValueError as exc:
        return "unknown single-turn metric" in str(exc)
    except Exception:
        return False
    return False


def _conversational_build_fails(name: str) -> bool:
    try:
        build_conversational_metric(name, _stub_case(name))
    except ValueError as exc:
        return "unknown conversational metric" in str(exc) or "unknown metric" in str(exc)
    except Exception:
        return False
    return False


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))