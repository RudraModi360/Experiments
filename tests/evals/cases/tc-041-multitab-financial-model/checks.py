"""Deterministic evidence checks for TC-041 multi-tab financial model."""
from __future__ import annotations

import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    xlsx = root / "output" / "fy2026_model.xlsx"
    audit = root / "FORMULA_AUDIT.md"
    if not xlsx.is_file():
        return [CheckResult("tc041:xlsx_exists", False, "output/fy2026_model.xlsx missing")]

    with zipfile.ZipFile(xlsx, "r") as zf:
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_sheets_xml = "\n".join(
            zf.read(n).decode("utf-8", errors="replace")
            for n in zf.namelist()
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )

    tabs_ok = all(t in wb_xml for t in ("Assumptions", "Raw_Sales", "Budget_Targets", "Summary"))
    formulas_ok = ("SUMIFS(" in all_sheets_xml) and ("IFERROR(" in all_sheets_xml) and ("Assumptions!" in all_sheets_xml)
    no_errors = all(err not in all_sheets_xml for err in ("#REF!", "#DIV/0!", "#NAME?", "#VALUE!"))
    return [
        CheckResult("tc041:four_tabs_present", tabs_ok, "Missing one of Assumptions/Raw_Sales/Budget_Targets/Summary"),
        CheckResult("tc041:live_cross_sheet_formulas", formulas_ok, "Missing SUMIFS, IFERROR, or Assumptions! formula refs"),
        CheckResult("tc041:no_excel_errors", no_errors, "Formula error string found in workbook XML"),
        CheckResult("tc041:audit_report_exists", audit.is_file() and audit.stat().st_size >= 300, "FORMULA_AUDIT.md missing"),
    ]
