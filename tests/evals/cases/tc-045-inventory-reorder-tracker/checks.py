"""Deterministic evidence checks for TC-045 inventory reorder XLSX."""
from __future__ import annotations

import csv
import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    xlsx = root / "output" / "inventory_reorder.xlsx"
    urg = root / "output" / "urgent_po_list.csv"
    if not (xlsx.is_file() and urg.is_file()):
        return [CheckResult("tc045:deliverables_exist", False, "Missing inventory_reorder.xlsx or urgent_po_list.csv")]

    with zipfile.ZipFile(xlsx, "r") as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist() if n.startswith("xl/worksheets/"))

    with urg.open(encoding="utf-8", newline="") as fh:
        urows = list(csv.DictReader(fh))

    tabs_ok = all(t in wb for t in ("Stock_Data", "Sales_Velocity", "Suppliers", "Reorder_Dashboard"))
    formulas_ok = ("IFERROR(" in all_xml) and ("URGENT" in all_xml) and ("SUMIF" in all_xml)
    return [
        CheckResult("tc045:tabs_and_formulas", tabs_ok and formulas_ok, f"tabs={tabs_ok} formulas={formulas_ok}"),
        CheckResult("tc045:urgent_skus_exported", len(urows) >= 20, f"urgent_rows={len(urows)}"),
    ]
