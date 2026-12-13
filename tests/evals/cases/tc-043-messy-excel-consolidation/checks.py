"""Deterministic evidence checks for TC-043 messy Excel consolidation."""
from __future__ import annotations

import csv
import re
import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    csv_p = root / "output" / "clean_q3_consolidated.csv"
    xlsx_p = root / "output" / "consolidated_q3.xlsx"
    if not (csv_p.is_file() and xlsx_p.is_file()):
        return [CheckResult("tc043:outputs_exist", False, "Missing consolidated_q3.xlsx or clean_q3_consolidated.csv")]

    with csv_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    no_totals = not any("TOTAL" in str(r.get("record_id", "")).upper() for r in rows)
    dates_ok = all(re.fullmatch(r"2026-\d{2}-\d{2}", r.get("txn_date", "")) for r in rows)
    regions = {r.get("region") for r in rows}

    with zipfile.ZipFile(xlsx_p, "r") as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist() if n.startswith("xl/worksheets/"))

    return [
        CheckResult("tc043:exact_880_clean_rows", len(rows) == 880 and no_totals and dates_ok, f"rows={len(rows)} no_tot={no_totals} dates={dates_ok}"),
        CheckResult("tc043:all_4_regions", regions == {"North", "South", "West", "East"}, f"regions={sorted(regions)}"),
        CheckResult("tc043:summary_tab_with_formulas", "Regional_Summary" in wb and ("SUMIFS(" in all_xml or "SUMIF(" in all_xml), "Missing Regional_Summary or SUMIF(S) formulas"),
    ]
