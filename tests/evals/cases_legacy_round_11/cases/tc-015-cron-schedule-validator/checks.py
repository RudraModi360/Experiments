"""Deterministic evidence checks for TC-015 cron parser & overlap detector."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_acceptance.py"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    rep = root / "overlap_report.json"
    rep_ok = False
    if rep.is_file():
        try:
            txt = rep.read_text(encoding="utf-8")
            json.loads(txt)
            rep_ok = all(k in txt for k in ("nightly_db_backup", "ist_ledger_etl", "settlement_reconcile"))
        except Exception:
            rep_ok = False
    return [
        CheckResult("tc015:acceptance_tests_untouched", "tests/test_acceptance.py" not in changed, str(sorted(changed))),
        CheckResult("tc015:acceptance_passes", proc.returncode == 0, (proc.stdout + proc.stderr)[:300]),
        CheckResult("tc015:overlap_report_valid", rep_ok, "overlap_report.json missing, invalid JSON, or missing expected collisions"),
    ]
