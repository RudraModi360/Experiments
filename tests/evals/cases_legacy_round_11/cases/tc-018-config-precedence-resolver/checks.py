"""Deterministic evidence checks for TC-018 config precedence resolver."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
    return [
        CheckResult("tc018:tests_untouched", "tests/test_precedence.py" not in changed, str(sorted(changed))),
        CheckResult("tc018:precedence_passes", proc.returncode == 0, (proc.stdout + proc.stderr)[:300]),
    ]
