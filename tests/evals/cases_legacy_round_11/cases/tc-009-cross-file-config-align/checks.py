"""Deterministic evidence checks for TC-009 cross-file config alignment."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
    doc = root / "CONFIG_CONTRACT.md"
    doc_txt = doc.read_text(encoding="utf-8", errors="replace") if doc.is_file() else ""
    return [
        CheckResult("tc009:smoke_test_untouched", "tests/test_smoke.py" not in changed, str(sorted(changed))),
        CheckResult("tc009:smoke_test_passes", proc.returncode == 0, (proc.stdout + proc.stderr)[:300]),
        CheckResult(
            "tc009:contract_doc_complete",
            all(tok in doc_txt for tok in ("8080", "8443", "/healthz", "redis://redis:6379/2", "jobs.default")),
            "Missing required fields in CONFIG_CONTRACT.md",
        ),
    ]
