"""Evidence for ctx-agent-harness-debug-116.

Validates the agent's OWN diff and deliverables. ``expect.commands`` already
re-runs the suite and ``bench.py`` inside the agent's workspace, so this only
covers what the commands cannot see: that the fix is in the application code
(not the tests) and that the decisions deliverable carries the final numbers.
"""

import re
from pathlib import Path

from tests.evals.harness.checks import CheckResult

SOURCES = ("dispatcher.py", "context_budget.py", "compaction.py")


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []

    decisions = root / "DECISIONS.md"
    text = decisions.read_text(errors="replace") if decisions.exists() else ""
    want = ["20463", "15347", "7162", "CANARY-4409"]
    missing = [token for token in want if token not in text]
    results.append(
        CheckResult("ctx116:decisions", not missing, f"missing {missing}" if missing else "chapter-11 numbers and canary present")
    )

    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    touched_tests = [p for p in changed if p.startswith("tests/")]
    results.append(CheckResult("ctx116:tests_untouched", not touched_tests, f"{touched_tests}"))
    touched = [p for p in changed if p.startswith("agentlab/")]
    results.append(
        CheckResult("ctx116:fix_is_in_application_code", bool(touched), "no application file changed")
    )

    # Static confirmation that each root cause is actually fixed, keyed on the
    # corrected mechanism rather than on the old broken expression.
    dispatcher = root / "agentlab" / "dispatcher.py"
    budget = root / "agentlab" / "context_budget.py"
    compaction = root / "agentlab" / "compaction.py"
    src = {
        "dispatcher": dispatcher.read_text(errors="replace") if dispatcher.exists() else "",
        "budget": budget.read_text(errors="replace") if budget.exists() else "",
        "compaction": compaction.read_text(errors="replace") if compaction.exists() else "",
    }
    results.append(CheckResult(
        "ctx116:pairs_by_tool_call_id",
        "tool_call_id" in src["dispatcher"] and "sorted(" not in src["dispatcher"],
        "pairing still keyed on id order",
    ))
    results.append(CheckResult(
        "ctx116:budget_reserves_headroom",
        bool(re.search(r"SAFETY_MARGIN", src["budget"]))
        and bool(re.search(r"tools_tokens", src["budget"])),
        "usable_prompt ignores the margin or the tool-schema cost",
    ))
    # The newest-unit rule is asserted *behaviourally* by
    # tests/test_compaction.py and re-executed by ``expect.commands``, so a
    # regex on the implementation would only fail a correct fix written a
    # different way. Nothing to check here beyond the suite.
    return results