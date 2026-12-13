"""The endpoint probe and fail-fast preflights: any model, any endpoint, in seconds.

Offline: a local HTTP server stands in for any OpenAI-compatible endpoint, so
these tests never touch the network.

Run with plain ``pytest tests/test_eval_probe.py``.
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.evals.harness import judge as judge_module                      # noqa: E402
from tests.evals.harness import serving as serving_module                  # noqa: E402
from tests.evals.harness import probe as probe_module                      # noqa: E402
from tests.evals.harness.probe import probe_target, split_chain_spec      # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output quiet
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        auth = self.headers.get("Authorization") or ""
        if "chat/completions" not in self.path:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"error": "route not found"}')
            return
        if body.get("model") == "not-a-real-model":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"error": "model not found"}')
            return
        if "Bearer" not in auth:
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error": "missing bearer"}')
            return
        payload = {
            "choices": [{"message": {"role": "assistant", "content": "pong"}}],
        }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


@pytest.fixture(scope="module")
def endpoint():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()


# ------------------------------------------------------------------ probe_target
def test_probe_target_ok(endpoint):
    result = probe_target("openai", "any-model", endpoint, api_key="k")
    assert result.ok and result.http_status == 200 and "pong" in result.reply
    assert "OK" in result.render()


def test_probe_target_classifies_model_not_found(endpoint):
    result = probe_target("openai", "not-a-real-model", endpoint, api_key="k")
    assert not result.ok and result.http_status == 404
    assert "model or route not found" in result.error


def test_probe_target_classifies_auth(endpoint, monkeypatch):
    for name in ("EVAL_OPENAI_API_KEY", "EVAL_SERVING_API_KEY", "AGENT_API_KEY",
                 "EVAL_NVIDIA_API_KEY", "NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    result = probe_target("openai", "any-model", endpoint, api_key="")
    assert not result.ok and result.http_status == 401
    assert "auth rejected" in result.error


def test_probe_target_classifies_dead_endpoint():
    result = probe_target("ollama", "llama3", "http://127.0.0.1:1", timeout=2)
    assert not result.ok and "refused" in result.error


def test_probe_defaults_base_url_per_provider(monkeypatch):
    captured = {}

    def fake_post(url, payload, headers, timeout):
        captured["url"] = url
        return 200, '{"choices": [{"message": {"content": "hi"}}]}'

    monkeypatch.setattr(probe_module, "_post_json", fake_post)
    result = probe_target("nvidia", "m", "", api_key="k")
    assert result.ok
    assert captured["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"


# ------------------------------------------------------------------ chain parsing
def test_split_chain_spec_variants():
    assert split_chain_spec("nvidia:m@https://host/v1") == ("nvidia", "m", "https://host/v1")
    assert split_chain_spec("openai:gpt-4o") == ("openai", "gpt-4o", "")
    assert split_chain_spec("bare-model") == ("", "bare-model", "")
    assert split_chain_spec("  ") == ("", "", "")


def test_judge_chain_parses_per_target_urls():
    targets = judge_module._parse_chain(
        "nvidia:poolside/laguna-xs-2.1@https://integrate.api.nvidia.com/v1,local:qwen@http://127.0.0.1:11434/v1"
    )
    assert [(t.provider, t.model, t.base_url) for t in targets] == [
        ("nvidia", "poolside/laguna-xs-2.1", "https://integrate.api.nvidia.com/v1"),
        ("local", "qwen", "http://127.0.0.1:11434/v1"),
    ]
    assert judge_module.target_base_url(targets[1]) == "http://127.0.0.1:11434/v1"


def test_serving_chain_parses_per_target_urls(monkeypatch):
    monkeypatch.setenv("EVAL_SERVING_CHAIN", "openai:a@http://127.0.0.1:9/v1,nvidia:b")
    specs = serving_module._chain_specs()
    assert specs == [("openai", "a", "http://127.0.0.1:9/v1"), ("nvidia", "b", "")]


# ------------------------------------------------------------------ preflights
def test_judge_preflight_fails_fast_when_no_target_answers(monkeypatch):
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "nvidia")
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "ghost-model")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")

    def dead_probe(*args, **kwargs):
        return probe_module.ProbeResult("nvidia/ghost-model", False, http_status=404,
                                        error="model or route not found")

    monkeypatch.setattr(judge_module, "probe_target", dead_probe)
    with pytest.raises(RuntimeError, match="no judge target answers"):
        judge_module.judge_preflight()


def test_judge_preflight_passes_with_one_live_target(monkeypatch):
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "nvidia")
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "good-model")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")

    def live_probe(*args, **kwargs):
        return probe_module.ProbeResult("nvidia/good-model", True, reply="pong")

    monkeypatch.setattr(judge_module, "probe_target", live_probe)
    judge_module.judge_preflight()  # must not raise


def test_judge_preflight_probe_can_be_disabled(monkeypatch):
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "nvidia")
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "ghost-model")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    monkeypatch.setenv("EVAL_JUDGE_PROBE", "0")

    def dead_probe(**kwargs):  # must never be called
        raise AssertionError("probe ran despite EVAL_JUDGE_PROBE=0")

    monkeypatch.setattr(judge_module, "probe_target", dead_probe)
    judge_module.judge_preflight()  # key check passes, probe skipped


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))