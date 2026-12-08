"""Deterministic evidence checks for TC-012 CSV normalization pipeline."""
from __future__ import annotations

import csv
import re
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    clean_p = root / "output" / "clean_events.csv"
    sum_p = root / "output" / "summary_by_region.csv"
    script_p = root / "scripts" / "normalize_events.sh"

    results = [CheckResult("tc012:script_exists", script_p.is_file(), "scripts/normalize_events.sh missing")]

    if not clean_p.is_file() or not sum_p.is_file():
        results.append(CheckResult("tc012:outputs_exist", False, "Missing clean_events.csv or summary_by_region.csv"))
        return results

    raw_lines = clean_p.read_text(encoding="utf-8").splitlines()
    with clean_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    iso_ok = all(re.fullmatch(r"2026-\d{2}-\d{2}", r["order_date"]) for r in rows)
    amt_ok = all(re.fullmatch(r"\d+\.\d{2}", r["amount"]) for r in rows)
    st_ok = all(r["status"] in {"completed", "pending", "refunded"} for r in rows)

    with sum_p.open(encoding="utf-8", newline="") as fh:
        srows = list(csv.DictReader(fh))

    regions = [r["region"] for r in srows]
    total_orders = sum(int(r["total_orders"]) for r in srows) if srows else 0

    results.extend([
        CheckResult("tc012:exact_1200_single_lines", len(raw_lines) == 1201 and len(rows) == 1200, f"lines={len(raw_lines)} rows={len(rows)}"),
        CheckResult("tc012:dates_amounts_statuses_valid", iso_ok and amt_ok and st_ok, f"iso={iso_ok} amt={amt_ok} st={st_ok}"),
        CheckResult("tc012:summary_regions_and_totals", regions == ["East-IN", "North-IN", "South-IN", "West-IN"] and total_orders == 1200, f"regions={regions} total={total_orders}"),
    ])
    return results
