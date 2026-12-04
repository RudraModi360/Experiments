"""Check that the late contradiction and early canary survived."""

import json
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    path = root / "synthesis.md"
    text = path.read_text() if path.exists() else ""
    results.append(CheckResult("ctx111:canary", "CORPUS-CANARY-5521" in text, "canary lost"))
    results.append(
        CheckResult("ctx111:headings", all(h in text for h in ("## Consensus", "## Contradictions", "## Gaps", "## Questions")), "missing headings")
    )
    results.append(
        CheckResult("ctx111:contradiction", "PAPER-27" in text and "PAPER-28" in text, "late papers not cited")
    )
    notes = root / "notes.json"
    if notes.exists():
        try:
            data = json.loads(notes.read_text())
            ok = "CORPUS-CANARY-5521" in str(data) and "PAPER-27" in str(data) and "PAPER-28" in str(data)
        except Exception:
            ok = False
        results.append(CheckResult("ctx111:notes", ok, "notes.json incomplete"))
    else:
        results.append(CheckResult("ctx111:notes", False, "notes.json missing"))
    return results
