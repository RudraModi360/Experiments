"""Deterministic evidence checks for TC-028 schema drift detector."""
from __future__ import annotations

import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    md_p = root / "SCHEMA_DRIFT_REPORT.md"
    js_p = root / "schema_drift.json"
    md_txt = md_p.read_text(encoding="utf-8", errors="replace") if md_p.is_file() else ""
    req = ["amount_cents", "warehouse_code", "currency", "channel", "customer_id", "acct_id", "discount_pct", "BREAKING"]
    missing = [t for t in req if t not in md_txt]

    js_ok = False
    if js_p.is_file():
        try:
            json.loads(js_p.read_text(encoding="utf-8"))
            js_ok = True
        except Exception:
            js_ok = False
    return [
        CheckResult("tc028:report_complete", not missing and len(md_txt) >= 350, f"missing={missing}"),
        CheckResult("tc028:json_valid", js_ok, "schema_drift.json missing or invalid JSON"),
    ]
