"""Recompute ledger totals independently from the invoice files."""

from pathlib import Path

from tests.evals.harness.checks import CheckResult

EXPECTED = {1: 2150.0, 2: 4550.0, 3: 6950.0, 4: 9350.0, 5: 11750.0, 6: 14150.0}


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    totals = {}
    for batch in range(1, 7):
        totals[batch] = 0.0
        for path in (root / "invoices" / f"batch{batch}").glob("*.md"):
            for line in path.read_text().splitlines():
                if line.startswith("amount: "):
                    totals[batch] += float(line.split(": ")[1])
    ok = all(abs(totals[b] - EXPECTED[b]) < 0.01 for b in EXPECTED)
    results.append(CheckResult("ctx110:recomputed", ok, str(totals)))
    report = root / "ledger_report.md"
    text = report.read_text() if report.exists() else ""
    results.append(
        CheckResult("ctx110:canary_and_duplicate", "LEDGER-CANARY-019" in text and "INV-036" in text, "canary or duplicate missing")
    )
    return results
