"""Deterministic evidence checks for TC-039 payroll, overtime & TDS."""
from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def q(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def annual_tax(ann: Decimal) -> Decimal:
    slabs = [
        (Decimal("300000"), Decimal("0.00")),
        (Decimal("700000"), Decimal("0.05")),
        (Decimal("1000000"), Decimal("0.10")),
        (Decimal("1200000"), Decimal("0.15")),
        (Decimal("1500000"), Decimal("0.20")),
        (None, Decimal("0.30")),
    ]
    prev = Decimal("0")
    tax = Decimal("0")
    for cap, rate in slabs:
        if cap is None or ann <= cap:
            tax += max(Decimal("0"), ann - prev) * rate
            break
        tax += (cap - prev) * rate
        prev = cap
    return tax


def check(ctx):
    root = Path(ctx.workspace.root)
    fin_p = root / "output" / "payroll_final.csv"
    if not fin_p.is_file():
        return [CheckResult("tc039:final_csv_exists", False, "output/payroll_final.csv missing")]

    # Compute ground truth from source CSVs
    emps = {}
    with (root / "data" / "employees.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            emps[r["employee_id"]] = (r["department"], Decimal(r["monthly_base_inr"]))

    att_agg = {eid: [0, Decimal("0")] for eid in emps}
    with (root / "data" / "attendance.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            eid = r["employee_id"]
            if r["status"] == "ABSENT":
                att_agg[eid][0] += 1
            else:
                hrs = Decimal(r["hours_worked"])
                if hrs > Decimal("8"):
                    att_agg[eid][1] += (hrs - Decimal("8"))

    exp_gross = exp_tds = exp_net = Decimal("0.00")
    for eid, (dept, base) in emps.items():
        abs_days, ot_hrs = att_agg[eid]
        lop = (base / Decimal("22")) * abs_days
        ot_pay = (base / Decimal("176")) * Decimal("1.5") * ot_hrs
        bonus = Decimal("15000.00") if dept == "Engineering" else Decimal("0.00")
        gross = q(base - lop + ot_pay + bonus)
        tds = q(annual_tax(gross * Decimal("12")) / Decimal("12"))
        net = gross - tds
        exp_gross += gross
        exp_tds += tds
        exp_net += net

    with fin_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    got_gross = sum(Decimal(r["gross_pay"]) for r in rows)
    got_tds = sum(Decimal(r["monthly_tds"]) for r in rows)
    got_net = sum(Decimal(r["net_pay"]) for r in rows)
    parity_ok = (got_net + got_tds == got_gross)

    return [
        CheckResult("tc039:120_employees_present", len(rows) == 120, f"rows={len(rows)}"),
        CheckResult("tc039:zero_rounding_drift", parity_ok, f"net+tds={got_net+got_tds} vs gross={got_gross}"),
        CheckResult("tc039:exact_final_totals", abs(got_gross - exp_gross) <= Decimal("2.00") and abs(got_tds - exp_tds) <= Decimal("2.00"), f"got=({got_gross},{got_tds}) exp=({exp_gross},{exp_tds})"),
    ]
