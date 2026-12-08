"""Nightly clickstream event aggregator (OOM-prone readlines implementation)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


def summarize_events(path: str | Path) -> dict[str, Any]:
    """Aggregate a large JSONL event file into per-tenant metrics and top error codes."""
    p = Path(path)
    with p.open("r", encoding="utf-8") as fh:
        raw_lines = fh.readlines()

    parsed_records: list[dict[str, Any]] = []
    malformed = 0
    for line in raw_lines:
        if not line.strip():
            continue
        try:
            parsed_records.append(json.loads(line))
        except json.JSONDecodeError:
            malformed += 1

    tenants: dict[str, dict[str, int]] = {}
    error_counts: Counter[str] = Counter()

    for rec in parsed_records:
        tenant = rec["tenant"]
        bucket = tenants.setdefault(tenant, {"events": 0, "revenue_cents": 0, "errors": 0})
        bucket["events"] += 1
        bucket["revenue_cents"] += int(rec.get("revenue_cents") or 0)
        err = rec.get("error_code")
        if err:
            bucket["errors"] += 1
            error_counts[err] += 1

    top_errors = [
        [code, cnt]
        for code, cnt in sorted(error_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    ]
    return {
        "total_valid_events": len(parsed_records),
        "malformed_lines": malformed,
        "tenants": tenants,
        "top_errors": top_errors,
    }


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "data/events_50mb.jsonl"
    print(json.dumps(summarize_events(target), indent=2, sort_keys=True))
