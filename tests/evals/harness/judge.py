"""LLM-judge configuration with a sticky fallback chain.

The judge is deliberately separate from the agent under test. Two providers
are supported out of the box: NVIDIA NIM (OpenAI-compatible, large context;
primary when ``NVIDIA_API_KEY`` is set) and Google Gemini. Authentication
errors are fatal so a bad key is visible instead of silently scoring another
model.

NVIDIA is reached through the OpenAI Chat Completions API, so ``LocalModel``
is used with its ``extra_body`` passthrough (``chat_template_kwargs`` turns
thinking off for reasoning-capable models such as ``poolside/laguna-xs-2.1``).

This is a DeepEval-compatible model: it implements ``DeepEvalBaseLLM`` and
delegates ``generate`` / ``a_generate`` (with schema) to the active target,
preserving each target's ``(output, cost)`` return shape. Authentication errors
are fatal so a bad key is visible instead of silently scoring another model.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from dataclasses import dataclass
from typing import Any, Optional

from deepeval.models import DeepEvalBaseLLM

from . import optimize
from .serving import (
    FALLBACK_KINDS,
    RETRYABLE_KINDS,
    classify_error,
    google_api_key,
)
from . import probe as probe_module
from .probe import probe_target, split_chain_spec
from .tui import note as tui_note

JUDGE_PREFIX = "[eval-judge]"
RETRY_PREFIX = "[eval-judge-retry]"
_LOGGED_CHAINS: set[str] = set()

DEFAULT_JUDGE_CHAIN = (
    "google:gemini-3.1-flash-lite",
)
DEFAULT_OLLAMA_JUDGE = "nemotron-3.5-bolt:e4b-64k"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_GOOGLE_JUDGE = "gemini-3.1-flash-lite"
DEFAULT_NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_NVIDIA_JUDGE = "poolside/laguna-xs-2.1"


def _log(message: str) -> None:
    if tui_note(message):
        # A live eval UI owns the terminal and keeps its own log trail.
        return
    stream = getattr(sys, "__stdout__", None) or sys.stdout
    try:
        # Prefer the controlling terminal so retries are visible under pytest.
        with open("/dev/tty", "w", encoding="utf-8") as fh:
            print(message, file=fh, flush=True)
    except OSError:
        pass
    try:
        print(message, file=stream, flush=True)
    except Exception:  # pragma: no cover
        pass


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def nvidia_api_key() -> Optional[str]:
    """The NVIDIA NIM key, under the name the user already exports."""
    for name in ("EVAL_NVIDIA_API_KEY", "NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"):
        value = _env(name)
        if value:
            return value
    return None


def _normalize_openai_base(url: str) -> str:
    """Strip trailing slashes and ``/chat/completions`` so OpenAI clients don't double it."""
    cleaned = (url or "").strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        cleaned = cleaned[: -len("/chat/completions")].rstrip("/")
    return cleaned


def nvidia_base_url() -> str:
    return _normalize_openai_base(_env("EVAL_NVIDIA_BASE_URL", DEFAULT_NVIDIA_BASE_URL))


def nvidia_model() -> str:
    return _env("EVAL_NVIDIA_MODEL", DEFAULT_NVIDIA_JUDGE)


@dataclass(frozen=True)
class JudgeTarget:
    provider: str
    model: str
    base_url: str = ""

    @property
    def label(self) -> str:
        return f"{self.provider}/{self.model}"


def _parse_chain(raw: str) -> list[JudgeTarget]:
    """``provider:model[@base_url]`` list, comma separated.

    The optional ``@base_url`` lets one chain mix endpoints (e.g. a local
    llama.cpp judge plus a hosted Gemini judge) without env juggling.
    """
    targets: list[JudgeTarget] = []
    for item in raw.split(","):
        provider, model, base_url = split_chain_spec(item)
        if not provider and not model:
            continue
        if not model:
            provider, model = "ollama", provider
        if provider in {"gemini", "google-ai-studio", "aistudio"}:
            provider = "google"
        if provider in {"nim", "nvidia-nim", "nvidia_nim", "nvidia-ai"}:
            provider = "nvidia"
        targets.append(JudgeTarget(provider, model, base_url))
    return targets


def target_base_url(target: JudgeTarget) -> str:
    """The endpoint the judge client will actually call for ``target``."""
    if target.base_url:
        return _normalize_openai_base(target.base_url)
    if target.provider == "nvidia":
        return nvidia_base_url()
    if target.provider in {"ollama", "local", "openai-compatible", "openai_compatible"}:
        return _normalize_openai_base(_env("EVAL_JUDGE_BASE_URL", DEFAULT_OLLAMA_BASE_URL))
    return ""


def judge_chain() -> list[JudgeTarget]:
    """Resolve the effective judge chain from the environment.

    Precedence:
      1. ``EVAL_JUDGE_CHAIN`` (explicit ``provider:model`` list).
      2. ``EVAL_JUDGE_PROVIDER=google|gemini|ollama|local`` -> one judge.
      3. Default Ollama chain (with Google targets filtered out if no key).
    """
    explicit = _env("EVAL_JUDGE_CHAIN")
    if explicit:
        return _parse_chain(explicit)

    provider = _env("EVAL_JUDGE_PROVIDER").lower()
    if provider in {"google", "gemini", "google-ai-studio", "google_ai_studio", "aistudio"}:
        model = _env("EVAL_JUDGE_MODEL", DEFAULT_GOOGLE_JUDGE)
        return [JudgeTarget("google", model)]
    if provider in {"ollama", "local", "openai-compatible", "openai_compatible"}:
        model = _env("EVAL_JUDGE_MODEL", DEFAULT_OLLAMA_JUDGE)
        base_url = _env("EVAL_JUDGE_BASE_URL", DEFAULT_OLLAMA_BASE_URL)
        return [JudgeTarget("ollama" if provider == "ollama" else "local", model, base_url)]
    if provider in {"nvidia", "nim", "nvidia-nim", "nvidia_nim", "nvidia-ai"}:
        return [JudgeTarget("nvidia", _env("EVAL_JUDGE_MODEL", nvidia_model()))]

    # Default: NVIDIA first when its key is present (the large-context judge
    # used for long agent traces), then Gemini when that key is present too.
    targets: list[JudgeTarget] = []
    if nvidia_api_key():
        targets.append(JudgeTarget("nvidia", nvidia_model()))
    if google_api_key():
        targets.extend(_parse_chain(",".join(DEFAULT_JUDGE_CHAIN)))
    if targets:
        return targets

    raise RuntimeError(
        "No judge API key. Set NVIDIA_API_KEY (recommended for large traces) or "
        "EVAL_GOOGLE_API_KEY / GEMINI_API_KEY / GOOGLE_API_KEY, or pass "
        "--judge-api-key, or use EVAL_JUDGE_PROVIDER=ollama."
    )


def describe_judge_chain() -> str:
    return " -> ".join(t.label for t in judge_chain())


def judge_settings() -> dict[str, Any]:
    """Effective judge configuration for reports."""
    return {
        "chain": [t.label for t in judge_chain()],
        "google_key_present": bool(google_api_key()),
        "nvidia_key_present": bool(nvidia_api_key()),
        "nvidia_base_url": nvidia_base_url(),
    }


def probe_judge_targets() -> List["probe_module.ProbeResult"]:
    """Probe every judge target in the effective chain with one token each."""
    targets = judge_chain()
    return [
        probe_target(
            target.provider,
            target.model,
            base_url=target_base_url(target),
            api_key=nvidia_api_key() if target.provider == "nvidia" else None,
            label=target.label,
        )
        for target in targets
    ]


def judge_preflight(probe: bool = True) -> None:
    """Fail before a run when the selected judge chain has no credentials.

    ``judge_chain()`` can intentionally describe a provider via
    ``EVAL_JUDGE_PROVIDER`` / ``EVAL_JUDGE_CHAIN`` even when its key is absent.
    Without this check the SUT completes every case and then every metric
    returns ``null`` with the same ``RuntimeError``. Raise immediately instead.

    When ``probe`` is on (``EVAL_JUDGE_PROBE=0`` disables it) every target is
    additionally called with one token: a model that is listed but unroutable
    (a 404 from the gateway) then fails in seconds instead of after the run.
    """
    targets = judge_chain()
    problems: list[str] = []
    for target in targets:
        if target.provider == "nvidia" and not nvidia_api_key():
            problems.append(
                f"{target.label}: set NVIDIA_API_KEY in .env (the harness loads it) "
                "or pass --judge-api-key <key> with --judge-provider nvidia"
            )
        elif target.provider == "google" and not google_api_key():
            problems.append(
                f"{target.label}: set GEMINI_API_KEY / GOOGLE_API_KEY in .env "
                "or pass --judge-api-key <key>"
            )
        elif target.provider not in {
            "nvidia",
            "google",
            "ollama",
            "local",
            "openai-compatible",
            "openai_compatible",
        }:
            problems.append(
                f"{target.label}: unsupported judge provider {target.provider!r}"
            )
    if problems:
        raise RuntimeError(
            "judge preflight failed (no model was called):\n  - "
            + "\n  - ".join(problems)
        )

    if not probe or _env_flag("EVAL_JUDGE_PROBE", True) is False:
        return
    results = [
        probe_target(
            target.provider,
            target.model,
            base_url=target_base_url(target),
            api_key=nvidia_api_key() if target.provider == "nvidia" else None,
            label=target.label,
        )
        for target in targets
    ]
    for result in results:
        if result.ok:
            _log(f"[eval-judge] probe {result.render()}")
        else:
            _log(f"[eval-judge] probe {result.render()}")
    if results and not any(result.ok for result in results):
        raise RuntimeError(
            "judge preflight failed - no judge target answers (nothing was scored):\n  - "
            + "\n  - ".join(result.render() for result in results)
        )


# Underlying DeepEval model objects are expensive-ish to build; cache them by
# target so a fresh per-case judge wrapper reuses the same clients.
_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}


def _build_model(target: JudgeTarget) -> Any:
    key = (target.provider, target.model, target.base_url)
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]

    if target.provider == "google":
        from deepeval.models import GeminiModel

        api_key = google_api_key()
        if not api_key:
            raise RuntimeError("Google judge target requires GEMINI_API_KEY / GOOGLE_API_KEY")
        model = GeminiModel(model=target.model, api_key=api_key, temperature=0.0)
    elif target.provider == "ollama":
        from deepeval.models import OllamaModel

        model = OllamaModel(
            model=target.model,
            base_url=target.base_url or DEFAULT_OLLAMA_BASE_URL,
            temperature=0.0,
        )
    elif target.provider == "nvidia":
        from deepeval.models import LocalModel

        api_key = nvidia_api_key()
        if not api_key:
            raise RuntimeError(
                "NVIDIA judge target requires NVIDIA_API_KEY / EVAL_NVIDIA_API_KEY"
            )
        try:
            max_tokens = int(_env("EVAL_NVIDIA_MAX_TOKENS", "4096"))
        except ValueError:
            max_tokens = 4096
        try:
            top_p = float(_env("EVAL_NVIDIA_TOP_P", "0.7"))
        except ValueError:
            top_p = 0.7
        try:
            # A judge must be deterministic: sample at temperature 0 unless
            # the caller explicitly overrides it.
            temperature = float(_env("EVAL_NVIDIA_TEMPERATURE", "0.0"))
        except ValueError:
            temperature = 0.0
        model = LocalModel(
            model=target.model,
            base_url=_normalize_openai_base(target.base_url) or nvidia_base_url(),
            api_key=api_key,
            temperature=temperature,
            generation_kwargs={
                "max_tokens": max_tokens,
                "top_p": top_p,
                # Matches the documented NVIDIA call: disable the model's
                # thinking channel so the response is the judge's JSON only.
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": _env_flag(
                            "EVAL_NVIDIA_ENABLE_THINKING", False
                        ),
                    }
                },
            },
        )
    elif target.provider in {"local", "openai-compatible", "openai_compatible"}:
        from deepeval.models import LocalModel

        model = LocalModel(
            model=target.model,
            base_url=(
                _normalize_openai_base(target.base_url)
                or _normalize_openai_base(_env("EVAL_JUDGE_BASE_URL", DEFAULT_OLLAMA_BASE_URL))
            ),
            api_key=_env("EVAL_JUDGE_API_KEY", "local"),
            temperature=0.0,
        )
    else:
        raise RuntimeError(f"unsupported judge provider {target.provider!r}")

    _MODEL_CACHE[key] = model
    return model


def _reason(exc: BaseException) -> str:
    # ``openai`` raises APIStatusError with ``status_code``; other providers
    # may use ``status`` or a numeric ``code``. Fall back to text matching.
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    if not isinstance(status, int):
        code = getattr(exc, "code", None)
        if isinstance(code, int):
            status = code
        elif isinstance(code, str) and code.isdigit():
            status = int(code)
        else:
            status = None
    return classify_error(status, str(exc))


class FallbackJudgeModel(DeepEvalBaseLLM):
    """A DeepEval judge that walks a sticky fallback chain on retryable errors."""

    def __init__(self, targets: Optional[list[JudgeTarget]] = None):
        self.targets = list(targets) if targets else judge_chain()
        if not self.targets:
            raise RuntimeError("empty judge chain")
        self.index = 0
        self.switches: list[dict[str, str]] = []
        label = " -> ".join(t.label for t in self.targets)
        if label not in _LOGGED_CHAINS:
            _LOGGED_CHAINS.add(label)
            _log(f"{JUDGE_PREFIX} chain: {label}")

    _RETRY_DELAYS = (3.0, 5.0, 7.0, 10.0)

    @property
    def max_retries(self) -> int:
        # Optimized runs keep one retry layer (DeepEval's is capped separately)
        # so a rate-limit storm cannot turn one logical call into dozens of
        # full-trace requests. Default behaviour is unchanged when the flag is
        # off; an explicit EVAL_JUDGE_RETRIES always wins.
        default = "3" if optimize.optimizations_enabled() else "20"
        try:
            return max(0, int(_env("EVAL_JUDGE_RETRIES", default)))
        except ValueError:
            return 3 if optimize.optimizations_enabled() else 20

    @property
    def retry_delay(self) -> float:
        # Kept for backward compat; the rolling schedule below is authoritative.
        return self._RETRY_DELAYS[0]

    def _retry_delay_for_attempt(self, attempt: int) -> float:
        if attempt < len(self._RETRY_DELAYS):
            return self._RETRY_DELAYS[attempt]
        return self._RETRY_DELAYS[-1]

    def _should_retry_same(self, exc: BaseException, attempt: int) -> bool:
        if attempt >= self.max_retries:
            return False
        if _reason(exc) not in RETRYABLE_KINDS:
            return False
        # With another target available, a rate limit should move on instead.
        return not (_reason(exc) == "rate_limit" and self.index < len(self.targets) - 1)

    def _retry_delay_for(self, exc: BaseException, attempt: int) -> float:
        reason = _reason(exc) or "unavailable"
        delay = self._retry_delay_for_attempt(attempt)
        detail = " ".join(str(exc or "").split())[:200]
        _log(
            f"{RETRY_PREFIX} {reason} on {self.targets[self.index].label}: {detail} "
            f"-> retry {attempt + 1}/{self.max_retries} in {delay:.0f}s"
        )
        return delay

    # -- DeepEvalBaseLLM interface ------------------------------------------
    def load_model(self, *args, **kwargs) -> "FallbackJudgeModel":
        return self

    def get_model_name(self) -> str:
        return self.targets[self.index].label

    @property
    def supports_structured_outputs(self) -> bool:
        try:
            return bool(getattr(self._active(), "supports_structured_outputs", True))
        except Exception:
            return True

    def _active(self) -> Any:
        return _build_model(self.targets[self.index])

    def _advance(self, exc: BaseException) -> bool:
        """Move to the next target on a retryable error; return True if moved."""
        reason = _reason(exc)
        if reason in FALLBACK_KINDS and self.index < len(self.targets) - 1:
            previous = self.targets[self.index].label
            self.index += 1
            nxt = self.targets[self.index].label
            self.switches.append({"from": previous, "to": nxt, "reason": reason, "detail": str(exc)[:300]})
            _log(f"{JUDGE_PREFIX} {reason} on {previous}: {str(exc)[:160]} -> switching to {nxt}")
            return True
        return False

    def generate(self, prompt: str, schema: Any = None, **kwargs):
        attempt = 0
        estimate = optimize.budget().estimate(prompt)
        while True:
            optimize.budget().acquire(estimate)
            try:
                return self._active().generate_with_schema(prompt, schema=schema, **kwargs)
            except Exception as exc:
                if self._should_retry_same(exc, attempt):
                    delay = self._retry_delay_for(exc, attempt)
                    if delay > 0:
                        time.sleep(delay)
                    attempt += 1
                    continue
                if self._advance(exc):
                    attempt = 0
                    continue
                raise

    async def a_generate(self, prompt: str, schema: Any = None, **kwargs):
        attempt = 0
        estimate = optimize.budget().estimate(prompt)
        while True:
            await optimize.budget().aacquire(estimate)
            try:
                return await self._active().a_generate_with_schema(prompt, schema=schema, **kwargs)
            except Exception as exc:
                if self._should_retry_same(exc, attempt):
                    delay = self._retry_delay_for(exc, attempt)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    attempt += 1
                    continue
                if self._advance(exc):
                    attempt = 0
                    continue
                raise


def judge() -> FallbackJudgeModel:
    """Build a fresh judge per call so fallback stickiness is per test case."""
    return FallbackJudgeModel()
