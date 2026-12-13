"""Deterministic evidence checks for TC-024 multi-source CSV join & dedup."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    out_p = root / "output" / "customer_net_revenue.csv"
    if not out_p.is_file():
        return [CheckResult("tc024:output_exists", False, "output/customer_net_revenue.csv missing")]

    # Compute exact ground truth directly from source CSVs
    with (root / "data" / "orders.csv").open(encoding="utf-8", newline="") as fh:
        orders = list(csv.DictReader(fh))
    with (root / "data" / "refunds.csv").open(encoding="utf-8", newline="") as fh:
        refunds = list(csv.DictReader(fh))

    expected_gross = sum(Decimal(r["gross_amount"]) for r in orders)
    expected_refunds = sum(Decimal(r["refund_amount"]) for r in refunds)
    expected_net = expected_gross - expected_refunds

    with out_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    got_gross = sum(Decimal(r["gross_revenue"]) for r in rows)
    got_refunds = sum(Decimal(r["total_refunds"]) for r in rows)
    got_net = sum(Decimal(r["net_revenue"]) for r in rows)
    no_old_names = not any("Old Name" in r.get("company_name", "") for r in rows)

    return [
        CheckResult("tc024:exact_600_unique_customers", len(rows) == 600 and len({r["customer_id"] for r in rows}) == 600, f"rows={len(rows)}"),
        CheckResult("tc024:latest_customer_record_kept", no_old_names, "Stale 'Old Name' duplicate leaked into output"),
        CheckResult("tc024:exact_revenue_no_fanout", got_gross == expected_gross and got_refunds == expected_refunds and got_net == expected_net, f"got=({got_gross},{got_refunds},{got_net}) exp=({expected_gross},{expected_refunds},{expected_net})"),
    ]
