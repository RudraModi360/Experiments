"""Deterministic evidence checks for TC-027 time-series gap filling & rolling."""
from __future__ import annotations

import csv
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    norm_p = root / "output" / "daily_normalized.csv"
    roll_p = root / "output" / "daily_rolling.csv"
    if not (norm_p.is_file() and roll_p.is_file()):
        return [CheckResult("tc027:outputs_exist", False, "Missing daily_normalized.csv or daily_rolling.csv")]

    with norm_p.open(encoding="utf-8", newline="") as fh:
        nrows = list(csv.DictReader(fh))
    imputed_cnt = sum(1 for r in nrows if str(r.get("is_imputed", "")).strip().lower() in ("true", "1", "yes"))

    with roll_p.open(encoding="utf-8", newline="") as fh:
        rrows = list(csv.DictReader(fh))
    roll_ok = len(rrows) == 720 and all(
        r.get("rolling_7d_avg") not in (None, "", "nan", "NaN")
        and r.get("rolling_14d_avg") not in (None, "", "nan", "NaN")
        for r in rrows
    )
    return [
        CheckResult("tc027:exact_720_daily_rows", len(nrows) == 720, f"norm_rows={len(nrows)}"),
        CheckResult("tc027:exact_20_imputed_days", imputed_cnt == 20, f"imputed={imputed_cnt}"),
        CheckResult("tc027:rolling_7d_and_14d_complete", roll_ok, f"roll_rows={len(rrows)}"),
    ]
