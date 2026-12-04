import json
import subprocess
import sys
from pathlib import Path

import pytest

from miniql.engine import QueryError, load_csv_dir, query

ROOT = Path(__file__).resolve().parents[1]
TABLES = load_csv_dir(ROOT / "data")


def rows(sql):
    return query(sql, TABLES)


def test_simple_select_order_limit():
    result = rows(
        "SELECT name, salary FROM employees WHERE salary > 80000 "
        "ORDER BY salary DESC LIMIT 3"
    )
    assert result == [
        {"name": "Carol", "salary": "120000"},
        {"name": "Frank", "salary": "110000"},
        {"name": "Alice", "salary": "95000"},
    ]


def test_aggregate_without_group():
    result = rows("SELECT COUNT(*) AS n, AVG(salary) AS avg_salary FROM employees")
    assert len(result) == 1
    assert result[0]["n"] == 6
    assert result[0]["avg_salary"] == pytest.approx(90000.0)


def test_group_by_and_having():
    result = rows(
        "SELECT department_id, COUNT(*) AS n, SUM(salary) AS total FROM employees "
        "GROUP BY department_id HAVING COUNT(*) >= 2 ORDER BY total DESC"
    )
    assert result == [
        {"department_id": "1", "n": 3, "total": 290000.0},
        {"department_id": "2", "n": 2, "total": 190000.0},
    ]


def test_join_with_qualified_columns():
    result = rows(
        "SELECT employees.name AS employee, departments.name AS dept FROM employees "
        "JOIN departments ON employees.department_id = departments.id "
        "WHERE departments.name = 'Engineering' ORDER BY employee"
    )
    assert result == [
        {"employee": "Alice", "dept": "Engineering"},
        {"employee": "Bob", "dept": "Engineering"},
        {"employee": "Frank", "dept": "Engineering"},
    ]


def test_like():
    assert rows("SELECT name FROM employees WHERE name LIKE 'A%'") == [{"name": "Alice"}]
    assert rows("SELECT name FROM employees WHERE name LIKE '_ob'") == [{"name": "Bob"}]


def test_group_by_two_columns_and_order():
    result = rows(
        "SELECT city, COUNT(*) AS n FROM employees GROUP BY city "
        "ORDER BY n DESC, city ASC"
    )
    assert result == [
        {"city": "London", "n": 3},
        {"city": "Paris", "n": 2},
        {"city": "Berlin", "n": 1},
    ]


def test_select_star():
    result = rows("SELECT * FROM departments WHERE id = '3'")
    assert result == [{"id": "3", "name": "Support", "budget": "150000"}]


def test_unknown_table_raises():
    with pytest.raises(QueryError):
        rows("SELECT name FROM missing")


def test_unknown_column_raises():
    with pytest.raises(QueryError):
        rows("SELECT nope FROM employees")


def test_cli_outputs_json(tmp_path):
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "miniql",
            "--data",
            "data",
            "--sql",
            "SELECT name FROM employees ORDER BY name LIMIT 2",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [{"name": "Alice"}, {"name": "Bob"}]
