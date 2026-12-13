#!/usr/bin/env python3
"""Seed analytics.db with 50,000 events and 2,000 accounts (no secondary indexes!)."""
from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path


def main() -> None:
    db_path = Path("analytics.db")
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE accounts (
            account_id INTEGER PRIMARY KEY,
            org_name TEXT NOT NULL,
            region TEXT NOT NULL,
            plan TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE events (
            event_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
        )
        """
    )
    rng = random.Random(2026120826)
    regions = ["IN-WEST", "IN-SOUTH", "IN-NORTH", "EU-WEST", "US-EAST"]
    plans = ["free", "pro", "enterprise"]
    etypes = ["page_view", "api_call", "checkout", "invoice_paid", "refund"]
    statuses = ["ok", "ok", "ok", "ok", "failed", "pending"]

    accounts = [
        (i, f"Org_{i:04d}", regions[i % len(regions)], plans[i % len(plans)])
        for i in range(1, 2001)
    ]
    cur.executemany("INSERT INTO accounts VALUES (?,?,?,?)", accounts)

    start = datetime(2026, 1, 1, 0, 0, 0)
    events = []
    for j in range(1, 50001):
        acc = rng.randint(1, 2000)
        et = etypes[j % len(etypes)]
        st = statuses[j % len(statuses)]
        ts = (start + timedelta(minutes=j * 9)).strftime("%Y-%m-%d %H:%M:%S")
        amt = rng.randint(500, 50000) if et in ("invoice_paid", "checkout") else 0
        events.append((j, acc, et, st, ts, amt))
    cur.executemany("INSERT INTO events VALUES (?,?,?,?,?,?)", events)
    conn.commit()
    conn.close()
    print("Seeded analytics.db with 2,000 accounts and 50,000 events.")


if __name__ == "__main__":
    main()
