"""Deterministic evidence checks for TC-025 XML-to-JSON transform."""
from __future__ import annotations

import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    out_p = root / "output" / "catalog.json"
    if not out_p.is_file():
        return [CheckResult("tc025:output_exists", False, "output/catalog.json missing")]
    try:
        data = json.loads(out_p.read_text(encoding="utf-8"))
    except Exception as exc:
        return [CheckResult("tc025:valid_json", False, str(exc))]

    prods = data.get("products") or []
    types_ok = True
    arrays_ok = True
    for p in prods:
        if not isinstance(p.get("active"), bool):
            types_ok = False
        if not isinstance(p.get("tags"), list) or not isinstance(p.get("variants"), list):
            arrays_ok = False
        for v in p.get("variants") or []:
            if not isinstance(v.get("price"), (int, float)) or isinstance(v.get("price"), bool):
                types_ok = False
            if not isinstance(v.get("stock"), int) or isinstance(v.get("stock"), bool):
                types_ok = False

    return [
        CheckResult("tc025:exact_350_products", data.get("product_count") == 350 and len(prods) == 350, f"count={data.get('product_count')} len={len(prods)}"),
        CheckResult("tc025:consistent_arrays", arrays_ok, "Single-element tags or variants not serialized as arrays"),
        CheckResult("tc025:strict_types", types_ok and data.get("version") == "2.1" and data.get("currency") == "INR", f"types_ok={types_ok}"),
    ]
