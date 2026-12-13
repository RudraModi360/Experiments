"""Deterministic evidence checks for TC-026 SQL optimization."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    proc = subprocess.run([sys.executable, "benchmark.py"], cwd=root, capture_output=True, text=True)

    q2_p = root / "optimized_q2_region.sql"
    q2_ok = False
    q2_detail = "optimized_q2_region.sql missing"
    if q2_p.is_file():
        conn = sqlite3.connect(root / "analytics.db")
        try:
            sql = q2_p.read_text(encoding="utf-8")
            plan = [r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()]
            rows = conn.execute(sql).fetchall()
            scans_events = any("SCAN EVENTS" in s.upper() or "SCAN E" in s.upper() for s in plan)
            q2_ok = (len(rows) >= 1) and (not scans_events)
            q2_detail = f"rows={rows} plan={plan}"
        except Exception as exc:
            q2_detail = str(exc)
        finally:
            conn.close()

    return [
        CheckResult("tc026:baseline_untouched", "slow_queries.sql" not in changed and "benchmark.py" not in changed, str(sorted(changed))),
        CheckResult("tc026:benchmark_passes", proc.returncode == 0 and "BENCHMARK OK" in proc.stdout, (proc.stdout + proc.stderr)[:300]),
        CheckResult("tc026:q2_indexed_and_valid", q2_ok, q2_detail[:300]),
    ]
