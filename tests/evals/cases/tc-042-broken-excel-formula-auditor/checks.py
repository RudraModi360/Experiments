"""Deterministic evidence checks for TC-042 broken Excel formula auditor."""
from __future__ import annotations

import zipfile
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    fixed = root / "fixed_model.xlsx"
    rep = root / "FORMULA_AUDIT_REPORT.md"
    if not fixed.is_file():
        return [CheckResult("tc042:fixed_exists", False, "fixed_model.xlsx missing")]

    with zipfile.ZipFile(fixed, "r") as zf:
        all_xml = "\n".join(
            zf.read(n).decode("utf-8", errors="replace")
            for n in zf.namelist()
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )

    no_ref = "#REF!" not in all_xml and "Assumption'!" not in all_xml
    no_hardcode = "999999" not in all_xml
    has_iferror = "IFERROR(" in all_xml
    has_sum_m10 = "SUM(B10:M10)" in all_xml
    sign_fixed = ("B6-B10" in all_xml) and ("B6+B10" not in all_xml)
    no_circular = "B13*0.10" not in all_xml and "B13*0.1" not in all_xml
    return [
        CheckResult("tc042:broken_untouched", "broken_model.xlsx" not in changed, str(sorted(changed))),
        CheckResult("tc042:all_7_bugs_repaired", no_ref and no_hardcode and has_iferror and has_sum_m10 and sign_fixed and no_circular, f"no_ref={no_ref} no_hc={no_hardcode} iferr={has_iferror} m10={has_sum_m10} sign={sign_fixed} noncirc={no_circular}"),
        CheckResult("tc042:audit_doc_present", rep.is_file() and rep.stat().st_size >= 500, "FORMULA_AUDIT_REPORT.md missing or short"),
    ]
