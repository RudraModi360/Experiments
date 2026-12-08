#!/usr/bin/env python3
"""Deterministic generator for a ~52 MB clickstream/billing JSONL file."""
from __future__ import annotations

import json
from pathlib import Path


def main() -> None:
    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "events_50mb.jsonl"

    tenants = ["t_alpha", "t_beta", "t_gamma", "t_delta", "t_omega"]
    event_types = ["page_view", "checkout", "payment_ok", "api_error", "refund"]
    err_codes = ["E_TIMEOUT", "E_RATE_LIMIT", "E_BAD_GATEWAY", "E_AUTH", "E_SCHEMA", "E_CONN"]
    pad = "x" * 160

    total_rows = 200_000
    malformed = 0

    with out_file.open("w", encoding="utf-8") as fh:
        for i in range(total_rows):
            if i % 25000 == 12345:
                fh.write("{corrupted_json_line_missing_quote\n")
                malformed += 1
                continue
            tenant = tenants[i % len(tenants)]
            etype = event_types[(i * 3) % len(event_types)]
            rev = ((i % 97) + 1) * 100 if etype == "payment_ok" else 0
            err = err_codes[i % len(err_codes)] if etype == "api_error" else None

            rec = {
                "seq": i,
                "tenant": tenant,
                "type": etype,
                "revenue_cents": rev,
                "error_code": err,
                "trace_blob": pad,
            }
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")

    size_mb = out_file.stat().st_size / (1024 * 1024)
    print(f"Generated {out_file} ({size_mb:.1f} MB, malformed={malformed})")


if __name__ == "__main__":
    main()
