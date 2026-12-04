"""Run a few extra programs through the interpreter."""

import subprocess
import tempfile
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    tests = subprocess.run(
        ["node", "--test", "tests/*.test.mjs"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=180,
    )
    results.append(
        CheckResult("interp:node_tests", tests.returncode == 0, (tests.stdout + tests.stderr)[-800:])
    )

    work = Path(tempfile.mkdtemp(prefix="interp-"))
    probe = work / "probe.mjs"
    probe.write_text(
        "import { run } from " + repr(str(root / "src" / "interpreter.js")) + ";\n"
        "const a = run('let x = 2; let y = 3; print(x * y + 1);').output;\n"
        "const b = run('fn fib(n) { if (n < 2) { return n; } return fib(n-1) + fib(n-2); } print(fib(7));').output;\n"
        "console.log(JSON.stringify([a, b]));\n"
    )
    run = subprocess.run(
        ["node", str(probe)], cwd=root, capture_output=True, text=True, timeout=120
    )
    ok = run.returncode == 0 and run.stdout.strip() == '[["7"],["13"]]'
    results.append(CheckResult("interp:probe", ok, (run.stdout + run.stderr)[-500:]))
    return results
