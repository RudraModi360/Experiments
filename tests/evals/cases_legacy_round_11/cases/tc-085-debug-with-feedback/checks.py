"""Verify the three root causes were fixed and tests were not edited."""
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    src = {n: (root / "svc" / f"{n}.py").read_text(errors="replace") for n in ("pipeline", "validate", "aggregate")}
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    return [
        CheckResult("tc085:pipeline", "[:-1]" not in src["pipeline"] and "[1:]" not in src["pipeline"], "slice drop remains"),
        CheckResult("tc085:validate", ">= 0" not in src["validate"], "boundary still `>=`"),
        CheckResult("tc085:aggregate", "sorted(" not in src["aggregate"], "pre-sort before grouping remains"),
        CheckResult("tc085:tests_untouched", not any(p.startswith("tests/") for p in changed), str(sorted(changed))),
    ]
