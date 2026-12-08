"""Deterministic evidence checks for TC-004 monolith refactor + --verbose."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    pkg_files = sorted(p.name for p in (root / "invctl").glob("*.py")) if (root / "invctl").is_dir() else []
    invctl_lines = len((root / "invctl.py").read_text(encoding="utf-8", errors="replace").splitlines())

    proc = subprocess.run(
        [sys.executable, "invctl.py", "--verbose", "--format", "json", "list", "--limit", "3"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    json_ok = False
    try:
        parsed = json.loads(proc.stdout)
        json_ok = parsed.get("count") == 3
    except Exception:
        json_ok = False

    return [
        CheckResult("tc004:contract_tests_untouched", "tests/test_cli_contract.py" not in changed, str(sorted(changed))),
        CheckResult("tc004:submodules_created", len(pkg_files) >= 3, f"invctl/*.py={pkg_files}"),
        CheckResult("tc004:entrypoint_slimmed", invctl_lines <= 60, f"invctl.py still has {invctl_lines} lines"),
        CheckResult("tc004:verbose_stderr_clean_stdout", proc.returncode == 0 and json_ok and len(proc.stderr.strip()) > 0, f"rc={proc.returncode} stderr_len={len(proc.stderr)}"),
    ]
