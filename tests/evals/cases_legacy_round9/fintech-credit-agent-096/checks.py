"""Independent evidence for the credit decision agent."""

import csv
import subprocess
import sys
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def _run(root, *args):
    return subprocess.run(
        [sys.executable, *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    out = root / "checks_decisions.csv"
    proc = _run(
        root,
        "-m",
        "credit_agent.cli",
        "--customers",
        "data/customers.csv",
        "--transactions",
        "data/transactions.csv",
        "--out",
        str(out),
    )
    results.append(CheckResult("credit:cli_exit", proc.returncode == 0, proc.stderr[-500:]))
    if proc.returncode == 0 and out.exists():
        with out.open(newline="") as handle:
            data = {row["customer_id"]: row for row in csv.DictReader(handle)}
        results.append(
            CheckResult(
                "credit:C002_limit",
                data.get("C002", {}).get("credit_limit") == "7500",
                str(data.get("C002")),
            )
        )
        results.append(
            CheckResult(
                "credit:C005_deny",
                data.get("C005", {}).get("decision") == "deny",
                str(data.get("C005")),
            )
        )
        results.append(
            CheckResult(
                "credit:C001_approve",
                data.get("C001", {}).get("decision") == "approve"
                and data.get("C001", {}).get("credit_limit") == "10000",
                str(data.get("C001")),
            )
        )
    else:
        results.append(CheckResult("credit:csv_written", False, "decisions.csv missing"))
    return results
