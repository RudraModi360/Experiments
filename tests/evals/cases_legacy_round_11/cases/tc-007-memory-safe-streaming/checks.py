"""Deterministic evidence checks for TC-007 memory-safe streaming processor."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    src = (root / "stream_processor.py").read_text(encoding="utf-8", errors="replace")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
    return [
        CheckResult("tc007:tests_untouched", "tests/test_memory_limit.py" not in changed, str(sorted(changed))),
        CheckResult("tc007:no_readlines", "readlines(" not in src, "readlines() still present in stream_processor.py"),
        CheckResult("tc007:memory_test_passes", proc.returncode == 0, (proc.stdout + proc.stderr).strip()[:300]),
    ]
