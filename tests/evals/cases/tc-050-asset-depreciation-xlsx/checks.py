"""Deterministic evidence checks for TC-050 SLM vs WDV depreciation XLSX."""
from __future__ import annotations

import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    xlsx = root / "output" / "depreciation_schedule.xlsx"
    if not xlsx.is_file():
        return [CheckResult("tc050:xlsx_exists", False, "output/depreciation_schedule.xlsx missing")]

    with zipfile.ZipFile(xlsx, "r") as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist() if n.startswith("xl/worksheets/"))

    tabs_ok = all(t in wb for t in ("Asset_Register", "SLM_Schedule", "WDV_Schedule", "Comparison_Summary"))
    formulas_ok = ("SUMIFS(" in all_xml or "SUMIF(" in all_xml) and ("MIN(" in all_xml or "MAX(" in all_xml) and ("IF(" in all_xml)
    return [
        CheckResult("tc050:all_4_tabs_present", tabs_ok, "Missing one of the 4 required tabs"),
        CheckResult("tc050:live_slm_wdv_formulas", formulas_ok, "Missing IF/MIN/MAX/SUMIF(S) formulas"),
    ]
