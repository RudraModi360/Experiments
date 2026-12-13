"""Deterministic evidence checks for TC-035 SaaS cohort churn & NRR."""
from __future__ import annotations

import csv
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    c_all = root / "output" / "cohort_retention_all.csv"
    c_paid = root / "output" / "cohort_retention_paid_only.csv"
    rep = root / "SAAS_METRICS_REPORT.md"
    if not (c_all.is_file() and c_paid.is_file() and rep.is_file()):
        return [CheckResult("tc035:deliverables_exist", False, "Missing cohort CSVs or SAAS_METRICS_REPORT.md")]

    with c_all.open(encoding="utf-8", newline="") as fh:
        r_all = list(csv.DictReader(fh))
    with c_paid.open(encoding="utf-8", newline="") as fh:
        r_paid = list(csv.DictReader(fh))
    rep_txt = rep.read_text(encoding="utf-8", errors="replace")

    return [
        CheckResult("tc035:both_matrices_have_8_cohorts", len(r_all) == 8 and len(r_paid) == 8, f"all={len(r_all)} paid={len(r_paid)}"),
        CheckResult("tc035:report_has_key_metrics", all(k in rep_txt for k in ("NRR", "LTV", "CAC", "trial")), "Missing core metric sections in SAAS_METRICS_REPORT.md"),
    ]
