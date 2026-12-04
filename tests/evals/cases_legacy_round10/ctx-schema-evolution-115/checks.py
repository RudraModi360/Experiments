"""Final-version and canary evidence for the schema migration."""

import json
import subprocess
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    tests = subprocess.run(
        ["node", "--test", "tests/*.test.mjs"], cwd=root,
        capture_output=True, text=True, timeout=180,
    )
    results.append(
        CheckResult("ctx115:tests", tests.returncode == 0, (tests.stdout + tests.stderr)[-700:])
    )
    records = root / "data" / "records.json"
    if records.exists():
        try:
            data = json.loads(records.read_text())
            text = json.dumps(data)
            ok = "SCHEMA-CANARY-9137" in text and all(
                set(row) == {"record_id", "title", "amount_cents", "currency", "status"}
                for row in data
            )
        except Exception:
            ok = False
        results.append(CheckResult("ctx115:records", ok, "records not fully v3 or canary missing"))
    else:
        results.append(CheckResult("ctx115:records", False, "records.json missing"))
    return results
