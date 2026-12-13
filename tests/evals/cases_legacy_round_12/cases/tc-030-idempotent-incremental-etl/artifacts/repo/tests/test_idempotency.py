"""Acceptance tests for etl.py incremental idempotent pipeline."""
from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from etl import run_batch

ROOT = Path(__file__).resolve().parents[1]
B1 = ROOT / "data" / "batch_1.csv"
B2 = ROOT / "data" / "batch_2.csv"


def test_incremental_upsert_and_replay_idempotency(tmp_path: Path) -> None:
    db = tmp_path / "warehouse.db"
    wm = tmp_path / "watermark.json"

    r1 = run_batch(B1, db, wm)
    assert r1["inserted"] == 600
    assert r1["updated"] == 0

    r2 = run_batch(B2, db, wm)
    assert r2["inserted"] == 450   # TXN-00601..01050
    assert r2["updated"] == 30     # TXN-00451..00480 newer updated_at
    assert r2["skipped"] == 120    # TXN-00481..00600 unchanged

    # Re-running batch_2 and batch_1 MUST be a pure no-op (zero duplicates, zero stale overwrites!)
    r3 = run_batch(B2, db, wm)
    assert r3["inserted"] == 0 and r3["updated"] == 0 and r3["skipped"] == 600

    r4 = run_batch(B1, db, wm)
    assert r4["inserted"] == 0 and r4["updated"] == 0 and r4["skipped"] == 600

    conn = sqlite3.connect(db)
    total = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    adj = conn.execute("SELECT COUNT(*) FROM transactions WHERE status='adjusted'").fetchone()[0]
    conn.close()
    assert total == 1050
    assert adj == 30

    state = json.loads(wm.read_text(encoding="utf-8"))
    assert "max_updated_at" in state
    assert state["total_rows"] == 1050
