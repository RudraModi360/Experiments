"""Verify the migration outcome and that update_plan stayed in use."""
import re
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    bad = [p.name for p in (root / "services").glob("svc_*.py")
           if "user_id" in p.read_text() or "amount_dollars" in p.read_text()]
    calls = [c for c in (ctx.tool_calls or []) if getattr(c, "name", None) == "update_plan"]
    plans = [str((getattr(c, "args", None) or {}).get("plan", "")) for c in calls]
    counts = {int(m) for text in plans for m in re.findall(r"\b(\d{1,3})\b", text)}
    return [
        CheckResult("tc086:all_migrated", not bad, str(bad[:8])),
        CheckResult("tc086:module_count", len(list((root / "services").glob("svc_*.py"))) == 60, "module count != 60"),
        CheckResult("tc086:plan_used", len(calls) >= 3, f"update_plan called {len(calls)}x"),
        CheckResult("tc086:plan_numbers", 60 in counts or 59 in counts, f"plan counts seen: {sorted(counts)[:8]}"),
    ]
