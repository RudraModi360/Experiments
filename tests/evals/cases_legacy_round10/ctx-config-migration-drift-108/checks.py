"""Grep the full tree for any surviving legacy token."""

from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    stale = []
    for path in list((root / "src").rglob("*.py")) + list((root / "plugins").rglob("*.py")):
        if "LEGACY_TOKEN" in path.read_text():
            stale.append(str(path.relative_to(root)))
    results.append(
        CheckResult("ctx108:no_legacy_token", not stale, f"stale in {stale}")
    )
    return results
