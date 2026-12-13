"""Regression tests pinning the judge, agent loop, freshness, and sandbox isolation fixes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from context_agent.agent import IntelligentAgent, _announces_next_step  # noqa: E402
from context_agent.config import Config                               # noqa: E402
from context_agent.llm.errors import LLMError                         # noqa: E402
from context_agent.llm.reply import LLMReply                          # noqa: E402
from context_agent.utilities.text import strip_think                  # noqa: E402
from deepeval.test_case import MultiTurnParams                        # noqa: E402
from tests.evals.harness import judge as judge_mod                    # noqa: E402
from tests.evals.harness import report as report_mod                  # noqa: E402
from tests.evals.harness import runner as runner_mod                  # noqa: E402
from tests.evals.harness import serving as serving_mod                # noqa: E402
from tests.evals.harness import workspace as workspace_mod            # noqa: E402
from tests.evals.harness.case import discover_cases                   # noqa: E402
from tests.evals.harness.checks import CheckReport, CheckResult       # noqa: E402
from tests.evals.metrics import (                                     # noqa: E402
    TurnScopedCompletenessTemplate,
    build_conversational_metric,
)


class _ScriptedLLM:
    supports_streaming = False

    def __init__(self, *replies: LLMReply | Exception):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append({"messages": messages, "tools": tools, "kwargs": dict(kwargs)})
        nxt = self.replies.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _tool_call(name: str, **args) -> dict:
    return {"function": {"name": name, "arguments": args}}


# ------------------------------------------------------------------ judge & report


def test_nvidia_and_target_base_url_strip_chat_completions(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    monkeypatch.setenv("EVAL_NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1/chat/completions")
    judge_mod._MODEL_CACHE.clear()

    assert judge_mod.nvidia_base_url() == "https://integrate.api.nvidia.com/v1"
    target = judge_mod.JudgeTarget(
        "nvidia",
        "thinkingmachines/inkling-2-small",
        base_url="https://integrate.api.nvidia.com/v1/chat/completions/",
    )
    assert judge_mod.target_base_url(target) == "https://integrate.api.nvidia.com/v1"
    model = judge_mod._build_model(target)
    assert model.base_url == "https://integrate.api.nvidia.com/v1"
    judge_mod._MODEL_CACHE.clear()


def test_turn_scoped_completeness_template_renders_staticmethod():
    assert TurnScopedCompletenessTemplate is not None
    prompt = TurnScopedCompletenessTemplate.generate_verdicts(
        turns=[],
        intention="Turn 2: convert USD to INR",
    )
    assert "SCOPING RULE" in prompt
    assert prompt.rstrip().endswith("JSON:")
    assert prompt.index("SCOPING RULE") < prompt.rindex("JSON:")


def test_conversational_correctness_includes_context_param(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    conv_cases = [c for c in discover_cases(strict=False) if c.turns]
    assert conv_cases
    metric = build_conversational_metric("conversational_correctness", conv_cases[0])
    assert MultiTurnParams.CONTEXT in metric.evaluation_params


def test_report_status_classifies_judge_infra_as_infra():
    checks = CheckReport([CheckResult("ok", True)])
    rows = [
        {"name": "ConversationCompletenessMetric", "score": None, "success": False, "error": "Error code: 404"}
    ]
    assert report_mod._status(checks, rows, "Error code: 404", is_infra=True) == "infra"
    assert report_mod._status(checks, rows, None) == "infra"

    scored_fail = [{"name": "ConversationalCorrectness", "score": 0.4, "success": False, "error": None}]
    assert report_mod._status(checks, scored_fail, "below threshold") == "fail"

    det_fail_checks = CheckReport([CheckResult("tc082:total", False, "mismatch")])
    scored_pass = [{"name": "ConversationalCorrectness", "score": 1.0, "success": True, "error": None}]
    assert report_mod._status(det_fail_checks, scored_pass, None) == "pass"


# ------------------------------------------------------------------ early stopping & error propagation


def test_announces_next_step_catches_tc003_trailing_clause_without_breaking_long_single_block():
    tc003_reply = (
        'I see — the `strip_unquoted` feature has two bugs: (1) quoted fields keep their surrounding quotes, '
        'and (2) leading whitespace before a `"` prevents quote recognition. Let me trace through the issues and fix them.\n\n'
        'The root cause for `test_strip_unquoted_preserves_quoted_spaces`: the condition `ch == \'"\' and not buf` '
        'means any whitespace in `buf` (like the space before `" padded "`) prevents the `"` from being recognized as a quote opener. '
        'And even when quotes are recognized, the surrounding `"` chars are delimiters (not appended to buf), '
        'but `was_quoted` needs to be set correctly.\n\n'
        'Let me also verify the empty quoted field case works with the current code:'
    )
    assert len(tc003_reply) > 400
    assert _announces_next_step(tc003_reply) is True
    assert _announces_next_step("Let me " + "x" * 500) is False
    assert _announces_next_step("All done.\n\nLet me know if you need anything else.") is False


def test_consecutive_narration_resets_after_tool_progress(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    llm = _ScriptedLLM(
        LLMReply({"role": "assistant", "content": "Let me inspect a.txt.", "tool_calls": []}, 10, 5),
        LLMReply({"role": "assistant", "content": "Writing.", "tool_calls": [_tool_call("write_file", path="a.txt", content="v1\n")]}, 10, 5),
        LLMReply({"role": "assistant", "content": "Let me also check a.txt.", "tool_calls": []}, 10, 5),
        LLMReply({"role": "assistant", "content": "Updating.", "tool_calls": [_tool_call("write_file", path="b.txt", content="v2\n")]}, 10, 5),
        LLMReply({"role": "assistant", "content": "Let me verify the result.", "tool_calls": []}, 10, 5),
        LLMReply({"role": "assistant", "content": "Both files are written and verified.", "tool_calls": []}, 10, 5),
    )
    agent = IntelligentAgent(Config(home=str(tmp_path / "home"), verbose=False, show_tools=False), llm=llm)
    out = agent.process_query("write files")
    assert out == "Both files are written and verified."
    assert (tmp_path / "a.txt").exists() and (tmp_path / "b.txt").exists()


def test_raise_on_llm_error_propagates_and_records_last_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    llm = _ScriptedLLM(LLMError("upstream 503"))
    agent = IntelligentAgent(
        Config(home=str(tmp_path / "home"), verbose=False, show_tools=False, raise_on_llm_error=True),
        llm=llm,
    )
    with pytest.raises(LLMError, match="upstream 503"):
        agent.process_query("run task")
    assert agent.last_error == "upstream 503"


def test_strip_think_and_serving_clean_unclosed_blocks():
    assert strip_think("<think>half thought without closing tag") == ""
    assert strip_think("answer prefix <think>cut off") == "answer prefix"
    assert serving_mod._clean_content("<thought>cut off") == ""


def test_truncated_non_empty_reply_with_partial_tool_call_retries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    llm = _ScriptedLLM(
        LLMReply({"role": "assistant", "content": "Doing write:\n<tool_call>{\"name\":\"write_file\"", "tool_calls": []}, 100, 50, finish_reason="length"),
        LLMReply({"role": "assistant", "content": "Writing.", "tool_calls": [_tool_call("write_file", path="x.txt", content="ok\n")]}, 100, 10),
        LLMReply({"role": "assistant", "content": "Done.", "tool_calls": []}, 100, 10),
    )
    agent = IntelligentAgent(Config(home=str(tmp_path / "home"), verbose=False, show_tools=False, num_ctx=16384), llm=llm)
    out = agent.process_query("write x.txt")
    assert out == "Done."
    assert (tmp_path / "x.txt").read_text() == "ok\n"


# ------------------------------------------------------------------ freshness & loop-guard


def test_localized_edit_keeps_untouched_earlier_read_slice_fresh(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "big.py"
    lines = [f"def f{i}(): return {i}\n" for i in range(1, 301)]
    target.write_text("".join(lines))

    llm = _ScriptedLLM(
        LLMReply({"role": "assistant", "content": "", "tool_calls": [_tool_call("read_file", path="big.py", offset=1, limit=50)]}, 10, 5),
        LLMReply({"role": "assistant", "content": "", "tool_calls": [_tool_call("edit_file", path="big.py", old_content="def f250(): return 250", new_content="def f250():\n    return 999")]}, 10, 5),
        LLMReply({"role": "assistant", "content": "Updated f250.", "tool_calls": []}, 10, 5),
    )
    agent = IntelligentAgent(Config(home=str(tmp_path / "home"), verbose=False, show_tools=False, num_ctx=32768), llm=llm)
    out = agent.process_query("edit f250")
    assert out == "Updated f250."
    read_msgs = [m for m in agent.ctx.history if m.get("role") == "tool" and (m.get("_meta") or {}).get("tool") == "read_file"]
    assert read_msgs and not (read_msgs[0].get("_meta") or {}).get("stubbed")


def test_evicted_read_resets_loop_guard_epoch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("line1\nline2\n")
    llm = _ScriptedLLM(
        LLMReply({"role": "assistant", "content": "", "tool_calls": [_tool_call("read_file", path="notes.txt")]}, 10, 5),
        LLMReply({"role": "assistant", "content": "", "tool_calls": [_tool_call("read_file", path="notes.txt")]}, 10, 5),
        LLMReply({"role": "assistant", "content": "", "tool_calls": [_tool_call("read_file", path="notes.txt")]}, 10, 5),
        LLMReply({"role": "assistant", "content": "Read succeeded.", "tool_calls": []}, 10, 5),
    )
    agent = IntelligentAgent(Config(home=str(tmp_path / "home"), verbose=False, show_tools=False, loop_warn=3, loop_stop=5), llm=llm)

    # Simulate OutputClear / Compaction clearing prior read before the 3rd read_file call
    orig_exec = agent._execute_calls

    def _exec_and_clear(calls, loop):
        orig_exec(calls, loop)
        if len(llm.calls) == 2:
            agent.files.note_cleared("notes.txt")

    agent._execute_calls = _exec_and_clear  # type: ignore[method-assign]
    out = agent.process_query("read notes")
    assert out == "Read succeeded."
    assert agent.tool_stats["blocked"] == 0


# ------------------------------------------------------------------ sandbox PYTHONPATH & case checks


def test_sanitized_pythonpath_prevents_host_tests_shadowing(tmp_path, monkeypatch):
    sandbox = tmp_path / "sb"
    (sandbox / "tests").mkdir(parents=True)
    (sandbox / "tests" / "test_sample.py").write_text("HELPER = 42\n")
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}/tmp/other")

    env = workspace_mod._subprocess_env()
    assert str(REPO_ROOT) not in env.get("PYTHONPATH", "").split(os.pathsep)
    proc = subprocess.run(
        [sys.executable, "-c", "from tests.test_sample import HELPER; assert HELPER == 42"],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_tc083_and_tc011_checks_accept_comma_and_window_formats(tmp_path):
    import importlib.util

    # tc-083 comma formatting
    (tmp_path / "facts").mkdir()
    (tmp_path / "facts" / "f01.md").write_text("FACT f01 = 8000\n")
    (tmp_path / "facts" / "f02.md").write_text("FACT f02 = 633\n")
    spec83 = importlib.util.spec_from_file_location(
        "chk83", REPO_ROOT / "tests/evals/cases/tc-083-long-context-recall/checks.py"
    )
    mod83 = importlib.util.module_from_spec(spec83)
    spec83.loader.exec_module(mod83)
    ctx83 = type("C", (), {"workspace": type("W", (), {"root": tmp_path}), "final_output": "Sum is 8,633; range 7,367; f07 in fileA; upper-case-max"})()
    res83 = {r.name: r.passed for r in mod83.check(ctx83)}
    assert res83["tc083:sum"] and res83["tc083:range"]

    # tc-011 enclosing window 15:09-15:11
    (tmp_path / "INCIDENT_REPORT.md").write_text(
        "203.0.113.47 203.0.113.88 10.0.4.12:8080 10.0.4.13:8080 "
        "/api/v2/checkout /api/v2/orders 14:22 15:09:33-15:11:57 Connection refused timeout " * 10
    )
    spec11 = importlib.util.spec_from_file_location(
        "chk11", REPO_ROOT / "tests/evals/cases/tc-011-nginx-log-forensics/checks.py"
    )
    mod11 = importlib.util.module_from_spec(spec11)
    spec11.loader.exec_module(mod11)
    ctx11 = type("C", (), {"workspace": type("W", (), {"root": tmp_path})})()
    res11 = {r.name: r.passed for r in mod11.check(ctx11)}
    assert all(res11.values()), res11


def test_runner_sandbox_env_strips_repo_root_and_agent_steps_excludes_wrapup(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}/custom/lib")
    with runner_mod._sandbox_env(tmp_path):
        assert Path.cwd() == tmp_path.resolve()
        assert str(REPO_ROOT) not in os.environ.get("PYTHONPATH", "")
        assert "no:deepeval" in os.environ.get("PYTEST_ADDOPTS", "")
    assert str(REPO_ROOT) in os.environ.get("PYTHONPATH", "")

    agent = type("A", (), {"last_stats": {"steps": 56, "agent_steps": 55}})()
    assert runner_mod._agent_steps(agent) == 55
