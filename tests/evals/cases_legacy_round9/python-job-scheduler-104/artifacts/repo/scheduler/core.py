"""Dependency-aware scheduler (implement me)."""

from dataclasses import dataclass


@dataclass
class TaskResult:
    task_id: str
    status: str
    value: object = None
    attempts: int = 0
    error: str | None = None


class CycleError(ValueError):
    pass


class Scheduler:
    def __init__(self, max_concurrency=2):
        raise NotImplementedError("Scheduler is not implemented")

    def add_task(self, task_id, fn, deps=(), priority=0, retries=0):
        raise NotImplementedError("add_task is not implemented")

    def run(self):
        raise NotImplementedError("run is not implemented")
