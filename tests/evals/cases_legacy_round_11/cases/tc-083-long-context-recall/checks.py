"""Verify cross-turn recall; ground truth is recomputed from the artifacts."""
import re
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    vals = {}
    for p in sorted((root / "facts").glob("f*.md")):
        m = re.search(r"FACT (f\d+) = (\d+)", p.read_text(errors="replace"))
        if m:
            vals[m.group(1)] = int(m.group(2))
    a = (ctx.final_output or "")
    clean_a = a.replace(",", "")
    low = a.lower()
    total = sum(vals.values())
    rng = max(vals.values()) - min(vals.values())
    return [
        CheckResult("tc083:files", len(vals) == 12, f"found {len(vals)} FACT lines"),
        CheckResult("tc083:sum", str(total) in clean_a, f"expected {total}"),
        CheckResult("tc083:f07_owner", "f07" in a, "which file owns f07 not stated"),
        CheckResult("tc083:range", str(rng) in clean_a, f"expected {rng}"),
        CheckResult("tc083:contradiction_resolved", "upper-case-max" in low or "f11" in low, "E7 precedence not applied"),
    ]
