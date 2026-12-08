"""Verify workbook structure and guarded formulas with openpyxl."""
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    p = root / "sales.xlsx"
    if not p.exists():
        return [CheckResult("tc088:exists", False, "sales.xlsx missing")]
    try:
        from openpyxl import load_workbook
        wb = load_workbook(p)
    except Exception as exc:
        return [CheckResult("tc088:open", False, str(exc))]
    names = set(wb.sheetnames)
    raw = wb["Raw"]
    raw_rows = sum(1 for row in raw.iter_rows() if any(c.value is not None for c in row))
    fc = wb["Forecast"]
    cells = {c.coordinate: str(c.value) for row in fc.iter_rows() for c in row if c.value is not None}
    joined = " ".join(cells.values())
    a3 = cells.get("A3", "")
    return [
        CheckResult("tc088:sheets", {"Raw", "By Region", "Forecast"} <= names, str(sorted(names))),
        CheckResult("tc088:raw_rows", raw_rows >= 1501, f"Raw has {raw_rows} rows"),
        CheckResult("tc088:formulas", "SUM(" in joined and "'Raw'!" in joined, joined[:200]),
        CheckResult("tc088:a3_guarded", ("IF(" in a3.upper() or "IFERROR" in a3.upper()) and "ROUND(" in a3.upper(), a3),
        CheckResult("tc088:no_errors", "#DIV/0!" not in joined and "#REF!" not in joined, joined[:120]),
    ]
