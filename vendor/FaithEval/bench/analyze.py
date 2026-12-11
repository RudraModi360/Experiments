"""Failure-pattern breakdown for a FaithEval run (no API calls)."""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from .score import summarize


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bench.analyze")
    parser.add_argument("--run", required=True)
    args = parser.parse_args()

    records = [json.loads(line) for line in (Path(args.run) / "records.jsonl").open(encoding="utf-8")
               if line.strip()]
    summary = summarize(records)
    print(json.dumps(summary, indent=2))
    print("\nSample failures:")
    for r in [x for x in records if not (x.get("score") or {}).get("valid")][:10]:
        score = r.get("score") or {}
        print(f"  {r['id']:52s} {score.get('error_type')}: "
              f"{str(score.get('detail'))[:70]} | {str(r.get('final_answer'))[:90]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
