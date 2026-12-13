"""Deterministic evidence checks for TC-059 policy supersession QA."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    ans = root / "POLICY_ANSWERS.md"
    txt = ans.read_text(encoding="utf-8", errors="replace") if ans.is_file() else ""
    req = ["22", "8", "1,800", "1,400", "45,000", "25,000", "60", "90", "2027-01-01"]
    missing = [t for t in req if t not in txt]
    return [
        CheckResult("tc059:answers_file_complete", ans.is_file() and not missing, f"missing={missing}"),
    ]
