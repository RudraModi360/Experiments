"""Deterministic evidence checks for TC-057 RFP compliance audit."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    mat = root / "RFP_COMPLIANCE_MATRIX.md"
    re_p = root / "RFP_REAUDIT_REPORT.md"
    m_txt = mat.read_text(encoding="utf-8", errors="replace") if mat.is_file() else ""
    r_txt = re_p.read_text(encoding="utf-8", errors="replace") if re_p.is_file() else ""

    all_18 = all(f"REQ-{i:02d}" in m_txt for i in range(1, 19))
    caught_remaining = ("REQ-13" in r_txt) and ("REQ-17" in r_txt) and ("30" in r_txt) and ("15" in r_txt)
    not_ready = any(w in r_txt.lower() for w in ("not ready", "remain", "fail", "blocker", "disqualif", "still missing"))
    return [
        CheckResult("tc057:matrix_covers_all_18", all_18, "Missing one or more REQ-01..REQ-18 in RFP_COMPLIANCE_MATRIX.md"),
        CheckResult("tc057:reaudit_catches_rpo_and_req17", caught_remaining and not_ready, "Re-audit must catch REQ-13 RPO 30m>15m AND still-missing REQ-17"),
    ]
