"""Deterministic evidence checks for TC-049 merged-cell ERP sheet cleanup."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    csv_p = root / "output" / "clean_erp_data.csv"
    xlsx_p = root / "output" / "clean_erp_data.xlsx"
    if not (csv_p.is_file() and xlsx_p.is_file()):
        return [CheckResult("tc049:outputs_exist", False, "Missing clean_erp_data.csv or clean_erp_data.xlsx")]

    with csv_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    no_blanks = all(r.get("Region") and r.get("Category") and r.get("Invoice_No", "").startswith("ERP-") for r in rows)
    # Recompute exact grand total from deterministic formula
    exp_units = 0
    exp_amt = Decimal("0.00")
    inv_seq = 1
    for r_idx in range(4):
        for c_idx in range(4):
            for k in range(20):
                u = 5 + ((inv_seq * 3) % 40)
                amt = Decimal(str(round(u * (180 + (r_idx * 40 + c_idx * 25 + k * 7)), 2)))
                exp_units += u
                exp_amt += amt
                inv_seq += 1

    got_units = sum(int(r["Units"]) for r in rows)
    got_amt = sum(Decimal(r["Amount_INR"]) for r in rows)
    return [
        CheckResult("tc049:exact_320_tidy_rows", len(rows) == 320 and no_blanks, f"rows={len(rows)} no_blanks={no_blanks}"),
        CheckResult("tc049:exact_grand_total_match", got_units == exp_units and got_amt == exp_amt, f"got=({got_units},{got_amt}) exp=({exp_units},{exp_amt})"),
    ]
