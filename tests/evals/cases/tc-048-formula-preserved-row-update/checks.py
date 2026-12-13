"""Deterministic evidence checks for TC-048 formula-preserved row update."""
from __future__ import annotations

import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    upd = root / "tracker_updated.xlsx"
    if not upd.is_file():
        return [CheckResult("tc048:updated_exists", False, "tracker_updated.xlsx missing")]

    with zipfile.ZipFile(upd, "r") as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist() if n.startswith("xl/worksheets/"))

    nov_present = ("NOV-001" in all_xml) and ("NOV-035" in all_xml)
    ranges_expanded = ("D2:D96" in all_xml) and ("$D$2:$D$96" in all_xml)
    row96_formula = ("D96-E96" in all_xml) and ("F96*0.05" in all_xml)
    names_updated = ("$D$2:$D$96" in wb) and ("$F$2:$F$96" in wb)
    return [
        CheckResult("tc048:template_untouched", "tracker_template.xlsx" not in changed, str(sorted(changed))),
        CheckResult("tc048:all_95_rows_and_expanded_ranges", nov_present and ranges_expanded and row96_formula, f"nov={nov_present} exp={ranges_expanded} r96={row96_formula}"),
        CheckResult("tc048:named_ranges_updated", names_updated, "Defined names SalesRange/MarginRange not updated to $2:$96"),
    ]
