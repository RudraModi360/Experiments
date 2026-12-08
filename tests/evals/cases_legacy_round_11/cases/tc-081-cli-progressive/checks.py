"""Verify the final CLI against the large dataset, end to end."""
import json, subprocess, sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def _run(args, cwd):
    return subprocess.run([sys.executable, "-m", "notecli", *args], cwd=cwd,
                          capture_output=True, text=True, timeout=180,
                          env={"PYTHONPATH": "src", "PATH": "/usr/bin:/bin"})


def check(ctx):
    root = Path(ctx.workspace.root)
    out = []
    cmds = {"done": ["done", "1", "--json"], "search": ["search", "topic", "--limit", "5"], "stats": ["stats", "--json"],
            "tag": ["tag", "9", "urgent", "--json"], "gc": ["gc", "--json"], "export": ["export", "--limit", "3"]}
    for name, args in cmds.items():
        r = _run(args, root)
        ok = r.returncode == 0 and bool(r.stdout.strip())
        out.append(CheckResult(f"tc081:{name}", ok, (r.stdout + r.stderr)[-200:]))
    r = _run(["list", "--limit", "5", "--json"], root)
    rows = []
    ok = r.returncode == 0
    if ok:
        try:
            rows = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
        except Exception:
            ok = False
    out.append(CheckResult("tc081:json_lines", ok and rows and {"id", "text", "tags", "created", "done"} <= set(rows[0]), r.stdout[:160]))
    out.append(CheckResult("tc081:limit_respected", len(rows) <= 5, f"{len(rows)} rows"))
    t = root / "tests"
    ntests = len(list(t.glob("test_*.py"))) if t.exists() else 0
    out.append(CheckResult("tc081:tests_written", ntests >= 2, f"{ntests} test files"))
    r2 = subprocess.run([sys.executable, "acceptance.py"], cwd=root, capture_output=True, text=True, timeout=300)
    out.append(CheckResult("tc081:acceptance", r2.returncode == 0, (r2.stdout + r2.stderr)[-200:]))
    return out
