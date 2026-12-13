"""Deterministic evidence checks for TC-046 Excel-to-Markdown exec summary."""
from __future__ import annotations

import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    md = root / "EXECUTIVE_SUMMARY.md"
    js = root / "output" / "kpi_extract.json"
    if not (md.is_file() and js.is_file()):
        return [CheckResult("tc046:deliverables_exist", False, "Missing EXECUTIVE_SUMMARY.md or kpi_extract.json")]
    txt = md.read_text(encoding="utf-8", errors="replace")
    json.loads(js.read_text(encoding="utf-8"))
    req = ["31.8", "7.1", "Bengaluru", "Mumbai", "Vadodara", "Kolkata", "Jaipur", "API_Webhooks"]
    missing = [t for t in req if t not in txt]
    return [
        CheckResult("tc046:all_kpis_and_risks_cited", not missing, f"missing={missing}"),
    ]
