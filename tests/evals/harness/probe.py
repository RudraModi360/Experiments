"""Connection probe for any serving or judge target.

A full eval run costs tens of minutes of model time; a typo in a model name, a
stale base URL or a newly-listed-but-unroutable model should cost seconds.
``probe_target`` sends one minimal request to the exact endpoint the harness
will use and classifies the failure, so ``evalctl probe`` and the run
preflights fail fast with an actionable message instead of skipping every case
forty minutes later.

Any provider / model / endpoint combination is supported: the probe speaks the
OpenAI-compatible ``chat/completions`` dialect (NVIDIA NIM, vLLM, Splash,
llama.cpp, Ollama's ``/v1``) plus Google's ``generateContent``. API keys are
never printed.
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

PROBE_MESSAGE = "ping"  # one token of content proves the route end to end

# Mirrors the harness defaults (serving.DEFAULT_OPENAI_BASE_URL and
# judge.DEFAULT_NVIDIA_BASE_URL) so an ad-hoc probe needs no extra flags.
DEFAULT_BASE_URLS = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "openai": "http://127.0.0.1:8000/v1",
    "ollama": "http://localhost:11434",
    "google": "",
}


def default_base_url(provider: str) -> str:
    return DEFAULT_BASE_URLS.get(_normalize_provider(provider), "")


@dataclass
class ProbeResult:
    label: str
    ok: bool
    http_status: Optional[int] = None
    latency_ms: int = 0
    reply: str = ""
    error: str = ""

    def render(self) -> str:
        if self.ok:
            first = " ".join(self.reply.split())[:60]
            return f"OK   {self.label} ({self.latency_ms}ms) reply={first!r}"
        status = f"HTTP {self.http_status}" if self.http_status else "no response"
        tail = f" - {self.error}" if self.error else ""
        return f"FAIL {self.label} ({self.latency_ms}ms) {status}{tail}"


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def probe_timeout() -> float:
    try:
        return float(_env("EVAL_PROBE_TIMEOUT", "15"))
    except ValueError:
        return 15.0


def _normalize_provider(provider: str) -> str:
    value = (provider or "").strip().lower()
    if value in {"nvidia", "nim", "nvidia-nim", "nvidia_nim", "nvidia-ai"}:
        return "nvidia"
    if value in {"google", "gemini", "google-ai-studio", "aistudio"}:
        return "google"
    if value in {"ollama"}:
        return "ollama"
    if value in {"openai", "openai-compatible", "openai_compatible", "local", "llama-cpp"}:
        return "openai"
    return value or "openai"


def _chat_completions_url(base_url: str) -> str:
    base = (base_url or "").rstrip("/")
    if not base:
        raise ValueError("no base URL for probe")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str],
               timeout: float) -> Tuple[int, str]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", "replace")


def _get_json(url: str, headers: Dict[str, str], timeout: float) -> Tuple[int, str]:
    request = urllib.request.Request(url, method="GET")
    for key, value in headers.items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", "replace")


def _ollama_probe(base_url: str, tag: str, timeout: float,
                  started: float) -> ProbeResult:
    """Ollama's native API: ``GET /api/tags`` proves the daemon is answering."""
    url = (base_url or "http://localhost:11434").rstrip("/") + "/api/tags"
    try:
        status, raw = _get_json(url, {}, timeout)
        models = len(json.loads(raw).get("models") or [])
        return ProbeResult(tag, 200 <= status < 300, http_status=status,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           reply=f"daemon up, {models} model(s) installed")
    except Exception as exc:  # noqa: BLE001 - every failure becomes a message
        return ProbeResult(tag, False,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           error=_classify(exc, timeout))


def _classify(exc: BaseException, timeout: float) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        status = exc.code
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # pragma: no cover - defensive
            pass
        if status in (401, 403):
            return f"auth rejected - check the API key{': ' + body if body else ''}"
        if status == 404:
            return ("model or route not found - check the model name and the base URL"
                    f"{': ' + body if body else ''}")
        if status == 400:
            return f"request rejected by the endpoint{': ' + body if body else ''}"
        if status == 429:
            return "rate limited - retry later or slow the run down"
        if 500 <= status < 600:
            return f"endpoint error{': ' + body if body else ''}"
        return f"unexpected status {status}{': ' + body if body else ''}"
    text = str(exc)
    low = text.lower()
    if isinstance(exc, socket.gaierror) or "name or service not known" in low or "nodename nor servname" in low:
        return "DNS failure - the host does not resolve (check the base URL)"
    if "connection refused" in low:
        return "connection refused - nothing is listening on that endpoint"
    if "timed out" in low or isinstance(exc, socket.timeout):
        return f"no answer within {timeout:.0f}s - endpoint unreachable or too slow"
    if "ssl" in low or "certificate" in low:
        return f"TLS error - {text}"
    return text[:200]


def _first_reply(raw: str) -> str:
    try:
        data = json.loads(raw)
    except ValueError:
        return raw[:60]
    if isinstance(data, dict):
        choices = data.get("choices") or []
        if choices:
            message = choices[0].get("message") or {}
            content = message.get("content")
            if isinstance(content, str):
                return content
            reasoning = message.get("reasoning") or message.get("reasoning_content")
            if isinstance(reasoning, str):
                return reasoning
        if isinstance(data.get("candidates"), list) and data["candidates"]:
            parts = (data["candidates"][0].get("content") or {}).get("parts") or []
            if parts and isinstance(parts[0].get("text"), str):
                return parts[0]["text"]
    return raw[:60]


def probe_target(provider: str, model: str, base_url: str = "",
                 api_key: Optional[str] = None, timeout: Optional[float] = None,
                 label: Optional[str] = None) -> ProbeResult:
    """Send one minimal request to ``provider/model`` at ``base_url``."""
    normalized = _normalize_provider(provider)
    seconds = probe_timeout() if timeout is None else float(timeout)
    tag = label or f"{normalized}/{model or '(no model)'}"
    started = time.monotonic()

    if normalized == "google":
        key = api_key or _env("EVAL_GOOGLE_API_KEY") or _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY")
        if not key:
            return ProbeResult(tag, False, error="no Google API key for the probe")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        payload = {"contents": [{"parts": [{"text": PROBE_MESSAGE}]}]}
        headers: Dict[str, str] = {}
    elif normalized == "ollama":
        return _ollama_probe(base_url, tag, seconds, started)
    else:
        # Ad-hoc probes without --api-key still honour the keys the harness
        # loads from the environment/.env, exactly like the run preflights.
        key = api_key or (
            _env("EVAL_OPENAI_API_KEY")
            or _env("EVAL_SERVING_API_KEY")
            or _env("AGENT_API_KEY")
            or _env("EVAL_NVIDIA_API_KEY")
            or _env("NVIDIA_API_KEY")
            or _env("NVIDIA_NIM_API_KEY")
        )
        base_url = base_url or default_base_url(normalized)
        url = _chat_completions_url(base_url)
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": PROBE_MESSAGE}],
            "max_tokens": 8,
            "temperature": 0,
        }
        headers = {"Authorization": f"Bearer {key}"} if key else {}

    try:
        status, raw = _post_json(url, payload, headers, seconds)
        return ProbeResult(tag, 200 <= status < 300, http_status=status,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           reply=_first_reply(raw))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:  # pragma: no cover - defensive
            body = ""
        return ProbeResult(tag, False, http_status=exc.code,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           error=_classify(exc, seconds))
    except Exception as exc:  # noqa: BLE001 - every failure becomes a message
        return ProbeResult(tag, False,
                           latency_ms=int((time.monotonic() - started) * 1000),
                           error=_classify(exc, seconds))


def split_chain_spec(spec: str) -> Tuple[str, str, str]:
    """Parse ``provider:model[@base_url]`` -> ``(provider, model, base_url)``.

    Accepts a bare ``model`` (provider defaults to empty, meaning
    "openai-compatible" to callers) and the legacy ``provider:model`` form.
    """
    item = (spec or "").strip()
    provider, _, model = item.partition(":")
    provider, model = provider.strip(), model.strip()
    base_url = ""
    if "@" in model:
        model, _, base_url = model.partition("@")
        model, base_url = model.strip(), base_url.strip()
    if not model:
        provider, model = "", provider
    return provider.lower(), model, base_url


def probe_many(targets: List[Tuple[str, str, str]], api_keys: Optional[Dict[str, str]] = None,
               timeout: Optional[float] = None) -> List[ProbeResult]:
    """Probe ``(provider, model, base_url)`` tuples; keys are optional per label."""
    keys = api_keys or {}
    return [probe_target(provider, model, base_url, api_key=keys.get(f"{provider}/{model}"),
                         timeout=timeout) for provider, model, base_url in targets]


def summarize(results: List[ProbeResult]) -> Tuple[bool, int]:
    ok = sum(1 for r in results if r.ok)
    return ok == len(results) and bool(results), ok