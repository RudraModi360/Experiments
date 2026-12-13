"""Failure-pattern breakdown for an AppWorld run (no API calls)."""
from __future__ import annotations

import argparse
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
    print("\nFailures:")
    for r in [x for x in records if not x.get("success")][:12]:
        errors = [t for t in (r.get("trace") or []) if t.get("error")]
        print(f"  {r.get('task_id')}: steps={r.get('steps')} errors={len(errors)} "
              f"completed={r.get('completed')} limit={r.get('step_limited')}")
        if errors:
            print(f"    first error: {errors[0]['output'][:220]!r}")
        elif r.get("error"):
            print(f"    infra: {r['error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
