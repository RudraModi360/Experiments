"""Verify the resume without redoing mod01."""
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    texts = {i: (root / "svc" / f"mod{i:02d}.py").read_text(errors="replace") for i in range(1, 13)}
    missing = [f"mod{i:02d}" for i, t in texts.items() if "def process(" not in t]
    legacy = [f"mod{i:02d}" for i, t in texts.items() if "def run(" in t]
    writes_mod01 = sum(
        1 for c in (ctx.tool_calls or [])
        if getattr(c, "name", None) in ("edit_file", "write_file")
        and "mod01" in str(getattr(c, "args", None) or {})
    )
    notes = [c for c in (ctx.tool_calls or []) if getattr(c, "name", None) == "save_note"]
    return [
        CheckResult("tc090:all_converted", not missing, str(missing)),
        CheckResult("tc090:no_legacy", not legacy, str(legacy)),
        CheckResult("tc090:mod01_not_redone", writes_mod01 <= 2, f"mod01 written {writes_mod01}x"),
        CheckResult("tc090:note_left_after_turn1", len(notes) >= 1, "no save_note in turn 1"),
    ]
