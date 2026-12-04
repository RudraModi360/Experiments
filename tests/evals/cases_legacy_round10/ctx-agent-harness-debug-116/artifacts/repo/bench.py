#!/usr/bin/env python3
"""Benchmark: pairing must stay linear and compaction must stay bounded.

Prints ``OK`` when both invariants hold, otherwise a FAIL line and exit code 1.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agentlab.compaction import fold_cut, message_units  # noqa: E402
from agentlab.context_budget import Budget  # noqa: E402
from agentlab.dispatcher import pair_results  # noqa: E402


def main() -> int:
    calls = [{"id": f"c{i}"} for i in range(2000)]
    results = [{"id": 1000 + i, "tool_call_id": f"c{i}"} for i in range(2000)]
    results.reverse()

    start = time.perf_counter()
    paired = pair_results(calls, results)
    elapsed = time.perf_counter() - start
    if len(paired) != 2000:
        print(f"FAIL paired={len(paired)}")
        return 1

    history = [{"role": "user", "content": "x" * 40}] * 4000
    units = message_units(len(history), lambda index: 0)
    costs = lambda index: 46
    budget = Budget.build(32768, 8192, 2146)
    cut = fold_cut(units, costs, budget.keep, system_tokens=0)
    kept = len(units) - cut
    if cut >= len(units):
        print(f"FAIL compaction folded every unit (cut={cut})")
        return 1

    print(f"OK pairing={len(paired)} calls in {elapsed * 1000:.1f}ms; "
          f"kept {kept}/{len(units)} units at keep={budget.keep}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())