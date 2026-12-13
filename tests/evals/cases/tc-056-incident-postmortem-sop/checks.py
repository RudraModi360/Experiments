"""Deterministic evidence checks for TC-056 postmortem & SOP generator."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    pm = root / "POSTMORTEM.md"
    sop = root / "SOP_DB_POOL_RECOVERY.md"
    pm_txt = pm.read_text(encoding="utf-8", errors="replace") if pm.is_file() else ""
    sop_txt = sop.read_text(encoding="utf-8", errors="replace") if sop.is_file() else ""

    pm_tokens = ["v4.12.0", "v4.11.8", "1488", "10:12", "10:38", "10:49", "meera", "rohan", "dev", "ananya"]
    missing = [t for t in pm_tokens if t.lower() not in pm_txt.lower()]
    sop_ok = "RECONNECT checkout_pool" in sop_txt and len(sop_txt) >= 350
    return [
        CheckResult("tc056:postmortem_complete", pm.is_file() and not missing, f"missing={missing}"),
        CheckResult("tc056:sop_complete", sop_ok, "SOP_DB_POOL_RECOVERY.md missing or lacks RECONNECT step"),
    ]
