"""Deterministic evidence checks for TC-020 systemd/launchd static validation."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    rep = root / "VALIDATION_REPORT.md"
    txt = rep.read_text(encoding="utf-8", errors="replace") if rep.is_file() else ""

    required = [
        "auth-api.service",
        "worker-queue.service",
        "com.acme.metrics.plist",
        "com.acme.scheduler.plist",
        "8088",
        "8081",
        "9100",
        "9101",
        "legacy_bin",
        "KeepAlive",
        "/tmp/scheduler.out.log",
    ]
    missing = [tok for tok in required if tok not in txt]
    units_untouched = not any(p.startswith("units/") for p in changed)
    return [
        CheckResult("tc020:units_untouched", units_untouched, str(sorted(changed))),
        CheckResult("tc020:report_exists", rep.is_file() and len(txt) >= 400, f"len={len(txt)}"),
        CheckResult("tc020:all_findings_documented", not missing, f"missing={missing}"),
    ]
