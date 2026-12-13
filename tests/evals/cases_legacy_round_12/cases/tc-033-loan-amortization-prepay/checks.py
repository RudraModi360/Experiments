"""Deterministic evidence checks for TC-033 loan amortization & prepayment."""
from __future__ import annotations

import csv
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def _sim(principal: Decimal, annual_rate: Decimal, months: int, annual_prepay: Decimal):
    r = annual_rate / Decimal("12")
    factor = (Decimal("1") + r) ** months
    emi = (principal * r * factor / (factor - Decimal("1"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    bal = principal
    tot_int = Decimal("0.00")
    m = 0
    while bal > Decimal("0.00") and m < months + 5:
        m += 1
        interest = (bal * r).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if bal + interest <= emi:
            prin = bal
            bal = Decimal("0.00")
        else:
            prin = emi - interest
            bal -= prin
        if annual_prepay > 0 and m % 12 == 0 and bal > Decimal("0.00"):
            bal -= min(annual_prepay, bal)
        tot_int += interest
    return m, tot_int


def check(ctx):
    root = Path(ctx.workspace.root)
    b_p = root / "output" / "baseline_schedule.csv"
    p_p = root / "output" / "prepayment_schedule.csv"
    c_p = root / "output" / "prepayment_comparison.json"
    if not (b_p.is_file() and p_p.is_file() and c_p.is_file()):
        return [CheckResult("tc033:outputs_exist", False, "Missing schedule CSVs or comparison JSON")]

    exp_bm, exp_bi = _sim(Decimal("6500000"), Decimal("0.0875"), 240, Decimal("0"))
    exp_pm, exp_pi = _sim(Decimal("6500000"), Decimal("0.0875"), 240, Decimal("250000"))

    with b_p.open(encoding="utf-8", newline="") as fh:
        brows = list(csv.DictReader(fh))
    with p_p.open(encoding="utf-8", newline="") as fh:
        prows = list(csv.DictReader(fh))
    comp = json.loads(c_p.read_text(encoding="utf-8"))

    b_close = Decimal(brows[-1]["closing_balance"])
    p_close = Decimal(prows[-1]["closing_balance"])
    saved_diff = abs(Decimal(str(comp.get("interest_saved", 0))) - (exp_bi - exp_pi))

    return [
        CheckResult("tc033:baseline_240_zero_close", len(brows) == 240 and b_close == Decimal("0.00"), f"rows={len(brows)} close={b_close}"),
        CheckResult("tc033:prepay_tenure_accurate", abs(len(prows) - exp_pm) <= 1 and p_close == Decimal("0.00"), f"got_months={len(prows)} exp={exp_pm} close={p_close}"),
        CheckResult("tc033:interest_saved_accurate", saved_diff <= Decimal("250.00") and abs(int(comp.get("months_saved", 0)) - (exp_bm - exp_pm)) <= 1, f"saved_diff={saved_diff} comp={comp}"),
    ]
