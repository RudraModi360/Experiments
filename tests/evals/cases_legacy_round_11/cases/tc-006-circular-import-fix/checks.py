"""Deterministic evidence checks for TC-006 circular import resolution."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    p_main = subprocess.run([sys.executable, "-m", "shopcore.main"], cwd=root, capture_output=True, text=True)
    p_test = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
    return [
        CheckResult("tc006:tests_untouched", "tests/test_imports.py" not in changed, str(sorted(changed))),
        CheckResult("tc006:main_runs", p_main.returncode == 0 and "ORD-5001" in p_main.stdout, p_main.stderr[:200]),
        CheckResult("tc006:pytest_passes", p_test.returncode == 0, (p_test.stdout + p_test.stderr)[:200]),
    ]
