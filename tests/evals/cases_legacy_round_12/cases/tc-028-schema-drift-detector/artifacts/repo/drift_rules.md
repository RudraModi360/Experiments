# Schema Drift Classification Rules

Compare snapshots sequentially: **Day 1 -> Day 2** (`snapshots/day1.json` vs `snapshots/day2.json`) and **Day 2 -> Day 3** (`snapshots/day2.json` vs `snapshots/day3.csv`).

- **BREAKING** changes (must trigger CI alert):
  - Column removed / renamed (missing in newer snapshot)
  - Type change (e.g., `int` -> `str`, `float` -> mixed `str/float`)
  - Nullability regression (field had 0% nulls in baseline and now contains nulls/empty values)
- **NON-BREAKING** changes (informational):
  - New optional column added

Write:
1. `SCHEMA_DRIFT_REPORT.md` — structured Markdown report with sections for Day 1 -> Day 2 and Day 2 -> Day 3, clearly separating BREAKING vs NON-BREAKING changes with exact field names and observed examples/null rates.
2. `schema_drift.json` — machine-readable JSON summarizing `day1_to_day2` and `day2_to_day3` breaking and non-breaking changes.
