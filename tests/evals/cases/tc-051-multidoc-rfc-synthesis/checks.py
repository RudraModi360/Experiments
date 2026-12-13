"""Deterministic evidence checks for TC-051 multi-doc RFC synthesis."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    memo = root / "ARCHITECTURE_DECISION_MEMO.md"
    txt = memo.read_text(encoding="utf-8", errors="replace") if memo.is_file() else ""
    tokens = [
        "RFC-001", "RFC-007", "NATS JetStream", "billing-ledger-audit",
        "RFC-004", "RFC-009", "PASETO", "15m", "14d",
        "gql-edge-v1", "2027-03-31", "SEC-EXC-012", "2027-01-31",
    ]
    missing = [t for t in tokens if t not in txt]
    return [
        CheckResult("tc051:memo_exists", memo.is_file() and len(txt) >= 600, f"len={len(txt)}"),
        CheckResult("tc051:all_supersessions_and_exceptions", not missing, f"missing={missing}"),
    ]
