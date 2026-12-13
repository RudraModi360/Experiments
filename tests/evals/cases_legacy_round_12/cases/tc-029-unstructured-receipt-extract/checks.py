"""Deterministic evidence checks for TC-029 receipt extraction."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    out_p = root / "output" / "receipts_extracted.csv"
    if not out_p.is_file():
        return [CheckResult("tc029:csv_exists", False, "output/receipts_extracted.csv missing")]
    with out_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    expected_sum = sum(Decimal(f"{round((1000 + i * 245) * 1.18, 2):.2f}") for i in range(1, 26))
    try:
        got_sum = sum(Decimal(r["total_amount"].strip()) for r in rows)
    except Exception:
        got_sum = Decimal("-1")

    ids_ok = [r.get("receipt_id", "").strip() for r in rows] == [f"RCP-2026{i:03d}" for i in range(1, 26)]
    gstins_ok = all(len(r.get("gstin", "").strip()) == 15 for r in rows)
    return [
        CheckResult("tc029:exact_25_rows_sorted", len(rows) == 25 and ids_ok, f"rows={len(rows)} ids_ok={ids_ok}"),
        CheckResult("tc029:exact_total_sum", got_sum == expected_sum, f"got={got_sum} exp={expected_sum}"),
        CheckResult("tc029:valid_gstins", gstins_ok, "One or more GSTINs not 15 chars"),
    ]
