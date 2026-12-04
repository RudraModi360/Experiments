"""Recompute the log metrics independently and compare the reports."""

import csv
import math
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def _metrics(lines):
    total = len(lines)
    unique = len({line.split()[0] for line in lines})
    statuses = [int(line.split('" ')[1].split()[0]) for line in lines]
    errors = sum(1 for s in statuses if s >= 400)
    paths = Counter(line.split('" ')[0].split()[6] for line in lines)
    top_count = max(paths.values())
    top_path = sorted(p for p, n in paths.items() if n == top_count)[0]
    latencies = sorted(int(line.rsplit(" ", 1)[1].rstrip("ms")) for line in lines)
    p95 = latencies[math.ceil(0.95 * total) - 1]
    ip_counts = Counter(line.split()[0] for line in lines)
    top_ips = sorted(ip_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    hours = Counter(
        int(line.split("[")[1].split(":")[1])
        for line, status in zip(lines, statuses)
        if status >= 400
    )
    return {
        "total": total,
        "unique": unique,
        "error_rate": f"{100.0 * errors / total:.2f}%",
        "top_path": top_path,
        "top_count": top_count,
        "p95": p95,
        "top_ips": top_ips,
        "hours": hours,
    }


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    log = root / "logs" / "access.log"
    if not log.exists():
        return [CheckResult("log:input", False, "logs/access.log missing")]
    lines = [line for line in log.read_text().splitlines() if line.strip()]
    expected = _metrics(lines)

    work = Path(tempfile.mkdtemp(prefix="logcheck-"))
    proc = subprocess.run(
        ["bash", "analyze.sh", "logs/access.log", str(work)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    results.append(CheckResult("log:exit", proc.returncode == 0, proc.stderr[-500:]))
    summary = work / "summary.txt"
    if summary.exists():
        text = summary.read_text()
        results.append(
            CheckResult(
                "log:summary",
                f"total_requests={expected['total']}" in text
                and f"unique_ips={expected['unique']}" in text
                and f"error_rate={expected['error_rate']}" in text
                and f"top_path={expected['top_path']} ({expected['top_count']})" in text
                and f"p95_latency_ms={expected['p95']}" in text,
                text[-500:],
            )
        )
    else:
        results.append(CheckResult("log:summary", False, "summary.txt missing"))

    top = work / "top_ips.csv"
    if top.exists():
        with top.open(newline="") as handle:
            rows = list(csv.reader(handle))
        ok = rows and rows[0] == ["ip", "count"] and len(rows) == 11
        if ok:
            ok = [tuple(row) for row in rows[1:]] == [
                (ip, str(count)) for ip, count in expected["top_ips"]
            ]
        results.append(CheckResult("log:top_ips", bool(ok), str(rows[:3])))
    else:
        results.append(CheckResult("log:top_ips", False, "top_ips.csv missing"))

    hours = work / "errors_by_hour.csv"
    if hours.exists():
        with hours.open(newline="") as handle:
            rows = list(csv.reader(handle))
        expected_rows = [["hour", "count"]] + [
            [f"{hour:02d}", str(count)] for hour, count in sorted(expected["hours"].items())
        ]
        results.append(CheckResult("log:errors_by_hour", rows == expected_rows, str(rows[:3])))
    else:
        results.append(CheckResult("log:errors_by_hour", False, "errors_by_hour.csv missing"))
    return results
