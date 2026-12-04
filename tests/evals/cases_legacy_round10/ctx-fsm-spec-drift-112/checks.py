"""Run a cross-spec transition chain independently."""

import subprocess
import sys
import tempfile
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    # Write the probe OUTSIDE the workspace: generating a file inside it used to
    # leave an artifact the agent never produced, which polluted the post-run
    # workspace diff and manifest comparison.
    probe = Path(tempfile.mkdtemp(prefix="ctx112-probe-")) / "probe.py"
    # Python puts the SCRIPT's directory (the temp dir) on sys.path, not cwd.
    # The workspace must be added explicitly or `import fsm` fails even when
    # the agent's own pytest run passes - which is what made the judge score
    # CrossFileConsistency 0.0 for a correct deliverable.
    probe.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        "from fsm import run_chain, transition\n"
        "print(transition('S3','START'), transition('S37','RESET'), run_chain(['NEXT','NEXT','START','ABORT']))\n"
    )
    run = subprocess.run([sys.executable, str(probe)], cwd=root, capture_output=True, text=True, timeout=120)
    results.append(
        CheckResult("ctx112:chain", run.returncode == 0 and run.stdout.strip() == "S4 S3 ['S1', 'S2', 'S3', 'S4', 'S0']", (run.stdout + run.stderr)[-400:])
    )
    notes = root / "STATE_NOTES.md"
    text = notes.read_text() if notes.exists() else ""
    results.append(
        CheckResult("ctx112:notes", "FSM-CANARY-3102" in text and all(f"S{i}" in text for i in range(40)), "notes incomplete")
    )
    return results
