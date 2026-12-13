"""Deterministic evidence checks for TC-060 Hinglish-to-English business summary."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    csv_p = root / "output" / "pending_invoices.csv"
    md_p = root / "CLIENT_SUMMARY.md"
    if not (csv_p.is_file() and md_p.is_file()):
        return [CheckResult("tc060:deliverables_exist", False, "Missing CLIENT_SUMMARY.md or pending_invoices.csv")]

    with csv_p.open(encoding="utf-8", newline="") as fh:
        rows = {r["invoice_id"].strip(): r for r in csv.DictReader(fh)}

    expected_pending = {
        "INV-301": Decimal("65000"),
        "INV-302": Decimal("35000"),
        "INV-304": Decimal("68000"),
        "INV-305": Decimal("40000"),
        "INV-306": Decimal("150000"),
    }
    exact_match = (
        set(rows.keys()) == set(expected_pending.keys())
        and all(Decimal(rows[k]["pending_inr"].replace(",", "").strip()) == v for k, v in expected_pending.items())
    )
    return [
        CheckResult("tc060:exact_5_pending_invoices_and_balances", exact_match, f"got={ {k: rows[k].get('pending_inr') for k in rows} }"),
    ]
