"""Independent concurrency and retry probes for the scheduler."""

import subprocess
import sys
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=300,
    )
    results.append(
        CheckResult("sched:pytest", tests.returncode == 0, (tests.stdout + tests.stderr)[-800:])
    )

    probe = root / "checks_probe.py"
    probe.write_text(
        "import threading, time\n"
        "from scheduler.core import Scheduler\n"
        "state = {'active': 0, 'peak': 0}\n"
        "lock = threading.Lock()\n"
        "def work():\n"
        "    with lock:\n"
        "        state['active'] += 1\n"
        "        state['peak'] = max(state['peak'], state['active'])\n"
        "    time.sleep(0.04)\n"
        "    with lock:\n"
        "        state['active'] -= 1\n"
        "    return 1\n"
        "s = Scheduler(max_concurrency=3)\n"
        "for i in range(9): s.add_task(f't{i}', work)\n"
        "s.run()\n"
        "print(state['peak'], s.peak_concurrency)\n"
    )
    run = subprocess.run(
        [sys.executable, str(probe)], cwd=root, capture_output=True, text=True, timeout=180
    )
    results.append(
        CheckResult(
            "sched:peak",
            run.returncode == 0 and run.stdout.strip() == "3 3",
            (run.stdout + run.stderr)[-500:],
        )
    )
    return results
