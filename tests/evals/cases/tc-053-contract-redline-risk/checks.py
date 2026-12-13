"""Deterministic evidence checks for TC-053 contract redline & risk summary."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    fb = root / "FALLBACK_CLAUSES.md"
    txt = fb.read_text(encoding="utf-8", errors="replace") if fb.is_file() else ""
    clauses_ok = all(f"Clause {i}" in txt for i in range(1, 9))
    risks_ok = all(k.lower() in txt.lower() for k in ("indemn", "liability", "auto-renew", "subprocessor", "delaware"))
    return [
        CheckResult("tc053:fallback_doc_exists", fb.is_file() and len(txt) >= 800, f"len={len(txt)}"),
        CheckResult("tc053:all_8_clauses_and_core_risks", clauses_ok and risks_ok, f"clauses={clauses_ok} risks={risks_ok}"),
    ]
