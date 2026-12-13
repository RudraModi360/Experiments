"""NVIDIA NIM judge wiring (no network calls)."""

from __future__ import annotations

import pytest

import tests.evals.harness.judge as judge_mod
from tests.evals.harness.judge import (
    JudgeTarget,
    _parse_chain,
    judge_chain,
    judge_preflight,
)

GOOGLE_KEYS = (
    "EVAL_GOOGLE_API_KEY",
    "GOOGLE_AI_STUDIO_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)
NVIDIA_KEYS = ("EVAL_NVIDIA_API_KEY", "NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY")


def _clear(monkeypatch, names):
    for name in names:
        monkeypatch.delenv(name, raising=False)


def test_parse_chain_accepts_nvidia_aliases():
    targets = _parse_chain("nvidia:poolside/laguna-xs-2.1, nim:other, nvidia-nim:third")
    assert [t.provider for t in targets] == ["nvidia", "nvidia", "nvidia"]
    assert targets[0].model == "poolside/laguna-xs-2.1"


def test_nvidia_is_primary_when_its_key_is_present(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.delenv("EVAL_JUDGE_CHAIN", raising=False)
    monkeypatch.delenv("EVAL_JUDGE_PROVIDER", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")

    targets = judge_chain()

    assert [t.label for t in targets] == ["nvidia/poolside/laguna-xs-2.1"]


def test_google_stays_as_fallback_after_nvidia(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.delenv("EVAL_JUDGE_CHAIN", raising=False)
    monkeypatch.delenv("EVAL_JUDGE_PROVIDER", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    monkeypatch.setenv("GEMINI_API_KEY", "google-test")

    labels = [t.label for t in judge_chain()]

    assert labels[0].startswith("nvidia/")
    assert labels[1].startswith("google/")


def test_explicit_provider_selects_nvidia(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.delenv("EVAL_JUDGE_CHAIN", raising=False)
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "nvidia")
    monkeypatch.setenv("EVAL_NVIDIA_MODEL", "poolside/laguna-xs-2.1")

    assert [t.label for t in judge_chain()] == ["nvidia/poolside/laguna-xs-2.1"]


def test_nvidia_model_uses_documented_call_shape(monkeypatch):
    _clear(monkeypatch, NVIDIA_KEYS)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    monkeypatch.setenv("EVAL_NVIDIA_MAX_TOKENS", "2048")
    monkeypatch.delenv("EVAL_NVIDIA_TEMPERATURE", raising=False)
    judge_mod._MODEL_CACHE.clear()

    model = judge_mod._build_model(JudgeTarget("nvidia", "poolside/laguna-xs-2.1"))

    assert model.name == "poolside/laguna-xs-2.1"
    assert model.base_url == "https://integrate.api.nvidia.com/v1"
    # The judge samples deterministically by default; 1.0 is opt-in.
    assert model.temperature == 0.0
    assert model.generation_kwargs["max_tokens"] == 2048
    assert model.generation_kwargs["top_p"] == 0.7
    extra = model.generation_kwargs["extra_body"]
    assert extra == {"chat_template_kwargs": {"enable_thinking": False}}
    judge_mod._MODEL_CACHE.clear()


def test_nvidia_temperature_override_is_honored(monkeypatch):
    _clear(monkeypatch, NVIDIA_KEYS)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    monkeypatch.setenv("EVAL_NVIDIA_TEMPERATURE", "1.0")
    judge_mod._MODEL_CACHE.clear()

    model = judge_mod._build_model(JudgeTarget("nvidia", "poolside/laguna-xs-2.1"))

    assert model.temperature == 1.0
    judge_mod._MODEL_CACHE.clear()


def test_preflight_rejects_explicit_nvidia_without_key(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.delenv("EVAL_JUDGE_CHAIN", raising=False)
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "nvidia")

    with pytest.raises(RuntimeError, match="NVIDIA_API_KEY"):
        judge_preflight()


def test_preflight_accepts_nvidia_with_key(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.delenv("EVAL_JUDGE_CHAIN", raising=False)
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "nvidia")
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")

    # Key resolution only; the connectivity probe is covered by test_eval_probe.
    judge_preflight(probe=False)  # must not raise


def test_preflight_rejects_explicit_google_without_key(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.delenv("EVAL_JUDGE_CHAIN", raising=False)
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "google")

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        judge_preflight()


def test_preflight_accepts_openai_compatible_without_key(monkeypatch):
    _clear(monkeypatch, GOOGLE_KEYS + NVIDIA_KEYS)
    monkeypatch.setenv(
        "EVAL_JUDGE_CHAIN", "openai-compatible:http://localhost:11434/v1"
    )

    judge_preflight(probe=False)  # must not raise


def test_openai_status_code_is_classified_for_fallback():
    class APIError(Exception):
        status_code = 429

    assert judge_mod._reason(APIError("Error code: 429 - rate limit")) == "rate_limit"


@pytest.mark.parametrize(
    "status, expected",
    [(503, "unavailable"), (502, "unavailable"), (404, "invalid_model")],
)
def test_openai_status_codes_map_to_fallback_kinds(status, expected):
    error = type("APIError", (Exception,), {"status_code": status})("boom")
    assert judge_mod._reason(error) == expected
