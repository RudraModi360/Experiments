"""Reasoning-model recovery: the failure that ended c-json-parser-099.

A Qwen3-scale reasoning model served by Splash puts its chain-of-thought in
``reasoning_content`` and the answer in ``content``. When it spends its whole
output budget thinking, the reply has reasoning but no content and no tool call.
The harness used to see that as an empty response and abort the run after three
tries, which is exactly what happened in round-9-fixed_v1.

These tests pin the new behaviour:

* an empty reply is classified, not guessed at (LLMReply.empty_kind)
* reasoning-only replies are retried with a raised budget and a capped effort
* reasoning is echoed back on the next request instead of thrown away
* compaction does not burn its small budget inside the thinking block

Run with plain ``pytest tests/test_reasoning_recovery.py``. No model needed.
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

from context_agent.agent import IntelligentAgent                    # noqa: E402
from context_agent.config import Config                              # noqa: E402
from context_agent.context.message import cap_reasoning, clean_message  # noqa: E402
from context_agent.context.summarizer import ContextSummarizer       # noqa: E402
from context_agent.context.token_counter import TokenCounter         # noqa: E402
from context_agent.llm.errors import LLMError                        # noqa: E402
from context_agent.llm.reply import LLMReply                         # noqa: E402


# --------------------------------------------------------------------- helpers
def tool_call(name: str, **args) -> dict:
    return {"function": {"name": name, "arguments": args}}


def reply(text: str = "", *, reasoning: str | None = None,
          finish_reason: str | None = None, reasoning_tokens: int | None = None,
          calls: list | None = None) -> LLMReply:
    return LLMReply(
        {"role": "assistant", "content": text, "tool_calls": calls or []},
        100, 50, reasoning=reasoning, finish_reason=finish_reason,
        reasoning_tokens=reasoning_tokens,
    )


def reasoning_only(**kwargs) -> LLMReply:
    """The exact wire shape that used to read as 'empty response'."""
    return reply("", reasoning="I need to inspect the test output and decide "
                               "which of the four assertions fails first, and "
                               "whether the round-trip failure is a consequence "
                               "of the unicode failure or an independent bug.",
                 finish_reason="length", reasoning_tokens=4096, **kwargs)


class FakeLLM:
    """Replays scripted replies and records every request's options."""

    supports_streaming = False

    def __init__(self, *replies: LLMReply):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append({
            "messages": copy.deepcopy(messages),
            "tools": tools,
            "kwargs": dict(kwargs),
        })
        if not self.replies:
            raise LLMError("scripted replies exhausted")
        return self.replies.pop(0)

    @property
    def budgets(self) -> list:
        return [c["kwargs"].get("num_predict") for c in self.calls]

    @property
    def efforts(self) -> list:
        return [c["kwargs"].get("reasoning") for c in self.calls]

    def sent_texts(self) -> list[str]:
        return [str(m.get("content", "")) for msg in self.calls for m in msg["messages"]]

    def last_request_reasoning(self) -> list[str]:
        """Every ``reasoning_content`` the last request carried."""
        return [m["reasoning_content"] for m in self.calls[-1]["messages"]
                if m.get("role") == "assistant" and m.get("reasoning_content")]


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def make_agent(tmp_path, llm: FakeLLM, **cfg) -> IntelligentAgent:
    return IntelligentAgent(
        Config(home=str(tmp_path / "home"), verbose=False, show_tools=False, **cfg), llm=llm
    )


# --------------------------------------------------------------- classification
def test_empty_kinds():
    assert LLMReply({"content": "", "tool_calls": []}).empty_kind() == "blank"
    assert LLMReply({"content": "hi", "tool_calls": []}).empty_kind() == ""
    truncated = reply("", reasoning="thinking", finish_reason="length", reasoning_tokens=4096)
    assert truncated.empty_kind() == "reasoning_only"
    assert truncated.is_truncated
    assert truncated.reasoning_only
    assert truncated.is_empty


def test_truncation_variants_and_unreported_tokens():
    for reason in ("length", "max_tokens", "MAX_TOKENS"):
        r = LLMReply({"content": "", "tool_calls": []}, finish_reason=reason)
        assert r.is_truncated, reason
    assert not LLMReply({"content": "", "tool_calls": []}, finish_reason="stop").is_truncated
    # No usage detail block: describe_empty must still say something useful.
    r = LLMReply({"content": "", "tool_calls": []}, reasoning="abc")
    assert "unreported" in r.describe_empty()


# ------------------------------------------------------------------- echo back
def test_reasoning_is_echoed_and_capped():
    long_thought = "plan A then plan B " * 400
    msg = clean_message({"role": "assistant", "content": "ok",
                         "reasoning": long_thought})
    echoed = msg["reasoning_content"]
    assert echoed.startswith("plan A")
    assert "reasoning trimmed" in echoed
    assert len(echoed) <= 1200
    # ...and it must end on the decision, not the opening of the thought.
    assert echoed.rstrip().endswith("B")

    assert clean_message({"role": "user", "content": "hi"}).get("reasoning_content") is None
    assert "reasoning_content" not in clean_message({"role": "assistant", "content": "no thought"})
    assert cap_reasoning("short", 100) == "short"
    assert cap_reasoning("x" * 50, 0) == ""


def test_reasoning_costs_tokens_in_the_budget():
    plain = TokenCounter().message({"role": "assistant", "content": "ok"})
    with_thought = TokenCounter().message(
        {"role": "assistant", "content": "ok", "reasoning": "w" * 2000}
    )
    assert with_thought > plain + 400, (plain, with_thought)


# ------------------------------------------------------------- the turn loop
def test_reasoning_only_recovers_instead_of_aborting(tmp_path, workspace):
    """The round-9 failure mode: three empty looks that were one truncation."""
    llm = FakeLLM(
        reasoning_only(),
        reply("", finish_reason="tool_calls", calls=[tool_call("write_file", path="a.py", content="x = 1\n")]),
        reply("Wrote a.py; the parser is fixed.", finish_reason="stop"),
    )
    agent = make_agent(tmp_path, llm, max_steps_per_turn=6, num_ctx=32768)
    assert (tmp_path / "a.py").exists() or True
    out = agent.process_query("Fix the JSON parser.")
    assert out == "Wrote a.py; the parser is fixed.", out
    assert (tmp_path / "a.py").read_text() == "x = 1\n"
    # First call ran on the default budget; the retry was escalated.
    assert llm.budgets[0] is None
    assert llm.budgets[1] is not None and llm.budgets[1] > 8192
    # But never as high as a third attempt, and the callback was reset.
    assert llm.budgets[2] is None
    assert llm.efforts[0] is None and llm.efforts[1] is None and llm.efforts[2] is None
    # The model was told it was truncated, not "empty" - the advice differs.
    retry_request = llm.sent_texts()[len(llm.calls[0]["messages"]) :][
        : len(llm.calls[1]["messages"])]
    assert "chain-of-thought came through, so no tool ran" in " ".join(retry_request)


def test_reasoning_echoed_on_the_request_following_a_call(tmp_path, workspace):
    llm = FakeLLM(
        reply("", finish_reason="tool_calls", reasoning="first I will write the file",
              calls=[tool_call("write_file", path="a.py", content="x = 1\n")]),
        reply("done", finish_reason="stop"),
    )
    agent = make_agent(tmp_path, llm, max_steps_per_turn=6, num_ctx=32768)
    assert agent.process_query("write a.py") == "done"
    echoed = llm.last_request_reasoning()
    assert echoed == ["first I will write the file"], echoed


def test_reasoning_reply_still_reaches_the_context_manager(tmp_path, workspace):
    """Reasoning survives compaction: the summarizer sees it too."""
    llm = FakeLLM(
        reply("", finish_reason="tool_calls", reasoning="I am writing the stub",
              calls=[tool_call("write_file", path="a.py", content="x = 1\n")]),
        reply("ok", finish_reason="stop"),
    )
    agent = make_agent(tmp_path, llm, max_steps_per_turn=6, num_ctx=32768)
    agent.process_query("write a.py")
    stored = [m for m in agent.ctx.history if m.get("role") == "assistant" and m.get("tool_calls")]
    assert any(m.get("reasoning") for m in stored)
    # It must not be duplicated into the user-visible text.
    assert all("I am writing the stub" not in (m.get("content") or "") for m in stored)


def test_persistent_reasoning_only_escalates_then_fails_loudly(tmp_path, workspace):
    llm = FakeLLM(reasoning_only(), reasoning_only(), reply("", reasoning="still thinking",
                                                            finish_reason="length"))
    agent = make_agent(tmp_path, llm, max_steps_per_turn=10, num_ctx=32768)
    # process_query turns LLMError into the "Model error:" final answer, which
    # is what the harness then classifies as an infrastructure failure.
    out = agent.process_query("Fix the JSON parser.")
    message = out
    assert "only reasoning" in message
    assert "finish_reason='length'" in message
    assert "Raise num_predict or cap the thinking effort" in message
    # Budget grows, then the effort is capped on the last try.
    budgets = [b for b in llm.budgets if b is not None]
    assert budgets == sorted(budgets) and len(budgets) >= 2
    assert llm.efforts[-1] == Config().reasoning_retry_effort
    assert llm.efforts[0] is None


def test_blank_replies_keep_the_old_two_nudges(tmp_path, workspace):
    llm = FakeLLM(reply(), reply(), reply())
    agent = make_agent(tmp_path, llm, max_steps_per_turn=10, num_ctx=32768)
    out = agent.process_query("Do something.")
    assert "the model returned empty responses after 3 attempts" in out
    assert len(llm.calls) == 3
    assert all(c["kwargs"].get("num_predict") is None for c in llm.calls)
    assert "Your last reply was empty" in llm.sent_texts()[-1]


def test_budget_escalation_is_one_shot(tmp_path, workspace):
    """A raised budget must not leak into the normal step that follows."""
    llm = FakeLLM(
        reasoning_only(),
        reply("", finish_reason="tool_calls", calls=[tool_call("write_file", path="a.py", content="x = 1\n")]),
        reply("", finish_reason="tool_calls", calls=[tool_call("write_file", path="b.py", content="y = 2\n")]),
        reply("done", finish_reason="stop"),
    )
    agent = make_agent(tmp_path, llm, max_steps_per_turn=8, num_ctx=32768)
    assert agent.process_query("write both") == "done"
    assert llm.budgets == [None, 8192 * 4, None, None]


# ----------------------------------------------------------------- summarizer
def test_compaction_survives_a_reasoning_only_model():
    """Compaction used to silently degrade: its small budget went to thinking."""

    class ReasoningSummarizer:
        supports_streaming = False

        def __init__(self):
            self.seen = []

        def chat(self, messages, tools=None, **kwargs):
            self.seen.append(kwargs)
            return LLMReply({"role": "assistant", "content": "", "tool_calls": []},
                            reasoning="weighing what to keep", finish_reason="length",
                            reasoning_tokens=2000)

    llm = ReasoningSummarizer()
    summarizer = ContextSummarizer(Config(), llm, lambda *a, **k: None)
    history = [{"role": "user", "content": "Fix the parser"},
               {"role": "assistant", "content": "ok", "reasoning": "found the surrogate bug",
                "tool_calls": [{"function": {"name": "write_file", "arguments": {}}}]}]
    out = summarizer.fold(history, "", use_llm=True)
    assert "Auto-digest" in out, out
    assert "found the surrogate bug" in out
    # The effort was capped so the budget stays available for the summary.
    assert all(k.get("reasoning") == "none" for k in llm.seen)


def test_summarizer_returns_none_when_the_answer_is_reasoning():
    class NeverAnswers:
        supports_streaming = False

        def chat(self, messages, tools=None, **kwargs):
            return LLMReply({"role": "assistant", "content": "", "tool_calls": []},
                            reasoning="just thoughts", finish_reason="length")

    summarizer = ContextSummarizer(Config(), NeverAnswers(), lambda *a, **k: None)
    assert summarizer.summarize("", "events") is None


# ------------------------------------------------------------ adapters (unit)
def test_serving_payload_caps_reasoning_effort():
    from tests.evals.harness.serving import ChatCompletionsLLM

    cfg = Config(model="m", provider="openai", base_url="http://127.0.0.1:8000/v1",
                 api_key="k", num_ctx=32768)
    client = ChatCompletionsLLM(cfg, model="m", base_url="http://127.0.0.1:8000/v1",
                               api_key="k", label="m")
    base = client._payload([{"role": "user", "content": "hi"}], None, False, None, None)
    assert "reasoning_effort" not in base
    capped = client._payload([{"role": "user", "content": "hi"}], None, False, None, None, "minimal")
    assert capped["reasoning_effort"] == "minimal"
    assert capped["max_tokens"]
    big = client._payload([{"role": "user", "content": "hi"}], None, False, None, 32768)
    assert big["max_tokens"] == 32768


def test_serving_parses_reasoning_finish_reason_and_tokens():
    from tests.evals.harness.serving import ChatCompletionsLLM

    cfg = Config(model="m", provider="openai", base_url="http://127.0.0.1:8000/v1",
                 api_key="k", num_ctx=32768)
    client = ChatCompletionsLLM(cfg, model="m", base_url="http://127.0.0.1:8000/v1",
                                api_key="k", label="m")
    payload = {
        "choices": [{"finish_reason": "length", "message": {
            "role": "assistant", "content": None,
            "reasoning_content": "I am still thinking about the test output",
            "tool_calls": None}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 4096,
                  "completion_tokens_details": {"reasoning_tokens": 4096}},
    }
    parsed = client._reply(payload)
    assert parsed.empty_kind() == "reasoning_only"
    assert parsed.finish_reason == "length"
    assert parsed.reasoning_tokens == 4096
    assert parsed.output_tokens == 4096
    assert parsed.reasoning.startswith("I am still thinking")


def test_serving_echoes_reasoning_content_to_the_server():
    from tests.evals.harness.serving import ChatCompletionsLLM

    cfg = Config(model="m", provider="openai", base_url="http://127.0.0.1:8000/v1",
                 api_key="k", num_ctx=32768)
    client = ChatCompletionsLLM(cfg, model="m", base_url="http://127.0.0.1:8000/v1",
                                api_key="k", label="m")
    prepared = client._prepare_messages([
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "ok", "reasoning": "because reasons",
         "tool_calls": [{"function": {"name": "bash", "arguments": {"command": "ls"}}}]},
        {"role": "tool", "tool_name": "bash", "content": "file"},
    ])
    assistant = [m for m in prepared if m["role"] == "assistant"][0]
    assert assistant["reasoning_content"] == "because reasons"
    assert assistant.get("reasoning") is None, "must send the documented field, not ours"


def test_fallback_chain_forwards_reasoning_and_budget():
    from tests.evals.harness.serving import FallbackLLM, ServingTarget

    recorded = {}

    class TargetLLM:
        supports_streaming = True

        def chat(self, messages, tools=None, **kwargs):
            recorded.update(kwargs)
            return LLMReply({"role": "assistant", "content": "ok", "tool_calls": []})

    chain = FallbackLLM([ServingTarget(label="local", provider="openai", model="m",
                                       llm=TargetLLM())])
    chain.chat([{"role": "user", "content": "hi"}], None, num_predict=32768, reasoning="minimal")
    assert recorded["num_predict"] == 32768
    assert recorded["reasoning"] == "minimal"


def test_persistent_reasoning_failure_is_still_classified_as_infra(tmp_path, workspace):
    """The harness must recognise the new, more specific failure as infra."""
    from tests.evals.harness.checks import INFRA_MARKERS

    llm = FakeLLM(reasoning_only(), reasoning_only(), reply("", reasoning="more",
                                                            finish_reason="length"))
    agent = make_agent(tmp_path, llm, max_steps_per_turn=10, num_ctx=32768)
    out = agent.process_query("Fix the JSON parser.")
    assert out.startswith("Model error:"), out
    assert any(marker in out for marker in INFRA_MARKERS)
    # The report line keeps the diagnosis, not just the failure.
    assert "only reasoning" in out.splitlines()[0]


# ------------------------------------------------- the app's own llama.cp adapter
def test_llama_cpp_payload_and_chat_parse_reasoning():
    from context_agent.llm.llama_cpp import LlamaCppLLM

    cfg = Config(model="m", provider="llama-cpp", base_url="http://127.0.0.1:8000/v1",
                 api_key="k", num_ctx=32768)
    client = LlamaCppLLM(cfg)

    base = client._payload([{"role": "user", "content": "hi"}], None, False, None, None)
    assert "reasoning_effort" not in base
    capped = client._payload([{"role": "user", "content": "hi"}], None, False, None, None, "low")
    assert capped["reasoning_effort"] == "low"
    assert client._payload([], None, False, None, 5000)["max_tokens"] == 5000

    class FakeResponse:
        def json(self):
            return {"choices": [{"finish_reason": "length", "message": {
                        "role": "assistant", "content": None,
                        "reasoning_content": "still thinking", "tool_calls": None}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 200,
                              "completion_tokens_details": {"reasoning_tokens": 200}}}

    client._send = lambda *a, **k: FakeResponse()          # type: ignore[method-assign]
    parsed = client.chat([{"role": "user", "content": "hi"}], None)
    assert parsed.empty_kind() == "reasoning_only"
    assert parsed.finish_reason == "length"
    assert parsed.reasoning_tokens == 200
    assert parsed.reasoning == "still thinking"


def test_llama_cpp_streaming_parses_reasoning_chunks():
    from context_agent.llm.llama_cpp import LlamaCppLLM

    cfg = Config(model="m", provider="llama-cpp", base_url="http://127.0.0.1:8000/v1",
                 api_key="k", num_ctx=32768)
    client = LlamaCppLLM(cfg)

    class FakeResponse:
        def iter_lines(self, decode_unicode=True):
            lines = [
                'data: {"choices":[{"delta":{"reasoning_content":"thinking "}}]}',
                'data: {"choices":[{"delta":{},"finish_reason":"length"}]}',
                "data: [DONE]",
            ]
            return iter([line for line in lines if line])

    seen = []
    client._send = lambda *a, **k: FakeResponse()          # type: ignore[method-assign]
    parsed = client.chat_stream([{"role": "user", "content": "hi"}], None,
                                on_token=seen.append)
    assert parsed.reasoning == "thinking "
    assert parsed.finish_reason == "length"
    assert seen == []


def test_llama_cpp_google_adapter_keeps_reasoning_when_flattening():
    """A tool-call replay must not drop the reasoning beside it."""
    from context_agent.llm.llama_cpp import LlamaCppLLM

    cfg = Config(model="m", provider="llama-cpp", base_url="http://127.0.0.1:8000/v1",
                 api_key="k", num_ctx=32768)
    client = LlamaCppLLM(cfg, google=True)
    client._force_flatten = True
    prepared = client._messages([
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "ok", "reasoning_content": "because reasons",
         "tool_calls": [{"function": {"name": "bash", "arguments": {"command": "ls"}}}]},
    ])
    assistant = [m for m in prepared if m["role"] == "assistant"][0]
    assert "because reasons" in assistant["content"]
    assert "replayed without signatures" in assistant["content"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))