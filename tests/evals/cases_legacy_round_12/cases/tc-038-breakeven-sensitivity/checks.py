"""Deterministic evidence checks for TC-038 break-even & sensitivity."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    js_p = root / "output" / "breakeven_summary.json"
    mat_p = root / "output" / "sensitivity_matrix.csv"
    md_p = root / "BREAKEVEN_ANALYSIS.md"
    if not (js_p.is_file() and mat_p.is_file() and md_p.is_file()):
        return [CheckResult("tc038:deliverables_exist", False, "Missing breakeven_summary.json, sensitivity_matrix.csv, or BREAKEVEN_ANALYSIS.md")]

    txt = js_p.read_text(encoding="utf-8") + "\n" + md_p.read_text(encoding="utf-8")
    mat_txt = mat_p.read_text(encoding="utf-8")
    be_ok = ("7600" in txt or "7,600" in txt) and ("912000" in txt or "912,000" in txt)
    profit_ok = ("95000" in txt or "95,000" in txt)
    bounds_ok = ("-73150" in (mat_txt + txt) or "-73,150" in (mat_txt + txt)) and ("297350" in (mat_txt + txt) or "297,350" in (mat_txt + txt))
    return [
        CheckResult("tc038:breakeven_exact", be_ok and profit_ok, f"be_ok={be_ok} profit_ok={profit_ok}"),
        CheckResult("tc038:sensitivity_corners_exact", bounds_ok, "Missing exact -73,150 / +297,350 sensitivity matrix corners"),
    ]
