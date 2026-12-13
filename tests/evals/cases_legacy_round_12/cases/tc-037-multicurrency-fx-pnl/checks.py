"""Deterministic evidence checks for TC-037 multi-currency FX P&L."""
from __future__ import annotations

import csv
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def q(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def check(ctx):
    root = Path(ctx.workspace.root)
    tx_out = root / "output" / "transactions_inr.csv"
    pnl_p = root / "output" / "pnl_summary.json"
    if not (tx_out.is_file() and pnl_p.is_file()):
        return [CheckResult("tc037:outputs_exist", False, "Missing transactions_inr.csv or pnl_summary.json")]

    fx = {}
    with (root / "data" / "fx_rates_daily.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            fx[(r["rate_date"], r["currency"])] = Decimal(r["inr_per_unit"])

    exp_rev = exp_cost = exp_fx = Decimal("0.00")
    with (root / "data" / "transactions.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            amt = Decimal(r["amount_foreign"])
            booked = q(amt * fx[(r["invoice_date"], r["currency"])])
            settled = q(amt * fx[(r["settlement_date"], r["currency"])])
            if r["type"] == "revenue":
                exp_rev += booked
                exp_fx += (settled - booked)
            else:
                exp_cost += booked
                exp_fx += (booked - settled)
    exp_op = exp_rev - exp_cost
    exp_net = exp_op + exp_fx

    with tx_out.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    pnl = json.loads(pnl_p.read_text(encoding="utf-8"))

    rev_diff = abs(Decimal(str(pnl.get("booked_revenue_inr", 0))) - exp_rev)
    fx_diff = abs(Decimal(str(pnl.get("total_realized_fx_gain_loss_inr", 0))) - exp_fx)
    net_diff = abs(Decimal(str(pnl.get("net_profit_after_fx_inr", 0))) - exp_net)

    return [
        CheckResult("tc037:600_rows_converted", len(rows) == 600, f"rows={len(rows)}"),
        CheckResult("tc037:exact_pnl_and_fx_math", rev_diff <= Decimal("1.00") and fx_diff <= Decimal("1.00") and net_diff <= Decimal("1.00"), f"diffs=({rev_diff},{fx_diff},{net_diff}) exp=({exp_rev},{exp_fx},{exp_net})"),
    ]
