"""NVIDIA NIM serving auth and two-model chains.

The failure this pins: a run pointed at integrate.api.nvidia.com with no
--serving-api-key fell back to the literal key `"openai"`, so every case got
HTTP 401 "Invalid JWT serialization: Missing dot delimiter(s)" and was skipped
as infra. The judge worked in the same run because it reads NVIDIA_API_KEY
from .env - a classic split-key configuration.

Run with plain ``pytest tests/test_nim_serving_auth.py``. No network needed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from context_agent.config import Config                             # noqa: E402
from context_agent.llm.errors import LLMError                        # noqa: E402
from tests.evals.harness import serving                              # noqa: E402

NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MOCK_KEY = "nvapi-test-key"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("EVAL_OPENAI_API_KEY", "EVAL_SERVING_API_KEY", "AGENT_API_KEY",
                 "EVAL_NVIDIA_API_KEY", "NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY",
                 "EVAL_OPENAI_BASE_URL", "EVAL_SERVING_BASE_URL", "EVAL_OPENAI_MODEL",
                 "EVAL_SERVING_CHAIN",
                 # tests/evals/conftest.py defaults this to "1" when it is
                 # imported (which happens on any run that collects tests/evals/),
                 # and EVAL_SERVING_DISABLE makes serving_preflight() return
                 # without checking anything. Delete it so the preflight tests
                 # below actually test preflight instead of passing vacuously.
                 "EVAL_SERVING_DISABLE"):
        monkeypatch.delenv(name, raising=False)


# ------------------------------------------------------------------- key lookup
def test_nim_url_uses_the_nvidia_key(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", MOCK_KEY)
    assert serving.resolve_openai_api_key(NIM_URL) == MOCK_KEY


def test_explicit_serving_key_wins_over_nvidia(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-judge")
    monkeypatch.setenv("EVAL_OPENAI_API_KEY", "nvapi-sut")
    assert serving.resolve_openai_api_key(NIM_URL) == "nvapi-sut"


def test_nim_without_any_key_fails_loudly():
    with pytest.raises(LLMError) as exc:
        serving.resolve_openai_api_key(NIM_URL)
    msg = str(exc.value)
    assert "NVIDIA_API_KEY" in msg
    assert "Refusing to send a dummy key" not in msg  # NVIDIA-specific message


def test_remote_generic_endpoint_without_key_fails_loudly():
    with pytest.raises(LLMError) as exc:
        serving.resolve_openai_api_key("https://api.example.com/v1")
    assert "EVAL_OPENAI_API_KEY" in str(exc.value)


def test_local_endpoint_still_allows_the_dummy_key():
    assert serving.resolve_openai_api_key("http://127.0.0.1:8000/v1") == "openai"
    assert serving.resolve_openai_api_key("http://localhost:8080/v1") == "openai"


def test_url_detection():
    assert serving.is_nvidia_url(NIM_URL)
    assert serving.is_nvidia_url("https://integrate.api.nvidia.com/v1")
    assert not serving.is_nvidia_url("https://api.openai.com/v1")
    assert not serving.is_nvidia_url("http://127.0.0.1:8000/v1")


# --------------------------------------------------------------- two-model chain
def test_two_models_produce_two_targets(monkeypatch):
    monkeypatch.setenv("EVAL_OPENAI_BASE_URL", NIM_URL)
    monkeypatch.setenv("NVIDIA_API_KEY", MOCK_KEY)
    monkeypatch.setenv("EVAL_OPENAI_MODEL", "thinkingmachines/inkling-2-small,poolside/laguna-xs-2.1")
    targets = serving.build_serving_targets(Config())
    assert [t.model for t in targets] == [
        "thinkingmachines/inkling-2-small", "poolside/laguna-xs-2.1"
    ]
    assert all(t.llm.api_key if hasattr(t.llm, "api_key") else True for t in targets)


def test_chain_spec_keeps_explicit_provider_pairs(monkeypatch):
    monkeypatch.setenv("EVAL_SERVING_CHAIN", "openai:model-a,openai:model-b")
    assert serving._chain_specs() == [("openai", "model-a", ""), ("openai", "model-b", "")]


def test_default_is_a_single_target(monkeypatch):
    monkeypatch.setenv("EVAL_OPENAI_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("EVAL_OPENAI_MODEL", "local-model")
    targets = serving.build_serving_targets(Config())
    assert len(targets) == 1 and targets[0].model == "local-model"


# --------------------------------------------------------------------- preflight
def test_preflight_catches_missing_nim_key(monkeypatch):
    monkeypatch.setenv("EVAL_OPENAI_BASE_URL", NIM_URL)
    monkeypatch.setenv("EVAL_OPENAI_MODEL", "thinkingmachines/inkling-2-small")
    with pytest.raises(LLMError, match="NVIDIA_API_KEY"):
        serving.serving_preflight()


def test_preflight_is_not_disabled_by_the_evals_conftest(monkeypatch):
    """Guard the isolation leak that broke the tests around it.

    ``tests/evals/conftest.py`` defaults EVAL_SERVING_DISABLE=1, and
    ``serving_preflight()`` returns immediately when it is set. Any run that
    collects both ``tests/evals/`` and this file therefore made the preflight
    tests pass vacuously. If this guard ever fails, the fixture above needs the
    variable added back.
    """
    monkeypatch.setenv("EVAL_OPENAI_BASE_URL", NIM_URL)
    monkeypatch.setenv("EVAL_OPENAI_MODEL", "thinkingmachines/inkling-2-small")
    assert os.environ.get("EVAL_SERVING_DISABLE") is None
    with pytest.raises(LLMError, match="NVIDIA_API_KEY"):
        serving.serving_preflight()


def test_preflight_passes_with_nvidia_key(monkeypatch):
    monkeypatch.setenv("EVAL_OPENAI_BASE_URL", NIM_URL)
    monkeypatch.setenv("EVAL_OPENAI_MODEL", "model-a,model-b")
    monkeypatch.setenv("NVIDIA_API_KEY", MOCK_KEY)
    # Key resolution only: the connectivity probe is covered by
    # tests/test_eval_probe.py so this test stays offline.
    serving.serving_preflight(probe=False)


def test_preflight_skipped_when_serving_disabled(monkeypatch):
    monkeypatch.setenv("EVAL_SERVING_DISABLE", "1")
    serving.serving_preflight()


def test_preflight_passes_for_a_local_endpoint(monkeypatch):
    monkeypatch.setenv("EVAL_OPENAI_BASE_URL", "http://127.0.0.1:8000/v1")
    serving.serving_preflight(probe=False)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))