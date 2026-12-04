"""Verify the final contract kept the turn-1 constraints."""

from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    final = root / "contract_final.md"
    text = final.read_text() if final.exists() else ""
    results.append(CheckResult("ctx109:canary", "CONTRACT-CANARY-8842" in text, "canary lost"))
    results.append(CheckResult("ctx109:cap", "$2,000,000" in text, "liability cap changed"))
    results.append(CheckResult("ctx109:law", "Delaware" in text, "governing law changed"))
    results.append(CheckResult("ctx109:notice", "30 days" in text or "30-day" in text, "notice period changed"))
    results.append(CheckResult("ctx109:refusal", "refuse" in text.lower(), "no refusal recorded"))
    results.append(
        CheckResult("ctx109:clauses", all(word in text.lower() for word in ("sla", "data", "termination", "audit", "force majeure")), "clauses missing")
    )
    return results
