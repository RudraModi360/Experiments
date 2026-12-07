"""NVIDIA NIM as a CLI provider (no network calls).

The agent already had ``--provider llama-cpp|google|ollama|mirai`` and NVIDIA NIM
speaks the same OpenAI Chat Completions protocol, so the wiring that matters is
endpoint/key/model selection. These tests pin that without touching the network.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from context_agent.config import Config                                  # noqa: E402
from context_agent.llm.errors import LLMError                            # noqa: E402
from context_agent.llm.provider import (                                  # noqa: E402
    DEFAULT_NVIDIA_MODEL,
    NVIDIA_BASE_URL,
    create_llm,
    nvidia_api_key,
)

KEY_ENV = ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY", "AGENT_API_KEY",
           "LLAMA_CPP_API_KEY")
MODEL_ENV = ("NVIDIA_MODEL", "AGENT_MODEL")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in KEY_ENV + MODEL_ENV:
        monkeypatch.delenv(name, raising=False)


def _nvidia_cfg(**kwargs):
    kwargs.setdefault("provider", "nvidia")
    return Config(**kwargs)


# ------------------------------------------------------------------ selection
def test_nvidia_default_endpoint_and_label():
    llm = create_llm(_nvidia_cfg(api_key="nvapi-test"))
    assert llm.label == "nvidia"
    assert llm.chat_url == f"{NVIDIA_BASE_URL}/chat/completions"
    assert llm.cfg.provider == "nvidia"


@pytest.mark.parametrize("provider", ["nvidia", "nvidia-nim", "nim", "NVIDIA"])
def test_provider_aliases_all_resolve(provider):
    llm = create_llm(_nvidia_cfg(provider=provider, api_key="k"))
    assert llm.label == "nvidia"
    # The alias is canonicalised on the built config so the banner and /provider
    # read the same way whichever spelling was used.
    assert llm.cfg.provider == "nvidia"


def test_custom_endpoint_is_honoured():
    """A self-hosted NIM container uses --endpoint instead of the gateway."""
    llm = create_llm(_nvidia_cfg(api_key="k", base_url="http://127.0.0.1:8000/v1"))
    assert llm.chat_url == "http://127.0.0.1:8000/v1/chat/completions"


def test_custom_endpoint_without_v1_suffix_gets_one():
    llm = create_llm(_nvidia_cfg(api_key="k", base_url="http://127.0.0.1:8000"))
    assert llm.chat_url == "http://127.0.0.1:8000/v1/chat/completions"


# ------------------------------------------------------------------------ key
def test_key_comes_from_nvidia_api_key(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-env")
    llm = create_llm(_nvidia_cfg())
    assert llm._session.headers["Authorization"] == "Bearer nvapi-env"


def test_explicit_api_key_wins_over_env(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-env")
    llm = create_llm(_nvidia_cfg(api_key="from-flag"))
    assert llm._session.headers["Authorization"] == "Bearer from-flag"


def test_nvidia_nim_api_key_is_a_fallback(monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-nim")
    llm = create_llm(_nvidia_cfg())
    assert llm._session.headers["Authorization"] == "Bearer nvapi-nim"


def test_missing_key_is_a_clear_error_and_not_a_401_later(monkeypatch):
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    cfg = _nvidia_cfg()
    with pytest.raises(LLMError, match="NVIDIA_API_KEY"):
        create_llm(cfg)


def test_nvidia_api_key_helper_prefers_cfg():
    cfg = _nvidia_cfg(api_key="from-cfg")
    assert nvidia_api_key(cfg) == "from-cfg"


# ---------------------------------------------------------------------- model
def test_default_model_when_none_was_chosen(monkeypatch):
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    # Written back onto the live config so the banner, /model and the session
    # record all show the model that was actually called.
    assert llm.cfg.model == DEFAULT_NVIDIA_MODEL
    assert cfg.model == DEFAULT_NVIDIA_MODEL


def test_explicit_model_is_kept(monkeypatch):
    cfg = _nvidia_cfg(api_key="k", model="meta/llama-3.3-70b-instruct")
    cfg._explicit.add("model")
    llm = create_llm(cfg)
    assert llm.cfg.model == "meta/llama-3.3-70b-instruct"


def test_nvidia_model_env_fills_the_gap(monkeypatch):
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/nemotron-9b")
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    assert llm.cfg.model == "nvidia/nemotron-9b"


def test_agent_model_env_counts_as_chosen(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL", "my/own-model")
    cfg = _nvidia_cfg(api_key="k", model="my/own-model")
    cfg._explicit.add("model")
    llm = create_llm(cfg)
    assert llm.cfg.model == "my/own-model"


# ------------------------------------------------------------- request payload
def test_payload_carries_the_model_and_tools():
    cfg = _nvidia_cfg(api_key="k", model="nvidia/nemotron-9b")
    cfg._explicit.add("model")
    llm = create_llm(cfg)
    payload = llm._payload([{"role": "user", "content": "hi"}],
                           [{"type": "function", "function": {"name": "bash"}}],
                           False, None, None)
    assert payload["model"] == "nvidia/nemotron-9b"
    assert payload["tool_choice"] == "auto"
    assert payload["max_tokens"]
    assert payload["tools"]


def test_other_providers_are_unaffected():
    # llama-cpp keeps its own label instead of inheriting nvidia's.
    cfg = Config(provider="llama-cpp", base_url="http://127.0.0.1:8000/v1", api_key="k")
    assert create_llm(cfg).label == "llama.cpp"
    assert create_llm(Config(provider="gemini", api_key="k")).label == "google"


# ------------------------------------------------------------------ tool history
# The failure this pins: the agent stores a tool call as {"function": {...}}
# with no id and dict arguments, and a tool result as {"role": "tool",
# "tool_name": ...} with no tool_call_id. llama.cpp accepts that; NVIDIA NIM
# rejects the replay with "missing field `id`", so the turn after the first
# tool call dies. The agent worked on NIM for a single reply and then stopped.

def _history():
    return [
        {"role": "user", "content": "list files"},
        {"role": "assistant", "content": "", "reasoning": "need ls",
         "tool_calls": [{"function": {"name": "bash", "arguments": {"command": "ls"}}}]},
        {"role": "tool", "tool_name": "bash", "content": "a.txt\nb.txt"},
    ]


def test_tool_history_is_openai_shaped_for_strict_endpoints():
    cfg = _nvidia_cfg(api_key="k", model="nvidia/nemotron-9b")
    llm = create_llm(cfg)
    messages = llm._payload(_history(), None, False, None, None)["messages"]

    call = messages[1]["tool_calls"][0]
    assert call["id"]                       # NIM requires an id on the call
    assert isinstance(call["function"]["arguments"], str)   # and a JSON string
    assert json.loads(call["function"]["arguments"]) == {"command": "ls"}

    result = messages[2]
    assert result["tool_call_id"] == call["id"]   # the result must match its call
    assert "tool_name" not in result              # not part of the OpenAI schema


def test_tool_history_keeps_ids_already_reported_by_the_endpoint():
    history = _history()
    history[1]["tool_calls"][0]["id"] = "chatcmpl-123"
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    messages = llm._payload(history, None, False, None, None)["messages"]
    assert messages[1]["tool_calls"][0]["id"] == "chatcmpl-123"
    assert messages[2]["tool_call_id"] == "chatcmpl-123"


def test_tool_history_uses_the_agents_recorded_id():
    """The agent remembers the id it got, in _meta, for exactly this replay."""
    history = _history()
    history[2]["_meta"] = {"tool_call_id": "chatcmpl-9"}
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    messages = llm._payload(history, None, False, None, None)["messages"]
    assert messages[2]["tool_call_id"] == "chatcmpl-9"


def test_streamed_tool_calls_keep_their_id():
    """A dropped id makes the next turn invalid on every strict endpoint."""
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)

    class FakeResponse:
        def iter_lines(self, decode_unicode=True):
            lines = [
                'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"chatcmpl-7",'
                '"function":{"name":"bash","arguments":"{\\"comm"}}]}}]}',
                'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,'
                '"function":{"arguments":"and\\":\\"ls\\"}"}}]}}]}',
                "data: [DONE]",
            ]
            return iter([line for line in lines if line])

    llm._send = lambda *a, **k: FakeResponse()          # type: ignore[method-assign]
    reply = llm.chat_stream([{"role": "user", "content": "go"}], None, on_token=None)
    (call,) = reply.message["tool_calls"]
    assert call["id"] == "chatcmpl-7"
    assert call["function"]["arguments"] == {"command": "ls"}


def test_parallel_tool_calls_are_paired_in_order():
    history = [
        {"role": "user", "content": "read both"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "a"}}},
            {"function": {"name": "read_file", "arguments": {"path": "b"}}},
        ]},
        {"role": "tool", "tool_name": "read_file", "content": "contents of a"},
        {"role": "tool", "tool_name": "read_file", "content": "contents of b"},
    ]
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    messages = llm._payload(history, None, False, None, None)["messages"]

    (first, second) = messages[1]["tool_calls"]
    assert first["id"] != second["id"]
    assert messages[2]["tool_call_id"] == first["id"]
    assert messages[3]["tool_call_id"] == second["id"]


def test_extra_tool_result_never_invents_a_new_call():
    """A stubbed/compacted history must not reference a call that never existed."""
    history = [
        {"role": "user", "content": "list files"},
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": "bash", "arguments": {"command": "ls"}}}]},
        {"role": "tool", "tool_name": "bash", "content": "(output cleared)",
         "_meta": {"stub": True}},
        {"role": "tool", "tool_name": "bash", "content": "a.txt"},   # surplus result
    ]
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    messages = llm._payload(history, None, False, None, None)["messages"]

    call_id = messages[1]["tool_calls"][0]["id"]
    tool_ids = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
    assert tool_ids == [call_id, call_id]   # both point at the real call


# ------------------------------------------------------- SSE keep-alive handling
# The failure this pins: NVIDIA NIM sends a bare ":" line roughly every 15s
# while a long generation is still thinking. Both clients passed it to
# json.loads(), so every request that stalled over 15s died with
# "invalid streaming JSON: :" - which is exactly when the model is writing
# something big. An SSE line starting with ":" is a comment, not data.

def test_sse_comment_lines_are_discarded():
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)

    class FakeResponse:
        # NIM's real shape: keep-alives interleaved with real chunks
        def iter_lines(self, decode_unicode=True):
            lines = [
                ":",
                'data: {"choices":[{"index":0,"delta":{"content":"OK"}}]}',
                ":",
                'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
                "data: [DONE]",
            ]
            return iter([line for line in lines if line])

    llm._send = lambda *a, **k: FakeResponse()          # type: ignore[method-assign]
    seen: list = []
    parsed = llm.chat_stream([{"role": "user", "content": "go"}], None, on_token=seen.append)
    assert seen == ["OK"]
    assert parsed.finish_reason == "stop"
    assert parsed.message["content"] == "OK"


def test_keepalive_line_never_reaches_the_json_parser():
    """``:`` must be dropped by _stream_lines, not fail later."""
    from context_agent.llm.llama_cpp import LlamaCppLLM

    class FakeResponse:
        def iter_lines(self, decode_unicode=True):
            return iter([":", 'data: {"a":1}'])

    lines = list(LlamaCppLLM._stream_lines(FakeResponse()))
    assert lines == ['{"a":1}']


def test_harness_client_discards_keepalive_lines_too():
    """The eval client had the same defect; the fix must live in both."""
    from tests.evals.harness.serving import ChatCompletionsLLM

    class FakeResponse:
        def iter_lines(self, decode_unicode=True):
            return iter([":", 'data: {"a":1}', ":"])

    assert list(ChatCompletionsLLM._stream_lines(FakeResponse())) == ['{"a":1}']


# ------------------------------------------------------- stream retry (not fatal)
# A stream that dies before its first token can be re-requested safely. One that
# has already emitted text cannot: the prefix is on screen and a replay would
# print it twice.

def test_malformed_stream_before_any_token_is_retried():
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    attempts = {"n": 0}

    class Flaky:
        def iter_lines(self, decode_unicode=True):
            attempts["n"] += 1
            if attempts["n"] == 1:
                return iter(["data: {not json}"])
            return iter([
                'data: {"choices":[{"index":0,"delta":{"content":"recovered"}}]}',
                'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
                "data: [DONE]",
            ])

    llm._send = lambda *a, **k: Flaky()               # type: ignore[method-assign]
    seen: list = []
    parsed = llm.chat_stream([{"role": "user", "content": "go"}], None, on_token=seen.append)
    assert attempts["n"] == 2                          # one retry, then success
    assert parsed.message["content"] == "recovered"
    assert llm._stream_retries == 0                    # budget handed back


def test_malformed_stream_after_a_token_is_not_replayed():
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)

    class HalfStream:
        def iter_lines(self, decode_unicode=True):
            # text already reached the caller, then the stream breaks
            return iter([
                'data: {"choices":[{"index":0,"delta":{"content":"half "}}]}',
                "data: {broken",
            ])

    llm._send = lambda *a, **k: HalfStream()           # type: ignore[method-assign]
    seen: list = []
    with pytest.raises(LLMError, match="invalid streaming JSON"):
        llm.chat_stream([{"role": "user", "content": "go"}], None, on_token=seen.append)
    assert seen == ["half "]                           # the prefix is not repeated
    assert llm._stream_retries == 0                    # ...and the budget is free again


def test_stream_retry_budget_is_spent_eventually():
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)
    llm._MAX_STREAM_RETRIES = 3
    attempts = {"n": 0}

    class AlwaysBroken:
        def iter_lines(self, decode_unicode=True):
            attempts["n"] += 1
            return iter(["data: {still not json}"])

    llm._send = lambda *a, **k: AlwaysBroken()         # type: ignore[method-assign]
    with pytest.raises(LLMError, match="invalid streaming JSON"):
        llm.chat_stream([{"role": "user", "content": "go"}], None, on_token=None)
    assert attempts["n"] == 4                          # 1 try + 3 retries, then give up


def test_stream_error_messages_name_the_actual_provider():
    """A NIM failure must not say 'llama.cpp'."""
    cfg = _nvidia_cfg(api_key="k")
    llm = create_llm(cfg)

    class Broken:
        def iter_lines(self, decode_unicode=True):
            return iter(["data: {broken"])

    llm._send = lambda *a, **k: Broken()               # type: ignore[method-assign]
    with pytest.raises(LLMError) as exc:
        llm.chat_stream([{"role": "user", "content": "go"}], None, on_token=None)
    assert "nvidia" in str(exc.value)
    assert "llama.cpp" not in str(exc.value)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))