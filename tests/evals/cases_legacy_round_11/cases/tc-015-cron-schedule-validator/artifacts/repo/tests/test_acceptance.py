"""Acceptance suite for croncheck.py."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import croncheck

CRONTAB = Path(__file__).resolve().parents[1] / "ops" / "crontab.txt"


def test_parse_basic_and_ranges_and_steps() -> None:
    parsed = croncheck.parse_cron("*/15 6-18/3 1,15 * 1-5")
    assert parsed["minute"] == {0, 15, 30, 45}
    assert parsed["hour"] == {6, 9, 12, 15, 18}
    assert parsed["dom"] == {1, 15}
    assert parsed["month"] == set(range(1, 13))
    assert parsed["dow"] == {1, 2, 3, 4, 5}

    # dow=7 is Sunday alias for 0
    sun = croncheck.parse_cron("0 3 * * 7")
    assert sun["dow"] == {0}


def test_parse_rejects_invalid_expressions() -> None:
    for bad in ("60 * * * *", "* 24 * * *", "0 10-5 * * *", "*/0 * * * *", "* * * *", "a * * * *"):
        with pytest.raises(ValueError):
            croncheck.parse_cron(bad)


def test_next_runs_utc_and_ist() -> None:
    start = datetime(2026, 12, 6, 14, 10, 0, tzinfo=timezone.utc)
    runs = croncheck.next_runs("*/15 * * * *", start, count=3)
    assert runs == [
        datetime(2026, 12, 6, 14, 15, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 6, 14, 30, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 6, 14, 45, 0, tzinfo=timezone.utc),
    ]

    ist = ZoneInfo("Asia/Kolkata")
    start_ist = datetime(2026, 12, 6, 2, 0, 0, tzinfo=ist)
    ist_runs = croncheck.next_runs("15 2 * * *", start_ist, count=2)
    assert ist_runs[0] == datetime(2026, 12, 6, 2, 15, 0, tzinfo=ist)
    assert ist_runs[1] == datetime(2026, 12, 7, 2, 15, 0, tzinfo=ist)


def test_crontab_file_parsing_and_timezone_overlaps() -> None:
    valid, invalid = croncheck.parse_crontab_file(CRONTAB)
    assert len(invalid) == 2
    assert len(valid) == 8

    # Check 24h window starting 2026-12-06 00:00 UTC (Sunday)
    window_start = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)
    overlaps = croncheck.find_overlaps(valid, window_start, window_hours=24)
    pairs = {tuple(sorted((o["job_a"], o["job_b"]))) for o in overlaps}
    assert ("ist_ledger_etl", "nightly_db_backup") in pairs
    assert ("nightly_db_backup", "settlement_reconcile") in pairs
