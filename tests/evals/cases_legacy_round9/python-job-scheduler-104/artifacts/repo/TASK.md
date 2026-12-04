# Concurrent dependency-aware task scheduler

Implement a small job scheduler with a dependency graph, priorities, retries
and a concurrency limit. Use only the Python standard library
(`threading`, `concurrent.futures`).

## API (`scheduler/core.py`)

```python
@dataclass
class TaskResult:
    task_id: str
    status: str        # "ok" | "failed" | "skipped"
    value: object
    attempts: int
    error: str | None


class CycleError(ValueError):
    pass


class Scheduler:
    def __init__(self, max_concurrency: int = 2): ...
    def add_task(self, task_id, fn, deps=(), priority=0, retries=0): ...
    def run(self) -> dict[str, TaskResult]: ...
```

## Semantics

- `fn` takes no arguments and returns a value.
- Tasks run only after every dependency finished with status `ok`.
- If a dependency ends `failed` or `skipped`, the task is `skipped` and its
  `fn` is never called.
- Ready tasks are chosen by higher `priority` first, then by insertion order.
- At most `max_concurrency` tasks run at the same time.
- A task that raises is retried up to `retries` extra times
  (`attempts = retries + 1` maximum). The last exception message is stored in
  `error`.
- Unknown dependency ids raise `ValueError` from `run`.
- A dependency cycle raises `CycleError` from `run`.
- `scheduler.peak_concurrency` records the maximum number of tasks that were
  active at once.
- `run` returns a dict of every task id in insertion order.

## Files

- `scheduler/__init__.py`, `scheduler/core.py` (stub).
- `tests/test_scheduler.py` (acceptance tests).

Run `python3 -m pytest -q`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
