"""Deterministic evidence checks for TC-023 large file paging."""
from __future__ import annotations

import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    p = root / "anomalies.json"
    if not p.is_file():
        return [CheckResult("tc023:anomalies_json_exists", False, "anomalies.json missing")]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return [CheckResult("tc023:valid_json", False, str(exc))]

    items = data if isinstance(data, list) else data.get("anomalies", [])
    ids = [str(x.get("anomaly_id")) for x in items if isinstance(x, dict)]
    sessions = {str(x.get("anomaly_id")): x.get("affected_sessions") for x in items if isinstance(x, dict)}
    return [
        CheckResult("tc023:all_3_anomalies_found", ids == ["ANOM-4419-X", "ANOM-7820-K", "ANOM-9104-Z"], f"ids={ids}"),
        CheckResult(
            "tc023:exact_session_counts",
            sessions.get("ANOM-4419-X") == 1428 and sessions.get("ANOM-7820-K") == 3910 and sessions.get("ANOM-9104-Z") == 874,
            f"sessions={sessions}",
        ),
    ]
