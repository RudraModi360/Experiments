"""Deterministic evidence checks for TC-044 budget vs actuals variance workbook."""
from __future__ import annotations

import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    xlsx = root / "output" / "budget_variance.xlsx"
    if not xlsx.is_file():
        return [CheckResult("tc044:xlsx_exists", False, "output/budget_variance.xlsx missing")]

    with zipfile.ZipFile(xlsx, "r") as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist() if n.startswith("xl/worksheets/"))

    tabs_ok = all(t in wb for t in ("Budget", "Actuals", "Variance_Detail", "Dept_Rollup"))
    formulas_ok = ("SUMIFS(" in all_xml) and ("IFERROR(" in all_xml) and ("OVER_BUDGET" in all_xml)
    return [
        CheckResult("tc044:all_4_tabs_present", tabs_ok, "Missing one of Budget/Actuals/Variance_Detail/Dept_Rollup"),
        CheckResult("tc044:live_variance_formulas", formulas_ok, "Missing SUMIFS, IFERROR, or OVER_BUDGET flag formulas"),
    ]
