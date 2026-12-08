"""Verify the reconciled Markdown report against the real ledger."""
import csv, re
from pathlib import Path
from tests.evals.harness.checks import CheckResult

RATE = 83.0


def check(ctx):
    root = Path(ctx.workspace.root)
    rows = list(csv.DictReader((root / "data" / "transactions.csv").open()))
    per = {}
    bad = []
    for r in rows:
        try:
            amt = float(r["amount"])
        except Exception:
            bad.append(r["txn_id"]); continue
        if r["currency"] not in ("USD", "INR"):
            bad.append(r["txn_id"]); continue
        inr = amt if r["currency"] == "INR" else amt * RATE
        per[r["currency"]] = per.get(r["currency"], 0) + inr
    total = sum(per.values())
    text = (root / "report.md").read_text(errors="replace") if (root / "report.md").exists() else ""
    clean_text = text.replace(",", "")
    out = [
        CheckResult("tc082:exists", bool(text), "report.md missing"),
        CheckResult("tc082:table", "|" in text and "currency" in text and "total" in text, "no markdown table"),
        CheckResult("tc082:inr", "INR" in text, "INR label missing"),
        CheckResult("tc082:total", f"{total:.2f}" in clean_text or str(int(total)) in clean_text, f"expected INR total ~{total:.2f}"),
        CheckResult("tc082:subtotals", all(f"{v:.2f}" in clean_text or str(int(v)) in clean_text for v in per.values()), "a per-currency subtotal is missing"),
        CheckResult("tc082:issues_section", "data issues" in text.lower(), "no Data issues section"),
        CheckResult("tc082:superseded", any(w in text.lower() for w in ("superseded", "v1", "no longer", "replaced")), "reversal not recorded"),
    ]
    return out
