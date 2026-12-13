"""Deterministic evidence checks for TC-034 bank & ledger reconciliation."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    rep = root / "CASH_RECONCILIATION.md"
    csv_p = root / "output" / "reconciling_items.csv"
    txt = rep.read_text(encoding="utf-8", errors="replace") if rep.is_file() else ""

    required = [
        "BNK-9001", "BNK-9002", "BNK-9003", "BNK-9004", "BNK-9005",
        "LED-9001", "LED-9002", "LED-9003", "LED-9004", "LED-9005",
        "188", "312",
    ]
    missing = [t for t in required if t not in txt]
    return [
        CheckResult("tc034:report_and_csv_exist", rep.is_file() and csv_p.is_file(), "Missing CASH_RECONCILIATION.md or reconciling_items.csv"),
        CheckResult("tc034:all_12_reconciling_items_found", not missing, f"missing={missing}"),
    ]
