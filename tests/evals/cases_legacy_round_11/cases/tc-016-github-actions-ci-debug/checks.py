"""Deterministic evidence checks for TC-016 GitHub Actions workflow debugging."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    proc = subprocess.run(
        [sys.executable, "scripts/validate_workflows.py"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    return [
        CheckResult("tc016:validator_untouched", "scripts/validate_workflows.py" not in changed, str(sorted(changed))),
        CheckResult("tc016:workflows_valid", proc.returncode == 0 and "OK" in proc.stdout, (proc.stdout + proc.stderr)[:300]),
    ]
