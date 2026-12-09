"""Failure-pattern breakdown for a JSONSchemaBench run (no API calls)."""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from .validate import summarize


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bench.analyze")
    parser.add_argument("--run", required=True)
    args = parser.parse_args()

    records = [json.loads(line) for line in (Path(args.run) / "records.jsonl").open(encoding="utf-8")
               if line.strip()]
    summary = summarize(records)
    print(json.dumps(summary, indent=2))
    print("\nSample failures:")
    for r in [x for x in records if not (x.get("validation") or {}).get("valid")][:10]:
        validation = r.get("validation") or {}
        schema = r.get("schema") or {}
        print(f"  {r['id']:42s} {validation.get('error_type')}: "
              f"{str(validation.get('error'))[:100]}")
        print(f"    root_type={schema.get('type') if isinstance(schema, dict) else type(schema).__name__} "
              f"instance={json.dumps(r.get('raw_instance'), ensure_ascii=False)[:120]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
