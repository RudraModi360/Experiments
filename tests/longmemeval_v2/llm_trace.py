"""Trace every LLM HTTP request the agent makes, with status, latency and ETA.

The agent's OpenAI-compatible adapter funnels all traffic — chat turns *and* the
compaction summarizer — through ``requests.Session.request``. Wrapping that one
method therefore captures 100% of the model calls for the run, without touching
``context_agent``.

Each call is logged to the console and appended to ``llm_calls.jsonl`` in the
run directory, so a run can be audited afterwards: what was called, when, how
long it took, what came back, and how much work was still outstanding.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from . import ratelimit
from .log import STATS, RESET, YELLOW, log, preview, status_mark


class LLMTracer:
    """Wrap ``agent.llm._session.request`` and record every outbound call."""

    def __init__(self, agent: Any, audit_path: Optional[str] = None,
                 kind: str = "agent") -> None:
        self.agent_label = kind
        self.n = 0
        self.audit_path = Path(audit_path) if audit_path else None
        self._lock = threading.Lock()
        self._lines: list[str] = []
        session = getattr(getattr(agent, "llm", None), "_session", None)
        self.session = session
        self._original = None
        if session is not None and hasattr(session, "request"):
            self._original = session.request
            session.request = self._traced  # type: ignore[method-assign]

    # ------------------------------------------------------------------ helpers
    def close(self) -> None:
        if self._original is not None and self.session is not None:
            self.session.request = self._original  # type: ignore[method-assign]
        if self.audit_path is not None and self._lines:
            try:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.audit_path, "a", encoding="utf-8") as handle:
                    handle.write("".join(self._lines))
            except OSError:
                pass
            self._lines = []

    def _record(self, row: Dict[str, Any]) -> None:
        if self.audit_path is None:
            return
        with self._lock:
            self._lines.append(json.dumps(row, ensure_ascii=False) + "\n")
            if len(self._lines) >= 200:
                self._flush_locked()

    def _flush_locked(self) -> None:
        if not self._lines or self.audit_path is None:
            return
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.audit_path, "a", encoding="utf-8") as handle:
                handle.write("".join(self._lines))
        except OSError:
            pass
        self._lines = []

    # ------------------------------------------------------------------ the hook
    def _traced(self, method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            self.n += 1
            number = self.n
        waited = ratelimit.acquire()
        if waited > 0:
            STATS.throttle(waited)
        short_url = str(url).split("/v1/")[-1].split("?")[0]
        body = kwargs.get("json") or {}
        model = str(body.get("model") or "")
        # ``stream`` is a transport flag, not part of the payload.
        streaming = bool(kwargs.get("stream"))
        prompt_chars = sum(len(str(m.get("content") or "")) for m in body.get("messages") or [])
        started = time.monotonic()
        status = 0
        try:
            response = self._original(method, url, *args, **kwargs)
            status = int(getattr(response, "status_code", 0) or 0)
            usage = self._usage(response)
            elapsed = time.monotonic() - started
            STATS.call("chat" if not streaming else "chat_stream", elapsed, status,
                       prompt_tokens=usage.get("prompt_tokens", 0),
                       completion_tokens=usage.get("completion_tokens", 0))
            eta = STATS.eta_seconds()
            eta_text = f" | ETA {eta:.0f}s left" if eta is not None else ""
            log("llm", f"{self.agent_label} #{number:04d} {status_mark(status)} "
                       f"{method} {short_url} model={model or '?'} "
                       f"prompt~{prompt_chars}c out~{usage.get('completion_tokens', '?')}tok "
                       f"{elapsed:.2f}s | {STATS.status_line().split(' | unit=')[0]}{eta_text}")
            return response
        except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
            elapsed = time.monotonic() - started
            STATS.call("error", elapsed, 0)
            log("llm", f"{self.agent_label} #{number:04d} {YELLOW}ERR {type(exc).__name__}{RESET} "
                       f"{method} {short_url} {elapsed:.2f}s: {preview(exc, 200)}")
            raise
        finally:
            self._record({
                "n": number, "kind": self.agent_label, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "model": model, "url": short_url, "stream": streaming,
                "status": status, "seconds": round(time.monotonic() - started, 3),
                "waited_for_rpm": round(waited, 3),
                "prompt_chars": prompt_chars,
                "tools": len(body.get("tools") or []),
                "messages": len(body.get("messages") or []),
            })

    @staticmethod
    def _usage(response: Any) -> Dict[str, Any]:
        """Read ``usage`` without consuming the body the caller still needs.

        ``Response.json()`` caches the decoded payload, so a non-streaming
        response can be inspected safely; a streaming one cannot and is skipped.
        """
        try:
            if bool(getattr(response, "stream", False)):
                return {}
            data = response.json()
            return dict(data.get("usage") or {})
        except Exception:  # noqa: BLE001 - usage is diagnostic only
            return {}


def install(agent: Any, audit_path: Optional[str] = None, kind: str = "agent") -> LLMTracer:
    """Attach a tracer to one agent instance and return it."""
    return LLMTracer(agent, audit_path=audit_path, kind=kind)


def env_llm_key(env: str = "NVIDIA_API_KEY") -> str:
    return os.getenv(env) or "EMPTY"