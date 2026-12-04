import threading
import time

import pytest

from scheduler.core import CycleError, Scheduler


def test_dependency_order():
    order = []

    def make(name, value):
        def task():
            order.append(name)
            return value
        return task

    scheduler = Scheduler(max_concurrency=1)
    scheduler.add_task("a", make("a", 1))
    scheduler.add_task("b", make("b", 2), deps=("a",))
    scheduler.add_task("c", make("c", 3), deps=("b",))
    results = scheduler.run()
    assert order == ["a", "b", "c"]
    assert results["a"].status == "ok"
    assert results["c"].value == 3
    assert list(results) == ["a", "b", "c"]


def test_concurrency_cap():
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    def task():
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.05)
        with lock:
            state["active"] -= 1
        return 1

    scheduler = Scheduler(max_concurrency=2)
    for index in range(6):
        scheduler.add_task(f"t{index}", task)
    scheduler.run()
    assert state["peak"] == 2
    assert scheduler.peak_concurrency == 2


def test_retry_until_success():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    scheduler = Scheduler(max_concurrency=1)
    scheduler.add_task("x", flaky, retries=2)
    result = scheduler.run()["x"]
    assert result.status == "ok"
    assert result.attempts == 3
    assert result.value == "ok"


def test_failure_skips_dependents():
    def bad():
        raise RuntimeError("no")

    scheduler = Scheduler(max_concurrency=1)
    scheduler.add_task("bad", bad)
    scheduler.add_task("child", lambda: 1, deps=("bad",))
    scheduler.add_task("independent", lambda: 2)
    results = scheduler.run()
    assert results["bad"].status == "failed"
    assert "no" in results["bad"].error
    assert results["child"].status == "skipped"
    assert results["child"].attempts == 0
    assert results["independent"].status == "ok"


def test_priority_order():
    order = []
    scheduler = Scheduler(max_concurrency=1)
    scheduler.add_task("low", lambda: order.append("low"), priority=0)
    scheduler.add_task("high", lambda: order.append("high"), priority=5)
    scheduler.add_task("mid", lambda: order.append("mid"), priority=3)
    scheduler.run()
    assert order == ["high", "mid", "low"]


def test_cycle_detection():
    scheduler = Scheduler(max_concurrency=1)
    scheduler.add_task("a", lambda: 1, deps=("b",))
    scheduler.add_task("b", lambda: 2, deps=("a",))
    with pytest.raises(CycleError):
        scheduler.run()


def test_unknown_dependency():
    scheduler = Scheduler(max_concurrency=1)
    scheduler.add_task("a", lambda: 1, deps=("missing",))
    with pytest.raises(ValueError):
        scheduler.run()
