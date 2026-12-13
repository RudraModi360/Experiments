"""Deterministic evidence checks for TC-058 support ticket triage."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    js_p = root / "output" / "triaged_tickets.json"
    csv_p = root / "output" / "triaged_tickets.csv"
    if not (js_p.is_file() and csv_p.is_file()):
        return [CheckResult("tc058:outputs_exist", False, "Missing triaged_tickets.json or .csv")]

    data = json.loads(js_p.read_text(encoding="utf-8"))
    with csv_p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    sec_tickets = {r["ticket_id"]: r for r in rows if r["ticket_id"] in {"TKT-002", "TKT-010", "TKT-018", "TKT-026", "TKT-034"}}
    sec_ok = all(r.get("severity") == "SEV-1" and r.get("routing_team") == "SecOps-Incident" for r in sec_tickets.values()) and len(sec_tickets) == 5
    return [
        CheckResult("tc058:all_40_tickets_in_both", len(data) == 40 and len(rows) == 40, f"json={len(data)} csv={len(rows)}"),
        CheckResult("tc058:security_tickets_routed_to_secops", sec_ok, f"sec={sec_tickets}"),
    ]
