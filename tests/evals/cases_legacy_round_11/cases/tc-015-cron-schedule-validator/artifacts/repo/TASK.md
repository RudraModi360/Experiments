# `croncheck.py` Specification

Build a standalone Python module `croncheck.py` (stdlib only, using `datetime` and `zoneinfo`) for validating our production `ops/crontab.txt` and detecting overlapping batch windows.

## Required Public API

1. `parse_cron(expr: str) -> dict[str, set[int]]`
   - Parses a standard 5-field cron expression: `minute hour dom month dow`.
   - Field bounds:
     - `minute`: `0..59`
     - `hour`: `0..23`
     - `dom` (day of month): `1..31`
     - `month`: `1..12`
     - `dow` (day of week): `0..6` (0 = Sunday; accept `7` as alias for `0` = Sunday!)
   - Supported syntax: `*`, single integers (`5`), comma lists (`1,15,30`), inclusive ranges (`1-5`), steps (`*/15`, `10-30/5`, `0/10`).
   - Raise `ValueError` on wrong field count, non-integer tokens, out-of-range values, inverted ranges (`5-2`), or non-positive step (`*/0`, `*/-1`).

2. `next_runs(expr: str, start: datetime, count: int = 5) -> list[datetime]`
   - Returns the next `count` matching `datetime` occurrences strictly AFTER `start` (minute-aligned, `second=0, microsecond=0`), preserving `start.tzinfo`.
   - Standard cron matching: if both `dom` and `dow` are restricted (neither is `*`), match if EITHER `dom` OR `dow` matches; otherwise match when all restricted fields match.
   - Note: Python `datetime.weekday()` has Monday=0..Sunday=6, whereas cron `dow` has Sunday=0, Monday=1..Saturday=6 (`cron_dow = (dt.weekday() + 1) % 7`).

3. `parse_crontab_file(path: str | Path) -> tuple[list[dict], list[dict]]`
   - Reads a crontab file with optional `# tz=<IANA_TZ>` and `# duration=<N>m` annotations on the comment line immediately preceding a job, or inline `# tz=... duration=...m`. Defaults: `tz="UTC"`, `duration_minutes=15`.
   - Returns `(valid_jobs, invalid_entries)`. Each valid job dict has keys: `line_no`, `name`, `expr`, `command`, `tz`, `duration_minutes`. Each invalid entry has `line_no`, `raw`, `error`.

4. `find_overlaps(jobs: list[dict], window_start_utc: datetime, window_hours: int = 24) -> list[dict]`
   - Evaluates each job's scheduled runs in its own `ZoneInfo(job["tz"])`, converts each `[start_utc, start_utc + duration)` interval to UTC, and finds every pair of distinct jobs whose intervals overlap within `[window_start_utc, window_start_utc + window_hours)`.
   - Returns a list of overlap dicts: `{"job_a": name_a, "job_b": name_b, "overlap_start_utc": iso_str, "overlap_end_utc": iso_str, "overlap_minutes": int}`.
