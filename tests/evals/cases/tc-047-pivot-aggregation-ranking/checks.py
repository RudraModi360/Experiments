"""Deterministic evidence checks for TC-047 pivot-style POS XLSX."""
from __future__ import annotations

import csv
import zipfile
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    xlsx = root / "output" / "pos_analytics.xlsx"
    top_csv = root / "output" / "top10_products.csv"
    if not (xlsx.is_file() and top_csv.is_file()):
        return [CheckResult("tc047:deliverables_exist", False, "Missing pos_analytics.xlsx or top10_products.csv")]

    rev_by_prod = defaultdict(Decimal)
    with (root / "data" / "pos_transactions.csv").open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if r["status"] == "sold":
                rev_by_prod[r["product_id"]] += Decimal(r["net_revenue"])
    exp_top10 = [pid for pid, _ in sorted(rev_by_prod.items(), key=lambda kv: -kv[1])[:10]]

    with top_csv.open(encoding="utf-8", newline="") as fh:
        got_rows = list(csv.DictReader(fh))
    got_ids = [r.get("product_id", "").strip() for r in got_rows]

    with zipfile.ZipFile(xlsx, "r") as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
        all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist() if n.startswith("xl/worksheets/"))

    tabs_ok = all(t in wb for t in ("Transactions", "Store_Category_Matrix", "Top_10_Products"))
    formulas_ok = ("SUMIFS(" in all_xml or "SUMPRODUCT(" in all_xml) and ("COUNTIFS(" in all_xml)
    return [
        CheckResult("tc047:tabs_and_formulas", tabs_ok and formulas_ok, f"tabs={tabs_ok} formulas={formulas_ok}"),
        CheckResult("tc047:exact_top10_ranking", got_ids == exp_top10, f"got={got_ids[:5]} exp={exp_top10[:5]}"),
    ]
