"""Regression tests for the evaluation view adapter (no model calls)."""

from __future__ import annotations

from types import SimpleNamespace

from tests.evals.harness.views import build_views


def _record(name, args, output="ok", ok=True):
    return SimpleNamespace(name=name, args=args, output=output, ok=ok, duration=0.1)


def _result(tool_calls, history=None, **overrides):
    base = dict(
        final_output="done",
        tool_calls=tool_calls,
        history=history or [],
        steps=len(tool_calls),
        truncated=False,
        timed_out=False,
        diff={},
        deliverable_snapshots=[],
        task_details={},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _case(**overrides):
    base = dict(id="c1", input="do the task", expected_output="SECRET-ANSWER")
    base.update(overrides)
    return SimpleNamespace(**base)


def test_trajectory_follows_recorded_action_order_not_compacted_history():
    # True execution order.
    calls = [
        _record("read_file", {"path": "a.txt"}),
        _record("read_file", {"path": "b.txt"}),
        _record("write_file", {"path": "out.txt"}),
        _record("bash", {"command": "test -f out.txt"}, "fail", ok=False),
        _record("bash", {"command": "test -f out.txt"}, "ok"),
    ]
    # The SUT compresses/stubs history, so it no longer mirrors the log.
    history = [
        {"role": "user", "content": "do the task"},
        {"role": "assistant", "content": "late note", "tool_calls": [{"function": {"name": "bash", "arguments": {}}}]},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.txt"}}}]},
    ]

    views = build_views(_case(), _result(calls, history))

    assert [step.tool for step in views.trajectory] == [
        "read_file", "read_file", "write_file", "bash", "bash",
    ]
    assert [step.status for step in views.trajectory] == [
        "ok", "ok", "ok", "failed", "ok",
    ]
    assert [step.index for step in views.trajectory] == [1, 2, 3, 4, 5]
    # Notes stay human-facing and never reorder the action log.
    assert views.assistant_notes == ("late note",)


def test_judge_trace_is_allowlisted_and_keeps_every_action():
    calls = [
        _record("read_file", {"path": "a.txt"}, "x" * 5000),
        _record("search_text", {"pattern": "t"}, "no matches", ok=False),
        _record("read_file", {"path": "a.txt"}, "x" * 5000),
    ]
    views = build_views(_case(), _result(calls))
    trace = views.judge_trace

    assert "SECRET-ANSWER" not in str(trace)
    assert len(trace["children"]) == 3  # repeats and failures preserved
    assert trace["children"][1]["error"]
    # Payloads are bounded, not dropped.
    assert len(trace["children"][0]["output"]) <= 300
    assert trace["input"] == "do the task"
    assert trace["output"] == "done"
