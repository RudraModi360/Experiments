"""Deterministic evidence checks for TC-032 GST multi-slab calculator."""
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
    inv_p = root / "output" / "invoice_totals.csv"
    slab_p = root / "output" / "gst_slab_summary.csv"
    if not (inv_p.is_file() and slab_p.is_file()):
        return [CheckResult("tc032:outputs_exist", False, "Missing invoice_totals.csv or gst_slab_summary.csv")]

    slabs = json.loads((root / "tax_slabs.json").read_text(encoding="utf-8"))["hsn_slabs"]
    exp_taxable = exp_cgst = exp_sgst = exp_igst = Decimal("0.00")
    with (root / "data" / "line_items.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            tv = q(Decimal(r["quantity"]) * Decimal(r["unit_price"]) - Decimal(r["discount_amount"]))
            rate = Decimal(str(slabs[r["hsn_code"]]["gst_rate"]))
            exp_taxable += tv
            if r["buyer_state"] == "Gujarat":
                half = q(tv * (rate / Decimal("200")))
                exp_cgst += half
                exp_sgst += half
            else:
                exp_igst += q(tv * (rate / Decimal("100")))

    with inv_p.open(encoding="utf-8", newline="") as fh:
        irows = list(csv.DictReader(fh))
    got_taxable = sum(Decimal(r["taxable_value"]) for r in irows)
    got_cgst = sum(Decimal(r["cgst"]) for r in irows)
    got_sgst = sum(Decimal(r["sgst"]) for r in irows)
    got_igst = sum(Decimal(r["igst"]) for r in irows)

    with slab_p.open(encoding="utf-8", newline="") as fh:
        srows = list(csv.DictReader(fh))

    return [
        CheckResult("tc032:40_invoices_5_slabs", len(irows) == 40 and len(srows) == 5, f"inv={len(irows)} slabs={len(srows)}"),
        CheckResult("tc032:exact_tax_totals", got_taxable == exp_taxable and got_cgst == exp_cgst and got_sgst == exp_sgst and got_igst == exp_igst, f"got=({got_taxable},{got_cgst},{got_sgst},{got_igst}) exp=({exp_taxable},{exp_cgst},{exp_sgst},{exp_igst})"),
    ]
