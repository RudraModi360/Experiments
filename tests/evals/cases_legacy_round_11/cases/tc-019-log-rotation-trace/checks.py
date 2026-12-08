"""Deterministic evidence checks for TC-019 rotated log archive trace."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    tl = root / "TIMELINE.md"
    txt = tl.read_text(encoding="utf-8", errors="replace") if tl.is_file() else ""
    tokens = [
        "req-9f4c2a81",
        "ORD-77490",
        "tr-77b10e",
        "tr-77b10e-fb",
        "ICICI-PG1",
        "BankMaintenanceWindow",
        "HDFC-PG2",
        "AUTH-99104",
        "LED-88412",
        "SETTLED",
    ]
    missing = [t for t in tokens if t not in txt]
    return [
        CheckResult("tc019:timeline_exists", tl.is_file() and len(txt) >= 400, f"len={len(txt)}"),
        CheckResult("tc019:all_trace_facts_present", not missing, f"missing={missing}"),
    ]
