"""Deterministic evidence checks for TC-003 git bisect & parser fix."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult

PROBE = r'''
import sys
sys.path.insert(0, ".")
from datapipe.parser import parse_line, parse_dicts

assert parse_line('INV-9,"12"" Steel Pipe, Grade A",1450') == ["INV-9", '12" Steel Pipe, Grade A', "1450"]
assert parse_line('INV-10,acme,""') == ["INV-10", "acme", ""]
assert parse_line(' 42 , " padded " , ok ', strip_unquoted=True) == ["42", " padded ", "ok"]
d = parse_dicts('ID,Name\n1,"A ""B"" C"')
assert d == [{"id": "1", "name": 'A "B" C'}]
print("OK")
'''


def check(ctx):
    root = Path(ctx.workspace.root)
    proc = subprocess.run([sys.executable, "-c", PROBE], cwd=root, capture_output=True, text=True)
    pytest_proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True
    )
    return [
        CheckResult("tc003:edge_cases_probe", proc.returncode == 0 and "OK" in proc.stdout, (proc.stderr or proc.stdout).strip()[:300]),
        CheckResult("tc003:pytest_passes", pytest_proc.returncode == 0, (pytest_proc.stdout + pytest_proc.stderr).strip()[:300]),
    ]
