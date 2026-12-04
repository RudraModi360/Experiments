"""Recompute the tariff totals from the raw meter data."""

import csv
from pathlib import Path

from tests.evals.harness.checks import CheckResult

EXPECTED = {1: 76.88, 2: 104.16, 3: 115.32}


def check(ctx):
    root = Path(ctx.workspace.root)
    totals = {1: 0.0, 2: 0.0, 3: 0.0}
    with (root / "meters" / "electricity.csv").open() as handle:
        for row in csv.DictReader(handle):
            month = int(row["timestamp"][5:7])
            rate = 0.10 if row["timestamp"] < "2026-02-01" else 0.15
            totals[month] += float(row["kwh"]) * rate
    ok = all(abs(totals[m] - EXPECTED[m]) < 0.05 for m in EXPECTED)
    report = root / "billing_report.md"
    text = report.read_text() if report.exists() else ""
    return [
        CheckResult("ctx113:totals", ok, str(totals)),
        CheckResult("ctx113:canary", "METER-CANARY-4407" in text, "first-reading canary missing"),
    ]
