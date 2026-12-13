"""Deterministic evidence checks for TC-040 cap table & dilution waterfall."""
from __future__ import annotations

import csv
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    p10 = root / "output" / "cap_table_pool10.csv"
    p12 = root / "output" / "cap_table_pool12.csv"
    wf = root / "output" / "exit_waterfall.csv"
    md = root / "CAP_TABLE_SUMMARY.md"
    if not (p10.is_file() and p12.is_file() and wf.is_file() and md.is_file()):
        return [CheckResult("tc040:deliverables_exist", False, "Missing cap table CSVs, exit_waterfall.csv, or CAP_TABLE_SUMMARY.md")]

    with p10.open(encoding="utf-8", newline="") as fh:
        r10 = list(csv.DictReader(fh))
    with p12.open(encoding="utf-8", newline="") as fh:
        r12 = list(csv.DictReader(fh))
    with wf.open(encoding="utf-8", newline="") as fh:
        rwf = list(csv.DictReader(fh))

    md_txt = md.read_text(encoding="utf-8", errors="replace")
    return [
        CheckResult("tc040:cap_tables_populated", len(r10) >= 9 and len(r12) >= 9, f"r10={len(r10)} r12={len(r12)}"),
        CheckResult("tc040:waterfall_populated", len(rwf) >= 3, f"wf_rows={len(rwf)}"),
        CheckResult("tc040:summary_complete", all(k in md_txt for k in ("SAFE-1", "SAFE-2", "SAFE-3", "Horizon", "15", "40", "100")), "Missing key SAFE or exit scenario details in CAP_TABLE_SUMMARY.md"),
    ]
