#!/usr/bin/env python3
"""Benchmark slow_queries.sql vs optimized_queries.sql and verify EXPLAIN QUERY PLAN."""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path


def run_query(conn: sqlite3.Connection, sql: str) -> tuple[list[tuple], list[str], float]:
    plan = [r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()]
    t0 = time.perf_counter()
    rows = []
    for _ in range(5):
        rows = conn.execute(sql).fetchall()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0 / 5.0
    return rows, plan, elapsed_ms


def main() -> int:
    conn = sqlite3.connect("analytics.db")
    slow_sql = Path("slow_queries.sql").read_text(encoding="utf-8")
    opt_path = Path("optimized_queries.sql")
    if not opt_path.is_file():
        print("ERROR: optimized_queries.sql not found yet", file=sys.stderr)
        return 1
    opt_sql = opt_path.read_text(encoding="utf-8")

    slow_rows, slow_plan, slow_ms = run_query(conn, slow_sql)
    opt_rows, opt_plan, opt_ms = run_query(conn, opt_sql)
    conn.close()

    print(f"Baseline avg: {slow_ms:.2f} ms | plan: {slow_plan}")
    print(f"Optimized avg: {opt_ms:.2f} ms | plan: {opt_plan}")

    if slow_rows != opt_rows:
        print(f"ERROR: Result mismatch!\nslow={slow_rows}\nopt ={opt_rows}", file=sys.stderr)
        return 1

    uses_index = any("USING INDEX" in step.upper() or "SEARCH" in step.upper() for step in opt_plan)
    scans_events = any("SCAN EVENTS" in step.upper() or "SCAN E" in step.upper() for step in opt_plan)
    if not uses_index or scans_events:
        print(f"ERROR: Optimized query still scans events table: {opt_plan}", file=sys.stderr)
        return 1

    print("BENCHMARK OK: Exact result match with indexed range scan!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
