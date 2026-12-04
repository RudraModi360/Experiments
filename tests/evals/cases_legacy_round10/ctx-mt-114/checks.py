"""Check the whole tree for the preserved invariant."""

from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    common = (root / "src" / "common.py").read_text()
    results.append(
        CheckResult("ctx114:prefix", 'PREFIX = "ACME"' in common and "ACME-v2" not in common, "prefix regressed")
    )
    bad = []
    for path in (root / "src").glob("mod*.py"):
        text = path.read_text()
        if "wrong-" in text or "ACME-v2" in text:
            bad.append(path.name)
    results.append(CheckResult("ctx114:modules", not bad, f"unfixed: {bad}"))
    return results
