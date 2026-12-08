"""Deterministic evidence checks for TC-013 Makefile build repair."""
from __future__ import annotations

import subprocess
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    mk = (root / "Makefile").read_text(encoding="utf-8", errors="replace")
    proc = subprocess.run(["bash", "tests/test_build.sh"], cwd=root, capture_output=True, text=True)
    return [
        CheckResult("tc013:phony_declared", ".PHONY" in mk, "Missing .PHONY in Makefile"),
        CheckResult("tc013:header_dep_present", "stats.h" in mk, "Missing src/stats.h dependency in Makefile"),
        CheckResult("tc013:test_file_kept", (root / "test").is_file(), "Do not delete ./test file; use .PHONY"),
        CheckResult("tc013:build_script_passes", proc.returncode == 0 and "ALL BUILD CHECKS PASSED" in proc.stdout, (proc.stdout + proc.stderr)[:300]),
    ]
