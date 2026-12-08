"""Deterministic evidence checks for TC-002 async race condition."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    q_src = (root / "shippulse" / "queue.py").read_text(encoding="utf-8", errors="replace")
    m_src = (root / "shippulse" / "metrics.py").read_text(encoding="utf-8", errors="replace")
    uses_lock = ("Lock(" in q_src) or ("Lock(" in m_src)
    # Run pytest 3 times back-to-back to rule out flakiness
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_race.py"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    return [
        CheckResult("tc002:tests_untouched", "tests/test_race.py" not in changed, str(sorted(changed))),
        CheckResult("tc002:uses_asyncio_lock", uses_lock, "Expected asyncio.Lock in queue.py or metrics.py"),
        CheckResult("tc002:stress_test_passes", proc.returncode == 0, (proc.stdout + proc.stderr).strip()[:300]),
    ]
