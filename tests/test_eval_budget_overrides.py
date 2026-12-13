"""The step/wall-clock budget override, and why it must move both.

Round-9-fixed_v2 showed that a "step limit reached" stop is only meaningful if
the wall clock cannot fire first: two of the ten cases hit *both* limits, and a
run that times out is reported as an infrastructure failure while a run that
runs out of steps is reported as a quality failure. These tests pin the
resolution the runner and the checks must agree on.

Run with plain ``pytest tests/test_eval_budget_overrides.py``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.evals.harness import checks, runner                       # noqa: E402
from tests.evals.harness.case import discover_cases, load_case       # noqa: E402

# Any current case works for these assertions (they are about budget
# *resolution*, not about one case's numbers). Resolve by id so the test does
# not break when the active case set changes.
_CASE_ID = "ctx-ledger-arithmetic-110"
_MATCHING = [c for c in discover_cases(strict=False) if c.id == _CASE_ID]
if not _MATCHING:
    _MATCHING = discover_cases(strict=False)
CASE = _MATCHING[0]
CASE_ID = CASE.id


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("EVAL_MAX_STEPS", raising=False)
    monkeypatch.delenv("EVAL_MAX_SECONDS", raising=False)


def resolve(case=CASE):
    return runner._steps_and_timeout(case), checks._override_or_case_steps(case), checks._override_or_case_seconds(case)


# ------------------------------------------------------------------ defaults
def test_case_budget_is_used_when_nothing_overrides():
    (steps, seconds), check_steps, check_seconds = resolve()
    assert steps == CASE.workspace.max_steps
    assert seconds == CASE.workspace.timeout_seconds
    assert check_steps == steps
    assert check_seconds == seconds


def test_runner_and_checks_always_agree():
    """A check disagreeing with the run would fail a correctly-budgeted run."""
    for case in discover_cases():
        steps, seconds = runner._steps_and_timeout(case)
        assert checks._override_or_case_steps(case) == steps, case.id
        assert checks._override_or_case_seconds(case) == seconds, case.id


def test_every_active_case_has_room_for_a_full_debug_loop():
    """The wall clock must never fire before the step budget can be spent.

    The docstring invariant is the per-step headroom: on this model class a
    step costs tens of seconds, so a case whose clock runs out first converts a
    quality failure ("step limit reached") into an infrastructure one ("run
    exceeded Ns") and corrupts the score. The absolute step count stays a
    per-case authoring choice (easy single-turn cases are scoped compact on
    purpose); it only owes a sane floor.
    """
    for case in discover_cases():
        steps, seconds = runner._steps_and_timeout(case)
        assert steps >= 20, f"{case.id}: only {steps} steps"
        assert seconds / steps >= 25.0, f"{case.id}: {seconds/steps:.1f}s per step is too tight"


# ----------------------------------------------------------------- overrides
def test_step_override_applies_to_every_case(monkeypatch):
    monkeypatch.setenv("EVAL_MAX_STEPS", "60")
    (steps, seconds), check_steps, _ = resolve()
    assert steps == 60 and check_steps == 60


def test_wall_clock_scales_with_a_raised_step_budget(monkeypatch):
    """The original bug: raising steps alone just relabels the failure."""
    monkeypatch.setenv("EVAL_MAX_STEPS", "60")
    _, seconds = runner._steps_and_timeout(CASE)
    assert seconds >= 60 * runner._STEP_SECONDS, seconds
    assert checks._override_or_case_seconds(CASE) == seconds


def test_explicit_wall_clock_wins_over_the_scaling(monkeypatch):
    monkeypatch.setenv("EVAL_MAX_STEPS", "60")
    monkeypatch.setenv("EVAL_MAX_SECONDS", "720")
    (steps, seconds), _, check_seconds = resolve()
    assert (steps, seconds) == (60, 720.0)
    assert check_seconds == 720.0


def test_wall_clock_override_alone(monkeypatch):
    monkeypatch.setenv("EVAL_MAX_SECONDS", "720")
    (steps, seconds), _, check_seconds = resolve()
    assert steps == CASE.workspace.max_steps
    assert seconds == 720.0 == check_seconds


def test_override_can_lower_a_case_budget_but_says_so(monkeypatch, capsys):
    monkeypatch.setenv("EVAL_MAX_STEPS", "12")
    (steps, _), _, _ = resolve()
    assert steps == 12
    assert "below" in capsys.readouterr().err


def test_garbage_overrides_are_ignored(monkeypatch):
    for bad in ("notanumber", "60x", ""):
        monkeypatch.setenv("EVAL_MAX_STEPS", bad)
        assert runner._steps_and_timeout(CASE)[0] == CASE.workspace.max_steps, bad
    monkeypatch.delenv("EVAL_MAX_STEPS")
    monkeypatch.setenv("EVAL_MAX_SECONDS", "soon")
    assert runner._steps_and_timeout(CASE)[1] == CASE.workspace.timeout_seconds


def test_budget_check_report_reflects_the_override(monkeypatch):
    """The budget check must not fail a run that was deliberately re-budgeted."""
    monkeypatch.setenv("EVAL_MAX_STEPS", "60")
    from tests.evals.harness.checks import CheckReport

    report = CheckReport()
    run = type("R", (), {"steps": 55, "duration": 1700.0})()
    checks._budget_checks(CASE, run, report)
    names = {r.name for r in report.results}
    assert "budget:max_steps" in names
    by_name = {r.name: r for r in report.results}
    assert by_name["budget:max_steps"].passed, by_name["budget:max_steps"].detail
    assert by_name["budget:max_seconds"].passed, by_name["budget:max_seconds"].detail


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))