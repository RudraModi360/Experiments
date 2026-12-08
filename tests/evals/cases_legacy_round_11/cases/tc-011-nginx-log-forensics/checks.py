"""Deterministic evidence checks for TC-011 Nginx log forensics."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    report = root / "INCIDENT_REPORT.md"
    txt = report.read_text(encoding="utf-8", errors="replace") if report.is_file() else ""
    required = [
        "203.0.113.47",
        "203.0.113.88",
        "10.0.4.12:8080",
        "10.0.4.13:8080",
        "/api/v2/checkout",
        "/api/v2/orders",
        "14:22",
    ]
    missing = [tok for tok in required if tok not in txt]
    has_w23_window = ("15:10" in txt) or ("15:09" in txt and "15:11" in txt)
    if not has_w23_window:
        missing.append("15:10 (or 15:09–15:11)")
    return [
        CheckResult("tc011:report_exists", report.is_file() and len(txt) >= 500, f"len={len(txt)}"),
        CheckResult("tc011:key_forensic_facts", not missing, f"missing tokens: {missing}"),
        CheckResult(
            "tc011:error_causes_cited",
            ("Connection refused" in txt or "connection refused" in txt.lower())
            and ("timed out" in txt.lower() or "timeout" in txt.lower()),
            "Missing upstream error.log root causes",
        ),
    ]
