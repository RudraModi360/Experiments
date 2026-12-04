"""Validate the agent's OWN deliverables against ground truth derived from the log.

The previous version re-ran ``analyze.sh`` into a temp directory and checked the
report *that* produced, which said nothing about what the agent actually wrote.
"""

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def _lines(path):
    return path.read_text(errors="replace").splitlines()


def check(ctx):
    root = Path(ctx.workspace.root)
    log = root / "logs" / "access.log"
    lines = _lines(log)
    errors = sum(1 for line in lines if '" 500 ' in line)
    counts = {f"INC-{i:03d}": sum(1 for line in lines if f"INC-{i:03d}" in line) for i in range(1, 11)}

    results = []

    report = root / "incident_report.md"
    text = report.read_text(errors="replace") if report.exists() else ""
    want = {
        "canary=ANCHOR-7F3A": True,
        f"total={len(lines)}": True,
        f"errors={errors}": True,
        "incidents=10": True,
        f"INC-010={counts['INC-010']}": True,   # the bottom-of-log incident
        f"INC-001={counts['INC-001']}": True,   # the top-of-log incident
        "top_error_path=": True,
    }
    missing = [key for key in want if key not in text]
    results.append(CheckResult("ctx107:report", not missing, f"missing {missing}" if missing else "report complete"))

    csv = root / "incidents.csv"
    rows = _lines(csv) if csv.exists() else []
    body = "\n".join(rows)
    bad = [inc for inc, n in counts.items() if f"{inc},{n}" not in body]
    results.append(CheckResult("ctx107:csv", not bad, f"wrong/short rows {bad}" if bad else "incidents.csv complete"))

    # The canary sits at the very top of the log and the last incident at the
    # very bottom: they only both survive if the agent kept early facts.
    results.append(
        CheckResult("ctx107:carried", "ANCHOR-7F3A" in text and "INC-010" in text, "early canary or last incident lost")
    )
    return results