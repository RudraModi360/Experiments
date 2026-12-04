"""Live-model tests for the reasoning-model recovery path.

These drive the real endpoint (Splash's OpenAI-compatible server, Qwen3.6) so
the fix is verified from both ends:

* the wire format (``reasoning_content`` / ``finish_reason`` / usage detail)
* the agent's turn loop, with a real tool call and a real recovery

All of them send real requests to the model, so they only run when
``EVAL_LIVE_MODEL=1`` is set and the endpoint answers.
"""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import requests  # noqa: E402

from context_agent.agent import IntelligentAgent                    # noqa: E402
from context_agent.config import Config                              # noqa: E402
from tests.evals.harness.serving import (                            # noqa: E402
    DEFAULT_OPENAI_API_KEY,
    DEFAULT_OPENAI_BASE_URL,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_OPENAI_NUM_CTX,
)

LIVE = os.environ.get("EVAL_LIVE_MODEL", "").strip().lower() in {"1", "true", "yes", "on"}


def _endpoint_up() -> bool:
    try:
        return requests.get(f"{DEFAULT_OPENAI_BASE_URL}/models", timeout=5).ok
    except requests.RequestException:
        return False


pytestmark = pytest.mark.skipif(
    not (LIVE and _endpoint_up()),
    reason="set EVAL_LIVE_MODEL=1 with the local model server running on :8000",
)


def _client():
    from tests.evals.harness.serving import ChatCompletionsLLM

    cfg = Config(model=DEFAULT_OPENAI_MODEL, provider="openai", base_url=DEFAULT_OPENAI_BASE_URL,
                 api_key=DEFAULT_OPENAI_API_KEY, num_ctx=DEFAULT_OPENAI_NUM_CTX)
    return ChatCompletionsLLM(cfg, model=DEFAULT_OPENAI_MODEL, base_url=DEFAULT_OPENAI_BASE_URL,
                              api_key=DEFAULT_OPENAI_API_KEY, label=DEFAULT_OPENAI_MODEL)


def _build_chain(num_ctx=DEFAULT_OPENAI_NUM_CTX):
    from tests.evals.harness.serving import FallbackLLM, build_serving_targets, serving_num_ctx

    cfg = Config(model=DEFAULT_OPENAI_MODEL, provider="openai", base_url=DEFAULT_OPENAI_BASE_URL,
                 api_key=DEFAULT_OPENAI_API_KEY, num_ctx=num_ctx, show_tools=False)
    chain = FallbackLLM(build_serving_targets(cfg), num_ctx=serving_num_ctx())
    # The harness clamps the budget to the serving target's window.
    if chain.num_ctx < cfg.num_ctx:
        cfg.num_ctx = chain.num_ctx
    return cfg, chain


# ------------------------------------------------------------------ wire format
def test_a_model_really_does_return_reasoning_only():
    """Reproduce the round-9 failure mode against the live server."""
    messages = [{"role": "user", "content":
                 "Think step by step, but very carefully: a JSON parser decodes "
                 "\\u0041 then \\u00e9; write out every state of the decode loop "
                 "in full before you answer."}]
    reply = _client().chat(messages, None, num_predict=96)
    assert reply.finish_reason, "the server must report why generation stopped"
    assert reply.empty_kind() in {"reasoning_only", "truncated", "blank"}, reply.empty_kind()
    if reply.empty_kind() == "reasoning_only":
        assert reply.reasoning and "reasoning" not in reply.message.get("content", "")
    # Whatever the outcome, the classifier now explains it.
    assert reply.describe_empty()


def test_b_a_bigger_budget_returns_an_answer():
    """Same prompt, more output tokens: the truncation clears."""
    messages = [{"role": "user", "content":
                 "In one short sentence, what does \\u0041 decode to? "
                 "Answer immediately without a long chain of thought."}]
    reply = _client().chat(messages, None, num_predict=DEFAULT_OPENAI_NUM_CTX // 8)
    assert not reply.is_empty, f"still empty: {reply.describe_empty()}"
    assert (reply.message.get("content") or "").strip()


def test_c_reasoning_effort_none_keeps_the_budget_for_the_answer():
    """The retry path's capped effort: no thinking block, content present."""
    messages = [{"role": "user", "content":
                 "Name a C EOF sentinel in one short sentence."}]
    reply = _client().chat(messages, None, num_predict=256, reasoning="none")
    assert not reply.is_empty, reply.describe_empty()
    assert (reply.message.get("content") or "").strip()
    assert not reply.reasoning, "effort 'none' should not emit a reasoning block"


def test_d_the_server_accepts_echoed_reasoning_content():
    """The echo-back the agent now sends must not break the request."""
    messages = [
        {"role": "user", "content": "Write a file a.py containing x = 1."},
        {"role": "assistant", "content": "", "reasoning_content":
            "The user wants a.py with x = 1, so I call write_file now.",
         "tool_calls": [{"id": "call_echo1", "type": "function",
                         "function": {"name": "write_file",
                                      "arguments": "{\"path\": \"a.py\", \"content\": \"x = 1\\n\"}"}}]},
        {"role": "tool", "tool_call_id": "call_echo1", "content": "Overwrote a.py."},
    ]
    reply = _client().chat(messages, None, num_predict=512)
    assert not reply.is_empty or reply.reasoning, reply.describe_empty()


def test_e_tool_call_can_be_truncated_and_then_capped():
    """A tool-calling turn with a tiny budget, then the capped-effort recovery."""
    tools = [{
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a file in the current workspace.",
            "parameters": {"type": "object", "properties": {
                "path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"]},
        },
    }]
    messages = [{"role": "user", "content":
                 "Create notes.txt containing the word hello. Use the tool."}]
    truncated = _client().chat(messages, tools, num_predict=64)
    assert truncated.empty_kind() in {"reasoning_only", "truncated", "blank"}
    recovered = _client().chat(messages, tools, num_predict=4096, reasoning="minimal")
    assert not recovered.is_empty, recovered.describe_empty()
    assert recovered.message.get("tool_calls") or (recovered.message.get("content") or "").strip()


# ------------------------------------------------------------ agent end to end
def test_f_agent_recovers_from_a_live_reasoning_only_reply(tmp_path, monkeypatch):
    """Drive the real turn loop against the real server.

    The first call is deliberately capped to a few tokens so the server returns
    the reasoning-only reply that used to abort the run; the agent must recover,
    write the file and finish.
    """
    monkeypatch.chdir(tmp_path)
    cfg, chain = _build_chain()
    agent = IntelligentAgent(cfg, llm=chain)

    original_chat = chain.chat
    state = {"starved": False}

    def starved_first_call(messages, tools=None, **kwargs):
        if not state["starved"]:
            state["starved"] = True
            # Force the exact failure shape: raise budget after this one.
            return original_chat(messages, tools, num_predict=32, **kwargs)
        return original_chat(messages, tools, **kwargs)

    chain.chat = starved_first_call  # type: ignore[method-assign]
    out = agent.process_query(
        "Create a file named hello.py containing the line x = 1, then confirm it. "
        "Do not think long: act immediately."
    )
    assert not out.startswith("Model error"), out
    assert (tmp_path / "hello.py").exists(), "the recovery must still write the file"
    assert "x = 1" in (tmp_path / "hello.py").read_text()


def test_g_reasoning_is_echoed_in_a_live_two_step_run(tmp_path, monkeypatch):
    """A full live run must keep working with reasoning echoed back."""
    monkeypatch.chdir(tmp_path)
    cfg, chain = _build_chain()
    agent = IntelligentAgent(cfg, llm=chain)
    out = agent.process_query(
        "Write two files: one.py containing the single line 1 and two.py containing "
        "the single line 2. Then reply with exactly DONE."
    )
    assert not out.startswith("Model error"), out
    assert (tmp_path / "one.py").exists() and (tmp_path / "two.py").exists()
    assistant_msgs = [m for m in agent.ctx.history
                      if m.get("role") == "assistant" and m.get("tool_calls")]
    assert any(m.get("reasoning") for m in assistant_msgs), \
        "a live reasoning model must return reasoning that the loop stores"
    # ...and it must actually be sent back on the following request.
    view = agent.ctx.build_view(None)
    sent = [m for m in view
            if m.get("role") == "assistant" and m.get("reasoning_content")]
    assert sent, "the echoed reasoning never reached the request"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))