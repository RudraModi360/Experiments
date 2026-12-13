"""Deterministic evidence checks for TC-054 DOCX & PDF extraction synthesis."""
from __future__ import annotations

import csv
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    csv_p = root / "output" / "action_tracker.csv"
    md_p = root / "SYNTHESIS_BRIEF.md"
    if not (csv_p.is_file() and md_p.is_file()):
        return [CheckResult("tc054:deliverables_exist", False, "Missing action_tracker.csv or SYNTHESIS_BRIEF.md")]

    with csv_p.open(encoding="utf-8", newline="") as fh:
        rows = {r["action_id"].strip(): r for r in csv.DictReader(fh)}

    overrides_ok = (
        rows.get("ACT-02", {}).get("due_date", "").strip() == "2026-12-12"
        and "Kiran Mehta" in rows.get("ACT-05", {}).get("owner", "")
    )
    cfo_ok = all("cfo" in rows.get(aid, {}).get("approval_required", "").lower() for aid in ("ACT-02", "ACT-04", "ACT-05"))
    non_cfo_ok = all("cfo" not in rows.get(aid, {}).get("approval_required", "").lower() for aid in ("ACT-01", "ACT-03"))
    return [
        CheckResult("tc054:exact_5_actions", len(rows) == 5, f"count={len(rows)}"),
        CheckResult("tc054:email_overrides_applied", overrides_ok, f"ACT-02={rows.get('ACT-02')} ACT-05={rows.get('ACT-05')}"),
        CheckResult("tc054:cfo_dual_signoff_accurate", cfo_ok and non_cfo_ok, f"cfo_ok={cfo_ok} non_cfo_ok={non_cfo_ok}"),
    ]
