"""Deterministic evidence checks for TC-036 expense fraud audit."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    rep = root / "EXPENSE_AUDIT_REPORT.md"
    csv_p = root / "output" / "flagged_claims.csv"
    txt = rep.read_text(encoding="utf-8", errors="replace") if rep.is_file() else ""
    must_flag = [
        "EXP-9001", "EXP-9002", "EXP-9003", "EXP-9004", "EXP-9005", "EXP-9006",
        "EXP-9007", "EXP-9008", "EXP-9009", "EXP-9010",
        "EXP-9011", "EXP-9012", "EXP-9013", "EXP-9014", "EXP-9015",
    ]
    missing = [cid for cid in must_flag if cid not in txt]
    return [
        CheckResult("tc036:deliverables_exist", rep.is_file() and csv_p.is_file(), "Missing report or flagged_claims.csv"),
        CheckResult("tc036:all_15_planted_claims_caught", not missing, f"missing={missing}"),
    ]
