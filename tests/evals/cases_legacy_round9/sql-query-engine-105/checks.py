"""Run extra queries and compare against expected values."""

import json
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
        CheckResult("sql:pytest", tests.returncode == 0, (tests.stdout + tests.stderr)[-800:])
    )

    probe = root / "checks_probe.py"
    probe.write_text(
        "import json\n"
        "from miniql.engine import load_csv_dir, query\n"
        "tables = load_csv_dir('data')\n"
        "a = query(\"SELECT COUNT(*) AS n FROM employees WHERE city = 'London'\", tables)\n"
        "b = query(\"SELECT departments.name AS dept, SUM(employees.salary) AS total FROM employees JOIN departments ON employees.department_id = departments.id GROUP BY departments.name ORDER BY total DESC\", tables)\n"
        "print(json.dumps([a, b], sort_keys=True))\n"
    )
    run = subprocess.run(
        [sys.executable, str(probe)], cwd=root, capture_output=True, text=True, timeout=120
    )
    expected = json.dumps(
        [
            [{"n": 3}],
            [
                {"dept": "Engineering", "total": 290000.0},
                {"dept": "Sales", "total": 190000.0},
                {"dept": "Support", "total": 60000.0},
            ],
        ],
        sort_keys=True,
    )
    results.append(
        CheckResult(
            "sql:probe",
            run.returncode == 0 and run.stdout.strip() == expected,
            (run.stdout + run.stderr)[-600:],
        )
    )
    return results
