"""Deterministic evidence checks for TC-031 three-way PO reconciliation."""
from __future__ import annotations

import csv
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    exc_p = root / "output" / "audit_exceptions.csv"
    rep_p = root / "AUDIT_EXCEPTION_REPORT.md"
    if not (exc_p.is_file() and rep_p.is_file()):
        return [CheckResult("tc031:outputs_exist", False, "Missing audit_exceptions.csv or AUDIT_EXCEPTION_REPORT.md")]

    with exc_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    po_ids = {r.get("po_id", "").strip() for r in rows}
    expected_blocked = {"PO-0042", "PO-0089", "PO-0115", "PO-0154", "PO-0198"}
    rep_txt = rep_p.read_text(encoding="utf-8", errors="replace")

    return [
        CheckResult("tc031:exact_5_blocked_exceptions", len(rows) == 5 and po_ids == expected_blocked, f"rows={len(rows)} po_ids={sorted(po_ids)}"),
        CheckResult("tc031:po0231_auto_approved", "PO-0231" not in po_ids and "PO-0231" in rep_txt, "PO-0231 should be exempted in CSV and documented in report"),
    ]
