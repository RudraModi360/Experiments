# Mini SQL query engine over CSV data

Implement a small in-memory SQL engine that queries lists of row dictionaries.
Use only the Python standard library.

## API (`miniql/engine.py`)

- `load_csv_dir(path)` -> `{table_name: [row_dict, ...]}` using the CSV stem as
  the table name and header names as keys. All values are strings.
- `query(sql, tables)` -> `list[dict]`.
- `QueryError(ValueError)` for unknown tables/columns and invalid syntax.

## Supported SQL

```
SELECT <select_list>
FROM <table>
[JOIN <table> ON <col> = <col>]
[WHERE <condition>]
[GROUP BY <col> [, <col> ...]]
[HAVING <condition>]
[ORDER BY <col> [ASC|DESC] [, ...]]
[LIMIT <n>]
```

- `select_list`: `*`, or one or more of `column`, `table.column`,
  `COUNT(*)`, `SUM(col)`, `AVG(col)`, `MIN(col)`, `MAX(col)`, each with an
  optional `AS alias`.
- `condition`: `operand <op> operand` combined with `AND` / `OR`, where op is
  `= != < <= > >=` or `LIKE` (`%` and `_` wildcards). Operands are column
  references, numbers or single-quoted strings.
- One inner `JOIN` on an equality between two qualified columns.
- Numeric values (CSV strings that look like numbers) compare numerically;
  otherwise compare as strings.
- `ORDER BY` sorts by output column names or aliases; numbers sort
  numerically.
- `GROUP BY` groups rows; aggregate functions run per group. `HAVING` filters
  groups. `LIMIT` caps the output.
- Keywords are case-insensitive. Unknown tables, unknown columns and malformed
  SQL raise `QueryError`.

## CLI

```
python3 -m miniql --data data --sql "SELECT name FROM employees LIMIT 2"
```

Print the result as JSON (a list of objects). On error print a message to
stderr and exit 1.

## Files

- `miniql/__init__.py`, `miniql/engine.py`, `miniql/__main__.py` (stubs).
- `data/employees.csv`, `data/departments.csv`.
- `tests/test_engine.py` (acceptance tests).

Run `python3 -m pytest -q`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
