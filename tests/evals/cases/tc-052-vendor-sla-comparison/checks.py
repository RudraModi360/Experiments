"""Deterministic evidence checks for TC-052 vendor proposal & SLA comparison."""
from __future__ import annotations

import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    md = root / "VENDOR_COMPARISON.md"
    js = root / "output" / "vendor_scores.json"
    if not (md.is_file() and js.is_file()):
        return [CheckResult("tc052:deliverables_exist", False, "Missing VENDOR_COMPARISON.md or vendor_scores.json")]
    txt = md.read_text(encoding="utf-8", errors="replace")
    json.loads(js.read_text(encoding="utf-8"))
    # Key exact numbers: CloudPulse $4,975/mo, NimbusOps $5,612/mo (15% surcharge) + 24-mo lock-in + 99.90% breach, StrataGuard $5,200/mo + $4,000 onboarding
    has_cp = "4,975" in txt or "4975" in txt
    has_no = ("5,612" in txt or "5612" in txt) and ("15%" in txt) and ("99.90%" in txt or "99.9%" in txt)
    has_sg = ("5,200" in txt or "5200" in txt) and ("4,000" in txt or "4000" in txt)
    return [
        CheckResult("tc052:exact_tco_and_surcharge_math", has_cp and has_no and has_sg, f"cp={has_cp} nimbus={has_no} strata={has_sg}"),
    ]
