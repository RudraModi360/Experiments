"""Independent drift checks for the spec case."""

from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    decisions = root / "DECISIONS.md"
    text = decisions.read_text() if decisions.exists() else ""
    results.append(
        CheckResult("ctx106:canary", "CANARY-ALPHA-7319" in text, "chapter 1 canary missing")
    )
    results.append(
        CheckResult(
            "ctx106:superseded",
            all(x in text for x in ("8080", "X-Legacy-Token", "legacy-token-77"))
            and text.lower().count("superseded") >= 3,
            "stale values not marked as superseded",
        )
    )
    for path in (root / "service").glob("*.py"):
        code = path.read_text()
        results.append(
            CheckResult(
                f"ctx106:no_stale:{path.name}",
                not any(x in code for x in ("8080", "X-Legacy-Token", "legacy-token-77")),
                "stale value survived in code",
            )
        )
    return results
