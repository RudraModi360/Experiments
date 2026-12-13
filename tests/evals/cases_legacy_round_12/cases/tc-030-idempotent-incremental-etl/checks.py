"""Deterministic evidence checks for TC-030 idempotent incremental ETL."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_idempotency.py"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    db_ok = False
    if (root / "warehouse.db").is_file():
        conn = sqlite3.connect(root / "warehouse.db")
        tot = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        adj = conn.execute("SELECT COUNT(*) FROM transactions WHERE status='adjusted'").fetchone()[0]
        conn.close()
        db_ok = (tot == 1050 and adj == 30)
    wm_ok = False
    if (root / "watermark.json").is_file():
        wm = json.loads((root / "watermark.json").read_text(encoding="utf-8"))
        wm_ok = wm.get("total_rows") == 1050 and bool(wm.get("max_updated_at"))
    return [
        CheckResult("tc030:tests_untouched", "tests/test_idempotency.py" not in changed, str(sorted(changed))),
        CheckResult("tc030:pytest_passes", proc.returncode == 0, (proc.stdout + proc.stderr)[:300]),
        CheckResult("tc030:warehouse_and_watermark", db_ok and wm_ok, f"db_ok={db_ok} wm_ok={wm_ok}"),
    ]
