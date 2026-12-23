"""AgentRuntime: the single point where the web layer touches the agent.

Owns one ``IntelligentAgent`` (the agent keeps its own session/context state),
serialises turns behind a lock, converts the agent's tool-call hooks into
structured events for SSE, and persists web-side settings (provider/model/
endpoint/api-key) so they survive restarts.

Nothing here modifies the agent core: tool visibility is done by subclassing
``IntelligentAgent`` and overriding the same ``_tool_start``/``_tool_done``
hooks the CLI uses for its terminal headers.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import threading
import time
from collections import deque
from datetime import datetime
from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional

from ..agent import IntelligentAgent
from ..config import Config
from ..llm.errors import LLMError
from ..llm.provider import create_llm
from ..llm.streaming import ThinkFilter

_SETTINGS_FILE = "web_settings.json"
_RESULT_CLIP = 4000  # chars of a tool result kept for the UI
_PLAN_TOOLS = frozenset({"update_plan", "mark_milestone"})
_BLOCKED_PREFIX = "[loop-guard BLOCKED]"


def _pillow_available() -> bool:
    """True when *this server process* can import Pillow.

    The web server may run under a different interpreter than the dev venv;
    image attachments are only advertised/accepted when Pillow is importable
    here, otherwise the agent pipeline would crash mid-turn with an opaque
    "Internal error (RuntimeError): Pillow is required...".
    """
    import importlib.util

    try:
        return importlib.util.find_spec("PIL") is not None
    except (ImportError, ValueError):
        return False


def _clean_hint(args: Dict[str, Any]) -> str:
    """Normalize a tool call's step hint (matches tools/registry.py).

    Checks ``step_hint`` then ``step_type``, collapses whitespace and caps
    length. The result is mojibake-repaired by the caller where needed.
    """
    args = args or {}
    raw = args.get("step_hint") or args.get("step_type")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    return " ".join(raw.split())[:160]


class _TurnCancelled(Exception):
    """Raised internally when the user stops the active turn."""

# ---------------------------------------------------------------- mojibake repair
# Session data written by earlier (corrupted) tooling contains double- or
# triple-encoded UTF-8: real UTF-8 bytes were decoded as latin-1/cp1252 and
# re-encoded, so an em dash is stored as "C3 83 C2 A2 C2 80 C2 94" or deeper
# layers. Whole-string round trips fail when a single char is not encodable,
# so repair works on RUNS of suspicious chars: map each char back to a byte
# (latin-1, plus the cp1252 special table), decode as UTF-8, repeat until
# stable. Clean text is returned untouched.

import re as _re

# cp1252 chars that map to bytes 0x80-0x9F (latin-1 leaves those undefined)
_CP1252_SPECIAL = {
    0x20AC: 0x80, 0x201A: 0x82, 0x0192: 0x83, 0x201E: 0x84, 0x2026: 0x85,
    0x2020: 0x86, 0x2021: 0x87, 0x02C6: 0x88, 0x2030: 0x89, 0x0160: 0x8A,
    0x2039: 0x8B, 0x0152: 0x8C, 0x017D: 0x8E, 0x2018: 0x91, 0x2019: 0x92,
    0x201C: 0x93, 0x201D: 0x94, 0x2022: 0x95, 0x2013: 0x96, 0x2014: 0x97,
    0x02DC: 0x98, 0x2122: 0x99, 0x0161: 0x9A, 0x203A: 0x9B, 0x0153: 0x9C,
    0x017E: 0x9E, 0x0178: 0x9F,
}

# A suspicious run: a lead char (0xC2-0xF5, typical UTF-8 lead bytes after a
# latin-1 decode) followed by continuation-ish chars (C1 controls, latin-1
# range, cp1252 specials), or a bare run of C1 control chars.
_MOJI_RUN = _re.compile(
    "[\u00c2-\u00f5][\u0080-\u00bf\u2013\u2014\u2018-\u201f\u2020-\u2026"
    "\u20ac\u201a\u0192\u2021\u02c6\u2030\u0160\u2039\u0152\u017d\u2022"
    "\u2122\u0161\u203a\u0153\u017e\u0178\u00a0-\u00ff]*"
    "|[\u0080-\u009f]+"
)


def _run_to_bytes(run: str) -> Optional[bytes]:
    """Map a suspicious run back to the bytes it represents, or None."""
    out = bytearray()
    for ch in run:
        cp = ord(ch)
        if cp <= 0xFF:
            out.append(cp)
        elif cp in _CP1252_SPECIAL:
            out.append(_CP1252_SPECIAL[cp])
        else:
            return None
    return bytes(out)


# Matches any leftover mojibake signature: C1 controls or a 0xC2-0xF5 lead
# followed by continuation-ish chars. Legitimate chat text never contains these.
_MOJI_RESIDUAL = _re.compile(
    "[\u0080-\u009f]|[\u00c2-\u00f5][\u0080-\u00bf\u2013\u2014\u2018-\u201f"
    "\u2020-\u2026\u20ac\u201a\u0192\u2021\u02c6\u2030\u0160\u2039\u0152"
    "\u017d\u2022\u2122\u0161\u203a\u0153\u017e\u0178]"
)


def _fix_run(run: str) -> str:
    """Repair one suspicious run.

    Returns the repaired text, or "" when the run is an unrecoverable
    fragment (continuation bytes lost during the original corruption, e.g.
    a truncated 3-byte UTF-8 sequence) -- dropping it keeps the UI free of
    unreadable characters.
    """
    cur = run
    for _ in range(4):  # at most 4 corruption layers
        raw = _run_to_bytes(cur)
        if raw is None:
            break
        try:
            fixed = raw.decode("utf-8")
        except UnicodeDecodeError:
            break
        if fixed == cur:
            break
        cur = fixed
    # Drop C1 control chars that survive (never legitimate in chat text).
    cur = cur.translate({c: None for c in range(0x80, 0xA0)})
    if _MOJI_RESIDUAL.search(cur):
        return ""  # unrecoverable fragment -- drop it
    return cur


def fix_mojibake(text: Any) -> Any:
    """Repair double/multi-encoded UTF-8 runs in a string (clean text untouched)."""
    if not isinstance(text, str) or not text:
        return text
    if not _MOJI_RUN.search(text):
        return text
    return _MOJI_RUN.sub(lambda m: _fix_run(m.group(0)), text)


# Trailing chars that could be the start of a mojibake sequence split across
# streaming chunks; the token path holds these back until more text arrives.
_MOJI_TAIL = _re.compile(
    "[\u0080-\u00f5\u2013\u2014\u2018-\u201f\u2020-\u2026\u20ac\u201a\u0192"
    "\u2021\u02c6\u2030\u0160\u2039\u0152\u017d\u2022\u2122\u0161\u203a"
    "\u0153\u017e\u0178]+$"
)


def _split_holdback(text: str) -> "tuple[str, str]":
    """Split into (safe-to-emit, held-back-suspicious-tail).

    The safe prefix (everything before the maximal trailing suspicious run) is
    mojibake-repaired now; the trailing run is held back because it may be an
    incomplete sequence split across streaming chunks. Because the held run is
    the *maximal* trailing suspicious run, the safe prefix always ends on a
    non-suspicious char, so no sequence is ever split across the boundary.
    """
    m = _MOJI_TAIL.search(text)
    if not m:
        return fix_mojibake(text), ""
    return fix_mojibake(text[: m.start()]), text[m.start():]

def _fix_obj(obj: Any) -> Any:
    """Apply fix_mojibake recursively across dicts/lists/strings."""
    if isinstance(obj, str):
        return fix_mojibake(obj)
    if isinstance(obj, dict):
        return {k: _fix_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_fix_obj(v) for v in obj]
    return obj


class WebAgent(IntelligentAgent):
    """Agent that emits structured activity events instead of terminal headers.

    Event stream (consumed by the SSE endpoint):
      step_start / step_end          one pair per model step (agent loop iteration)
      tool_start / tool_end          per tool call, carrying its step + a FIFO id
      reasoning                      streamed thinking deltas
      plan                           milestone snapshot after update_plan/mark_milestone
    """

    def __init__(self, cfg: Config, on_event: Callable[[Dict[str, Any]], None],
                 llm: Any = None, resume: Optional[str] = None,
                 cancel_event: Optional[threading.Event] = None):
        self._web_events = on_event
        self._cancel_event = cancel_event
        self._web_tool_seq = 0
        # FIFO of started-but-not-finished tool ids. Parallel batches start all
        # calls first and finalize results in arbitrary order, so the id must be
        # matched oldest-first, not "the last one started".
        self._pending_tool_ids: "deque[int]" = deque()
        self._tool_started_at: Dict[int, float] = {}
        # The base class prints headers to stdout when show_tools is on; the web
        # layer renders them itself, so silence the terminal path.
        cfg.show_tools = False
        super().__init__(cfg, llm=llm, resume=resume)

    def _emit(self, event: Dict[str, Any]) -> None:
        try:
            # Repair double/multi-encoded UTF-8 from stored data or the model
            # before it reaches the UI (no-op for clean text).
            self._web_events(_fix_obj(event))
        except Exception:
            pass  # a dead SSE consumer must never break the agent loop

    # -- cancellation ---------------------------------------------------------
    def _check_cancel(self) -> None:
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise _TurnCancelled()

    # -- step boundaries ----------------------------------------------------
    def _chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
              num_predict: Optional[int] = None, reasoning: Optional[str] = None) -> Any:
        self._check_cancel()
        # _chat runs exactly once per model step; state.step is already bumped.
        step = int(getattr(self.state, "step", 0) or 0)
        self._emit({"type": "step_start", "step": step})
        try:
            reply = super()._chat(messages, tools, num_predict=num_predict,
                                  reasoning=reasoning)
            used = getattr(self, "_last_chat_llm", None)
            if (used is not None and used is not self.llm
                    and not getattr(self, "_vision_note_shown", False)):
                # This turn's images are being answered by the separate
                # vision model; tell the user once instead of silently.
                self._vision_note_shown = True
                self._emit({"type": "note", "text":
                            "Image turn: routed to the vision model "
                            f"({getattr(getattr(used, 'cfg', None), 'model', '') or 'vision model'})."})
            return reply
        finally:
            self._emit({"type": "step_end", "step": step})

    # -- tool calls ----------------------------------------------------------
    def _tool_start(self, name: str, args: Dict[str, Any]) -> bool:
        self._check_cancel()
        self._web_tool_seq += 1
        tool_id = self._web_tool_seq
        self._pending_tool_ids.append(tool_id)
        self._tool_started_at[tool_id] = time.monotonic()
        self._emit({
            "type": "tool_start",
            "id": tool_id,
            "step": int(getattr(self.state, "step", 0) or 0),
            "name": name,
            "hint": fix_mojibake(_clean_hint(args)),
            "args": args or {},
        })
        return False  # never rewrite in place; the UI appends

    def _tool_done(self, name: str, status: str, note: str, text: str, rewrite: bool,
                   args: Optional[Dict[str, Any]] = None) -> None:
        body = (text or "").strip()
        if len(body) > _RESULT_CLIP:
            body = body[:_RESULT_CLIP] + f"\n... [{len(body) - _RESULT_CLIP} more chars clipped]"
        tool_id = self._pending_tool_ids.popleft() if self._pending_tool_ids else self._web_tool_seq
        self._emit({
            "type": "tool_end",
            "id": tool_id,
            "step": int(getattr(self.state, "step", 0) or 0),
            "name": name,
            "status": status,
            "note": note or "",
            "result": body,
            "duration": round(time.monotonic() - self._tool_started_at.pop(tool_id, time.monotonic()), 2),
        })
        if name in _PLAN_TOOLS:
            self._emit_plan()

    def _emit_plan(self) -> None:
        try:
            goal = getattr(self.state, "goal", {}) or {}
            milestones = []
            for m in (goal.get("milestones") or []):
                milestones.append({
                    "id": m.get("id", ""),
                    "text": m.get("text", ""),
                    "status": m.get("status", "pending"),
                    "evidence": m.get("evidence", ""),
                })
            self._emit({
                "type": "plan",
                "plan": getattr(self.state, "plan", "") or "",
                "milestones": milestones,
            })
        except Exception:
            pass


def _step_title(hints: List[str], commentary: str, items: List[Dict[str, Any]]) -> str:
    """Concise human-readable title for one subtask step."""
    for hint in hints:
        if hint:
            return hint
    if commentary:
        first = commentary.strip().splitlines()[0].strip()
        if first:
            return first[:120]
    # Fall back to a clean summary of the tool actions.
    names = [it.get("name") or "tool" for it in items]
    if not names:
        return "Thinking"
    if len(names) == 1:
        return f"Ran {names[0]}"
    uniq = sorted(set(names))
    if len(uniq) == 1:
        return f"Ran {len(names)} {uniq[0]} calls"
    return f"Ran {len(names)} actions ({', '.join(uniq[:3])})"


def _history_to_ui(history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert stored agent history into ordered UI messages.

    Each assistant turn becomes ONE ``turn`` message with a 2-part layout:
    ``steps`` (a list of subtask steps, each grouping its reasoning,
    intermediate commentary and consecutive tool calls) plus ``answer``
    (the final assistant text after the last tool call). Turns with no
    thinking or tool calls carry only ``answer``.
    """
    out: List[Dict[str, Any]] = []
    # Index tool results by call_id; keep a positional queue for the rest.
    by_id: Dict[str, Dict[str, Any]] = {}
    positional: List[Dict[str, Any]] = []
    for msg in history:
        if msg.get("role") == "tool":
            cid = (msg.get("_meta") or {}).get("tool_call_id") or ""
            if cid:
                by_id[cid] = msg
            else:
                positional.append(msg)

    steps: Optional[List[Dict[str, Any]]] = None
    answer_parts: List[str] = []

    def flush() -> None:
        nonlocal steps, answer_parts
        if steps or answer_parts:
            turn: Dict[str, Any] = {"role": "turn"}
            if steps:
                turn["steps"] = steps
            if answer_parts:
                turn["answer"] = "\n\n".join(answer_parts)
            out.append(turn)
        steps = None
        answer_parts = []

    for msg in history:
        role = msg.get("role")
        if role == "user":
            flush()
            content = fix_mojibake(msg.get("content") or "")
            images = (msg.get("_meta") or {}).get("images") or []
            if content or images:
                entry: Dict[str, Any] = {"role": "user", "content": content}
                if images:
                    entry["images"] = images  # descriptors; URLs added by caller
                out.append(entry)
        elif role == "assistant":
            reasoning = fix_mojibake((msg.get("reasoning") or "").strip())
            content = fix_mojibake((msg.get("content") or "").strip())
            calls = msg.get("tool_calls") or []
            if calls:
                # Intermediate step: reasoning + commentary + tool calls.
                if steps is None:
                    steps = []
                step: Dict[str, Any] = {"thinking": reasoning, "note": content, "items": []}
                hints: List[str] = []
                for call in calls:
                    fn = call.get("function") or {}
                    cid = call.get("id") or ""
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {"raw": args}
                    if not isinstance(args, dict):
                        args = {}
                    item: Dict[str, Any] = {
                        "id": cid,
                        "name": fn.get("name") or "",
                        "args": _fix_obj(args),
                        "hint": fix_mojibake(_clean_hint(args)),
                    }
                    hints.append(item["hint"])
                    res = by_id.get(cid)
                    if res is None and positional:
                        res = positional.pop(0)
                    if res is not None:
                        meta = res.get("_meta") or {}
                        text = fix_mojibake(res.get("content") or "")
                        item["result"] = text[:_RESULT_CLIP]
                        if text.startswith(_BLOCKED_PREFIX):
                            item["status"] = "blocked"
                        elif meta.get("ok") is False:
                            item["status"] = "failed"
                        else:
                            item["status"] = "ok"
                        if meta.get("duration") is not None:
                            item["duration"] = meta.get("duration")
                        if meta.get("exit_code") is not None:
                            item["exit_code"] = meta.get("exit_code")
                    else:
                        item["status"] = "ok"
                    step["items"].append(item)
                step["title"] = _step_title(hints, content, step["items"])
                steps.append(step)
            else:
                # No tool calls: reasoning-only messages become a thinking
                # step; content is the final answer text.
                if reasoning:
                    if steps is None:
                        steps = []
                    steps.append({"title": "Thinking", "thinking": reasoning,
                                  "note": "", "items": []})
                if content:
                    answer_parts.append(content)
        # role == "tool" messages are consumed via the pairing above.
    flush()
    return out


# Providers the web UI supports end-to-end. Anything else (mirai/uzu, ...)
# is rejected here so the settings modal can never save a broken config.
_WEB_PROVIDERS = ("nvidia", "google")

_PROVIDER_ALIASES = {
    "nim": "nvidia",
    "nvidia-nim": "nvidia",
    "gemini": "google",
    "google-ai-studio": "google",
    "google_ai_studio": "google",
    "aistudio": "google",
}


def _normalize_provider(name: Optional[str]) -> str:
    """Canonicalise a provider name; reject anything the web UI cannot serve."""
    raw = (name or "").strip().lower()
    raw = _PROVIDER_ALIASES.get(raw, raw)
    if raw not in _WEB_PROVIDERS:
        raise ValueError(
            f"Unsupported provider '{name}'. The web UI supports: "
            + ", ".join(_WEB_PROVIDERS) + "."
        )
    return raw


def _apply_provider_fields(cfg: Config, data: Dict[str, Any]) -> None:
    """Map web settings onto the real Config fields.

    Config has no ``endpoint`` attribute: both supported web providers
    (nvidia, google) read ``cfg.base_url``. Writing a bogus ``cfg.endpoint``
    was why only NVIDIA ever worked end-to-end.
    """
    provider = data.get("provider")
    if provider:
        cfg.provider = _normalize_provider(provider)
    model = data.get("model")
    if model:
        cfg.model = model
        # Remember the choice: provider defaults must never override it.
        cfg._explicit.add("model")
    endpoint = data.get("endpoint")
    if endpoint is not None:
        endpoint = (endpoint or "").strip() or None
        cfg.base_url = endpoint
        cfg.host = None
    api_key = data.get("api_key")
    if api_key:
        cfg.api_key = api_key
    effort = data.get("reasoning_effort")
    if effort is not None:
        # "" = auto (server decides); otherwise one of low/medium/high.
        effort = (effort or "").strip().lower()
        if effort not in ("", "low", "medium", "high"):
            raise ValueError("reasoning_effort must be one of: auto, low, medium, high")
        cfg.reasoning_effort = effort
    vision_model = data.get("vision_model")
    if vision_model is not None:
        # "" = provider default (NVIDIA: a known vision-capable NIM model).
        cfg.vision_model = (vision_model or "").strip()


def _endpoint_for(cfg: Config) -> str:
    """The endpoint the UI should show/save for the current provider."""
    return cfg.base_url or ""


class AgentRuntime:
    """Holds the live agent, the event queue and the web settings."""

    def __init__(self, cfg: Optional[Config] = None):
        self.cfg = cfg or Config()
        # The core Config defaults to mirai, which the web UI cannot serve;
        # normalise at boot so /api/health and the settings modal never show
        # an unsupported provider.
        try:
            self.cfg.provider = _normalize_provider(self.cfg.provider)
        except ValueError:
            self.cfg.provider = "nvidia"
        # Web runs get a generous step budget so long agentic tasks are not cut
        # off at the CLI default (60). CLI defaults stay untouched.
        self.cfg.max_steps_per_turn = max(int(self.cfg.max_steps_per_turn or 60), 150)
        self.cfg.soft_steps_per_turn = max(int(self.cfg.soft_steps_per_turn or 25), 60)
        self._lock = threading.Lock()
        self._events: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._busy = False
        self._cancel_event = threading.Event()
        self._turn_t0 = 0.0  # monotonic start of the in-flight turn (tok/s avg)
        self.agent: Optional[WebAgent] = None
        self._thread: Optional[threading.Thread] = None
        self._load_settings()

    # ------------------------------------------------------------------ agent
    def _build_agent(self) -> WebAgent:
        try:
            return WebAgent(self.cfg, on_event=self._events.put,
                            cancel_event=self._cancel_event)
        except LLMError:
            # No usable provider configured yet: build with a stub that raises
            # only when a chat is actually attempted, so the UI can boot and
            # the user can fix settings first.
            class _StubLLM:
                supports_streaming = False

                def chat(self, *a, **k):
                    raise LLMError("No LLM configured. Open Settings and set provider/model/key.")

                def chat_stream(self, *a, **k):
                    raise LLMError("No LLM configured. Open Settings and set provider/model/key.")

            self.cfg.provider = self.cfg.provider or "nvidia"
            return WebAgent(self.cfg, on_event=self._events.put, llm=_StubLLM(),
                            cancel_event=self._cancel_event)

    def ensure_agent(self) -> WebAgent:
        with self._lock:
            if self.agent is None:
                self.agent = self._build_agent()
            return self.agent

    # --------------------------------------------------------------- settings
    def _settings_path(self) -> str:
        # Settings live in the agent home (next to sessions/) so the host and
        # the container (AGENT_HOME=/data/agent_home) share one file.
        return os.path.normpath(os.path.join(self.cfg.home, _SETTINGS_FILE))

    def _load_settings(self) -> None:
        path = self._settings_path()
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        try:
            self.apply_settings(data, persist=False)
        except (LLMError, ValueError):
            pass  # bad persisted config: keep whatever env gave us

    def public_config(self) -> Dict[str, Any]:
        cfg = self.cfg
        key = cfg.api_key or ""
        return {
            "provider": (cfg.provider or "").strip().lower(),
            "model": cfg.model,
            "endpoint": _endpoint_for(cfg),
            "api_key_set": bool(key),
            "api_key_masked": _mask(key),
            "num_ctx": getattr(cfg, "num_ctx", None),
            "session": getattr(self.agent.store, "sid", "") if self.agent else "",
            "providers": list(_WEB_PROVIDERS),
            "reasoning_effort": getattr(cfg, "reasoning_effort", "") or "",
            # Separate vision-capable model for image turns ("" = provider default).
            "vision_model": getattr(cfg, "vision_model", "") or "",
            # Whether this server process can actually handle image
            # attachments; the UI hides the attach button when false.
            "image_support": _pillow_available(),
        }

    def telemetry(self) -> Dict[str, Any]:
        """Live context-usage + throughput snapshot for the UI ring widget.

        ``context_tokens`` is the calibrated prompt size of the current
        context (actual tokens from the last model call when known, else a
        counter estimate); ``context_total`` is the model window (num_ctx).
        ``tokens_per_second`` is the generation speed of the most recent
        model call, or the in-flight turn's running average while busy.
        """
        out: Dict[str, Any] = {
            "context_tokens": None,
            "context_total": getattr(self.cfg, "num_ctx", None),
            "tokens_per_second": None,
            "busy": self._busy,
        }
        agent = self.agent
        if agent is None:
            return out
        ctx = getattr(agent, "ctx", None)
        if ctx is not None:
            tokens = getattr(ctx, "actual_prompt_tokens", None)
            if not tokens:
                try:
                    # Estimate the FULL prompt the next call would send:
                    # history + tool schemas (tools alone are thousands of
                    # tokens; omitting them made long sessions read ~1%).
                    est = ctx.view_tokens() + getattr(ctx, "tools_tokens", 0)
                    tokens = est if est else None
                except Exception:
                    tokens = None
            out["context_tokens"] = int(tokens) if tokens else None
            # Real context-management thresholds so the UI ring can colour
            # itself by the ACTUAL pipeline phases (masking / summarization)
            # instead of arbitrary percentages.
            try:
                lim = ctx.budget.limits()
                out["prompt_limit"] = int(lim.prompt_limit)
                out["trigger"] = int(lim.trigger)          # masking starts above this
                out["clear_target"] = int(lim.clear_target)  # masking aims for this
            except Exception:
                pass
        stats = getattr(agent, "last_stats", None) or {}
        tps = stats.get("tokens_per_second")
        if tps is None and self._busy and self._turn_t0:
            # Running average for the in-flight turn: output tokens so far
            # divided by wall time since the turn started.
            out_tok = stats.get("output_tokens") or 0
            elapsed = time.monotonic() - self._turn_t0
            if out_tok and elapsed > 0.5:
                tps = out_tok / elapsed
        if tps is not None:
            out["tokens_per_second"] = round(float(tps), 1)
        return out

    def _save_settings(self) -> None:
        path = self._settings_path()
        data = {
            "provider": self.cfg.provider,
            "model": self.cfg.model,
            "endpoint": _endpoint_for(self.cfg),
            "api_key": self.cfg.api_key or "",
            "reasoning_effort": getattr(self.cfg, "reasoning_effort", "") or "",
            "vision_model": getattr(self.cfg, "vision_model", "") or "",
        }
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
        except OSError:
            pass

    def apply_settings(self, data: Dict[str, Any], persist: bool = True) -> Dict[str, Any]:
        with self._lock:
            old_provider = (self.cfg.provider or "").strip().lower()
            new_provider = _normalize_provider(data["provider"]) if data.get("provider") else None
            _apply_provider_fields(self.cfg, data)
            if new_provider and new_provider != old_provider and not data.get("api_key"):
                # Switching providers without a new key: never leak the old
                # provider's key into the new one.
                self.cfg.api_key = None
            if persist:
                self._save_settings()
            if self.agent is not None:
                try:
                    self.agent._swap_llm(self.cfg.provider, self.cfg.model)
                except Exception as exc:
                    if persist:
                        # Surface the failure to the UI instead of silently
                        # swallowing it; boot-time (persist=False) stays tolerant.
                        raise LLMError(f"Failed to apply settings: {exc}") from exc
            return self.public_config()

    def test_connection(self, data: Dict[str, Any]) -> Dict[str, Any]:
        cfg = replace(self.cfg)
        try:
            _apply_provider_fields(cfg, data)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        started = time.monotonic()
        try:
            llm = create_llm(cfg)
            reply = llm.chat([{"role": "user", "content": "Reply with exactly one word: ok"}])
            latency_ms = int((time.monotonic() - started) * 1000)
            text = (reply.message.get("content") or "").strip()
            return {"ok": True, "latency_ms": latency_ms, "reply_preview": text[:60]}
        except Exception as exc:  # noqa: BLE001 - surface any failure to the UI
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---------------------------------------------------------------- sessions
    def list_sessions(self) -> List[Dict[str, Any]]:
        agent = self.ensure_agent()
        # If another server/process deleted our active session (tombstone on
        # disk), rotate to a fresh one instead of serving a ghost session.
        try:
            if agent.store.sid and agent.store.is_tombstoned(agent.store.sid):
                agent.reset_session()
        except Exception:
            pass
        try:
            out = []
            for item in agent.store.list_sessions(limit=200):
                out.append({
                    "sid": item["sid"],
                    "started": item["started"].isoformat() if item.get("started") else "",
                    "messages": item.get("messages", 0),
                    "model": item.get("model", ""),
                    "preview": item.get("preview", ""),
                    "title": self._session_title(item["sid"]),
                    "active": item["sid"] == agent.store.sid,
                })
            return out
        except Exception:
            return []

    def new_session(self) -> Dict[str, Any]:
        agent = self.ensure_agent()
        with self._lock:
            agent.reset_session()
        return {"sid": agent.store.sid}

    def open_session(self, sid: str) -> Dict[str, Any]:
        agent = self.ensure_agent()
        with self._lock:
            msg = agent.resume_session(sid)
        if msg.startswith("No saved session") or msg.startswith("Session '"):
            raise KeyError(sid)
        # The restored context is a different conversation: drop the previous
        # session's measured prompt size and speed so the ring reflects THIS
        # session (re-measured on the next model call, estimated meanwhile).
        ctx = getattr(agent, "ctx", None)
        if ctx is not None:
            ctx.actual_prompt_tokens = None
        agent.last_stats = None
        return {"sid": agent.store.sid, "telemetry": self.telemetry()}

    def delete_session(self, sid: str) -> Dict[str, Any]:
        """Delete a session. Deleting the ACTIVE session is allowed: the agent
        is moved to a fresh session so the UI always has somewhere to go."""
        if not sid or "/" in sid or ".." in sid:
            raise ValueError("invalid session id")
        agent = self.ensure_agent()
        path = os.path.join(agent.store.root, sid)
        if not os.path.isdir(path):
            # A freshly created (phantom) active session can have no directory
            # on disk yet; deleting it just moves the agent to a fresh session.
            if sid == agent.store.sid:
                agent.reset_session()
                return {"deleted": sid, "was_active": True,
                        "new_sid": getattr(agent.store, "sid", "")}
            raise KeyError(sid)
        was_active = sid == agent.store.sid
        shutil.rmtree(path, ignore_errors=True)
        # Tombstone: another server/process sharing this disk may still hold
        # this sid active; its next save would otherwise recreate the deleted
        # directory (session resurrection). The store checks this marker and
        # silently drops snapshot/transcript writes for deleted sids.
        try:
            with open(agent.store.tombstone_path(sid), "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"deleted": datetime.now().isoformat(timespec="seconds")}))
        except OSError:
            pass
        self._prune_tombstones(agent.store)
        new_sid = ""
        if was_active:
            agent.reset_session()  # fresh session; its dir is created on save
            new_sid = getattr(agent.store, "sid", "")
        return {"deleted": sid, "was_active": was_active, "new_sid": new_sid}

    @staticmethod
    def _prune_tombstones(store: Any, max_age_days: int = 30) -> None:
        """Drop tombstone markers older than max_age_days (housekeeping)."""
        cutoff = time.time() - max_age_days * 86400
        try:
            for name in os.listdir(store.root):
                if not name.startswith(".deleted-"):
                    continue
                path = os.path.join(store.root, name)
                try:
                    if os.path.getmtime(path) < cutoff:
                        os.remove(path)
                except OSError:
                    pass
        except OSError:
            pass

    def session_messages(self, sid: str) -> List[Dict[str, Any]]:
        """Replay a session snapshot into UI messages (user/turn blocks)."""
        if not sid or "/" in sid or ".." in sid:
            raise KeyError(sid)
        agent = self.ensure_agent()
        path = os.path.join(agent.store.root, sid, "state.json")
        if not os.path.isfile(path):
            raise KeyError(sid)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            raise KeyError(sid)
        msgs = _history_to_ui(data.get("history") or [])
        # (plan snapshot is served separately via session_plan(); history
        # replay itself is untouched)
        # Attach version info to each user message when versions exist.
        versions = (self._load_web_meta(sid).get("versions") or {})
        ui_turn = 0
        for m in msgs:
            if m.get("role") == "user":
                m["turn_index"] = ui_turn
                entry = versions.get(str(ui_turn))
                if entry and entry.get("items"):
                    m["version_index"] = entry.get("active", 0)
                    m["version_count"] = len(entry["items"])
                # Turn stored image descriptors into inline data URLs so the
                # transcript can show thumbnails without a second endpoint.
                descs = m.pop("images", None)
                if descs:
                    urls = []
                    for d in descs:
                        url = agent.store.attachment_data_url(d)
                        if url:
                            urls.append({"name": d.get("source_name") or "",
                                         "url": url})
                    if urls:
                        m["image_urls"] = urls
                ui_turn += 1
        return msgs

    def session_plan(self, sid: str) -> Dict[str, Any]:
        """Additive plan snapshot for session replay (never breaks messages).

        Reads the saved ``state.json`` for ``sid`` and returns
        ``{"plan": ..., "milestones": [...]}`` with mojibake repair applied.
        Missing/invalid sessions or plans yield empty defaults so the UI can
        simply decide whether to show the plan panel.
        """
        empty: Dict[str, Any] = {"plan": "", "milestones": []}
        if not sid or "/" in sid or ".." in sid:
            return empty
        agent = self.ensure_agent()
        path = os.path.join(agent.store.root, sid, "state.json")
        if not os.path.isfile(path):
            return empty
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return empty
        state = data.get("state") or {}
        goal = state.get("goal") or {}
        milestones = []
        for m in (goal.get("milestones") or []):
            if not isinstance(m, dict):
                continue
            milestones.append({
                "id": fix_mojibake(str(m.get("id", "") or "")),
                "text": fix_mojibake(str(m.get("text", "") or "")),
                "status": m.get("status", "pending"),
                "evidence": fix_mojibake(str(m.get("evidence", "") or "")),
            })
        return {
            "plan": fix_mojibake(str(state.get("plan", "") or "")),
            "milestones": milestones,
        }

    # -------------------------------------------------------------------- chat
    @property
    def busy(self) -> bool:
        return self._busy

    def _truncate_last_turn(self) -> None:
        """Remove the last user turn from history so an edited prompt replaces
        the previous exchange in place instead of stacking a new one."""
        agent = self.agent
        if agent is None:
            return
        hist = getattr(agent.ctx, "history", None)
        if not hist:
            return
        last_user = None
        for i in range(len(hist) - 1, -1, -1):
            if (hist[i] or {}).get("role") == "user":
                last_user = i
                break
        if last_user is not None:
            del hist[last_user:]

    # ------------------------------------------------------------ web_meta
    # Web-only session metadata lives in <session_dir>/web_meta.json so the
    # core state.json schema stays untouched for CLI compatibility.
    def _web_meta_path(self, sid: str) -> str:
        return os.path.join(self.agent.store.root, sid, "web_meta.json")

    def _load_web_meta(self, sid: str) -> Dict[str, Any]:
        try:
            with open(self._web_meta_path(sid), "r", encoding="utf-8") as fh:
                data = json.load(fh)
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError):
            pass
        return {}

    def _save_web_meta(self, sid: str, meta: Dict[str, Any]) -> None:
        try:
            path = self._web_meta_path(sid)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(meta, fh, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass

    def _session_title(self, sid: str) -> str:
        meta = self._load_web_meta(sid)
        title = fix_mojibake(str(meta.get("title") or ""))
        if title:
            return title
        # legacy fallback: earlier builds wrote title.json
        try:
            path = os.path.join(self.agent.store.root, sid, "title.json")
            with open(path, "r", encoding="utf-8") as fh:
                return fix_mojibake(str(json.load(fh).get("title") or ""))
        except Exception:
            return ""

    def _maybe_generate_title(self, prompt: str, answer: str) -> None:
        """Name the session after the job once, after the first completed turn.

        Lightweight background LLM call (no tools, tiny budget); falls back to
        a cleaned prompt snippet on failure. Never touches agent history and
        never delays the main answer.
        """
        agent = self.agent
        if agent is None:
            return
        sid = getattr(agent.store, "sid", "")
        if not sid:
            return
        meta = self._load_web_meta(sid)
        if meta.get("title") or meta.get("title_locked"):
            return

        def gen() -> None:
            title = ""
            try:
                llm = create_llm(self.cfg)
                reply = llm.chat([{"role": "user", "content": (
                    "Give this chat session a short title (3-6 words, no "
                    "quotes, no trailing punctuation) describing the job. "
                    "Reply with ONLY the title.\n\n"
                    f"User request: {prompt[:600]}\n\n"
                    f"Assistant result: {(answer or '')[:600]}")}])
                title = fix_mojibake(str(reply.message.get("content") or "")).strip()
                title = " ".join(title.split()).strip("\"'`")[:80]
            except Exception:
                title = ""
            if not title:
                # graceful fallback: cleaned snippet of the first prompt
                title = fix_mojibake(" ".join((prompt or "").split()))[:60]
            if not title:
                return
            meta = self._load_web_meta(sid)
            if meta.get("title") or meta.get("title_locked"):
                return
            meta["title"] = title
            self._save_web_meta(sid, meta)
            self._emit({"type": "session_title", "sid": sid, "title": title})

        threading.Thread(target=gen, daemon=True).start()

    def rename_session(self, sid: str, title: str) -> Dict[str, Any]:
        """Manual rename: stored with title_locked so auto-naming stops."""
        title = fix_mojibake(" ".join((title or "").split()))[:80]
        if not title:
            raise ValueError("empty title")
        if not sid or "/" in sid or ".." in sid:
            raise KeyError(sid)
        agent = self.ensure_agent()
        if not os.path.isdir(os.path.join(agent.store.root, sid)):
            raise KeyError(sid)
        meta = self._load_web_meta(sid)
        meta["title"] = title
        meta["title_locked"] = True
        self._save_web_meta(sid, meta)
        return {"sid": sid, "title": title}

    # ------------------------------------------------------------ versions
    @staticmethod
    def _user_turn_indices(history: List[Dict[str, Any]]) -> List[int]:
        return [i for i, m in enumerate(history) if (m or {}).get("role") == "user"]

    def _snapshot_version(self, sid: str, turn_index: int, prompt: str,
                          tail: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Append a branch version (deduped) and mark it active."""
        meta = self._load_web_meta(sid)
        versions = meta.setdefault("versions", {})
        key = str(turn_index)
        entry = versions.setdefault(key, {"active": 0, "items": []})
        items = entry.setdefault("items", [])
        for it in items:
            if it.get("prompt") == prompt and it.get("history_tail") == tail:
                return entry
        items.append({"prompt": prompt, "history_tail": tail,
                      "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        entry["active"] = len(items) - 1
        versions[key] = entry
        meta["versions"] = versions
        self._save_web_meta(sid, meta)
        return entry

    # ------------------------------------------------------------ chat
    def _start_stream(self, text: str,
                      done_extra: Optional[Callable[[], Dict[str, Any]]] = None,
                      after_done: Optional[Callable[[str], None]] = None,
                      images: Optional[list] = None) -> Dict[str, Any]:
        """Run one turn through the shared streaming pipeline (caller must
        hold the busy flag). done_extra runs on completion AND cancellation
        (partial output still becomes a version); after_done(answer) runs
        after the done event is emitted."""

        def run() -> None:
            # One "routed to vision model" note per turn, not per step.
            self.agent._vision_note_shown = False
            # Inline <think> blocks in content must never reach the UI raw;
            # reasoning arrives separately through the reasoning channel.
            think = ThinkFilter()
            # Mojibake sequences can straddle token-chunk boundaries, so hold
            # back a suspicious trailing run until more text (or the end)
            # arrives; emit only the safe prefix per chunk.
            hold = {"token": "", "reasoning": ""}

            def emit_stream(kind: str, chunk: str) -> None:
                safe, held = _split_holdback(hold[kind] + chunk)
                hold[kind] = held
                if safe:
                    self._emit({"type": kind, "text": safe})

            def flush_hold(kind: str) -> None:
                if hold[kind]:
                    self._emit({"type": kind, "text": fix_mojibake(hold[kind])})
                    hold[kind] = ""

            def on_token(tok: str) -> None:
                self.agent._check_cancel()
                visible = think.feed(tok)
                if visible:
                    emit_stream("token", visible)

            def on_reasoning(chunk: str) -> None:
                self.agent._check_cancel()
                emit_stream("reasoning", chunk)

            def emit_done(answer: str) -> None:
                ev: Dict[str, Any] = {
                    "type": "done", "answer": answer or "",
                    "stats": getattr(self.agent, "last_stats", None),
                    "session": getattr(self.agent.store, "sid", None)}
                if done_extra is not None:
                    try:
                        ev.update(done_extra() or {})
                    except Exception:
                        pass
                self._emit(ev)

            try:
                answer = self.agent.process_query(
                    text,
                    on_token=on_token,
                    on_reasoning=on_reasoning,
                    images=images or None,
                )
                tail = think.flush()
                if tail:
                    emit_stream("token", tail)
                flush_hold("token")
                flush_hold("reasoning")
                emit_done(answer or "")
                if after_done is not None:
                    after_done(answer or "")
            except _TurnCancelled:
                # User pressed Stop: flush whatever partial text arrived,
                # close the stream promptly so the next turn is not 409'd.
                try:
                    tail = think.flush()
                    if tail:
                        self._emit({"type": "token", "text": fix_mojibake(tail)})
                    flush_hold("token")
                    flush_hold("reasoning")
                except Exception:
                    pass
                if done_extra is not None:
                    try:
                        done_extra()  # partial output still becomes a version
                    except Exception:
                        pass
                self._emit({"type": "cancelled"})
            except Exception as exc:  # noqa: BLE001 - report to the UI stream
                self._emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
            finally:
                self._busy = False
                self._events.put(None)

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return {"started": True}

    def wait_for_idle(self, timeout: float = 20.0) -> bool:
        """Public gate for the HTTP layer: wait out a just-cancelled turn.

        Returns True when the runtime is free to accept a new prompt.
        """
        if self._busy and self._cancel_event.is_set():
            return self._await_cancelled_turn(timeout)
        return not self._busy

    def _await_cancelled_turn(self, timeout: float = 20.0) -> bool:
        """Wait for a cancelled turn's worker thread to release the busy flag.

        Pressing Stop only sets the cancel event; the stream thread clears
        ``_busy`` in its ``finally`` block, which can take a moment (the model
        call must notice the cancellation). A prompt sent right after Stop
        must wait for that handoff instead of being rejected as "busy".
        """
        deadline = time.monotonic() + timeout
        while self._busy and self._cancel_event.is_set():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)
        return not self._busy

    def chat(self, text: str, replace_last: bool = False,
             images: Optional[list] = None) -> Dict[str, Any]:
        text = (text or "").strip()
        if not text and not images:
            return {"started": False, "error": "empty message"}
        # Just-stopped turn: wait for the old worker to finish instead of
        # rejecting the new prompt with "already running".
        if self._busy and self._cancel_event.is_set():
            self._await_cancelled_turn()
        with self._lock:
            if self._busy:
                return {"started": False, "error": "already running"}
            self._busy = True
        self._cancel_event.clear()
        self._turn_t0 = time.monotonic()
        agent = self.ensure_agent()
        if replace_last:
            self._truncate_last_turn()
        return self._start_stream(
            text,
            after_done=lambda answer: self._maybe_generate_title(text, answer),
            images=images)

    def chat_edit(self, turn_index: int, message: str) -> Dict[str, Any]:
        """Regenerate the response for an already-posted prompt, in place.

        Snapshots the current branch (from that user message to the end of
        history) into web_meta.json versions, truncates history strictly
        before that user message so the model never sees the rejected
        exchange, then streams the edited prompt through the same pipeline
        as /api/chat. The done event carries turn_index/version_index/
        version_count so the UI can render the version switcher.
        """
        message = (message or "").strip()
        if not message:
            return {"started": False, "error": "empty message"}
        # Just-stopped turn: wait for the old worker to finish instead of
        # rejecting the new prompt with "already running".
        if self._busy and self._cancel_event.is_set():
            self._await_cancelled_turn()
        with self._lock:
            if self._busy:
                return {"started": False, "error": "already running"}
            self._busy = True
        self._cancel_event.clear()
        agent = self.ensure_agent()
        hist = agent.ctx.history
        idxs = self._user_turn_indices(hist)
        if turn_index < 0 or turn_index >= len(idxs):
            self._busy = False
            return {"started": False, "error": "turn_index out of range"}
        pos = idxs[turn_index]
        sid = agent.store.sid
        # Snapshot the current branch before touching history.
        old_prompt = fix_mojibake(hist[pos].get("content") or "")
        self._snapshot_version(sid, turn_index, old_prompt, [dict(m) for m in hist[pos:]])
        # Truncate: the model only sees prior context, never the old branch.
        del hist[pos:]
        try:
            agent._save()
        except Exception:
            pass

        def done_extra() -> Dict[str, Any]:
            new_tail = [dict(m) for m in agent.ctx.history[pos:]]
            entry = self._snapshot_version(sid, turn_index, message, new_tail)
            items = entry.get("items") or []
            return {"turn_index": turn_index,
                    "version_index": entry.get("active", max(len(items) - 1, 0)),
                    "version_count": len(items)}

        return self._start_stream(message, done_extra=done_extra)

    def switch_version(self, sid: str, turn_index: int, version_index: int) -> Dict[str, Any]:
        """Restore a stored branch version for a user turn and re-render."""
        if not sid or "/" in sid or ".." in sid:
            raise KeyError(sid)
        with self._lock:
            if self._busy:
                raise ValueError("agent is busy with another turn")
            agent = self.ensure_agent()
            if agent.store.sid != sid:
                agent.resume_session(sid)
            meta = self._load_web_meta(sid)
            entry = (meta.get("versions") or {}).get(str(turn_index))
            if not entry:
                raise KeyError("no versions for this turn")
            items = entry.get("items") or []
            if version_index < 0 or version_index >= len(items):
                raise ValueError("version_index out of range")
            hist = agent.ctx.history
            idxs = self._user_turn_indices(hist)
            prefix = hist[:idxs[turn_index]] if turn_index < len(idxs) else list(hist)
            tail = [dict(m) for m in (items[version_index].get("history_tail") or [])]
            agent.ctx.history = prefix + tail
            try:
                agent._save()
            except Exception:
                pass
            entry["active"] = version_index
            meta["versions"][str(turn_index)] = entry
            self._save_web_meta(sid, meta)
            return {"sid": sid,
                    "title": self._session_title(sid),
                    "messages": _history_to_ui(agent.ctx.history)}

    def stop(self) -> Dict[str, Any]:
        """Request cancellation of the active turn (idempotent)."""
        was_busy = self._busy
        self._cancel_event.set()
        return {"stopped": True, "busy": was_busy}

    def _emit(self, event: Dict[str, Any]) -> None:
        self._events.put(event)

    def events(self, timeout: float = 1800.0, heartbeat: float = 15.0):
        """Yield events until the ``None`` sentinel; used by the SSE endpoint.

        Long agentic turns can run for many minutes with quiet phases (tool
        execution, model thinking), so the deadline is generous and periodic
        heartbeats keep proxies/browsers from dropping an idle connection.
        """
        deadline = time.monotonic() + timeout
        last_beat = time.monotonic()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                yield {"type": "error", "message": "stream timed out"}
                return
            try:
                event = self._events.get(timeout=min(1.0, remaining))
            except queue.Empty:
                if time.monotonic() - last_beat >= heartbeat:
                    last_beat = time.monotonic()
                    yield {"type": "heartbeat"}
                continue
            if event is None:
                return
            last_beat = time.monotonic()
            yield event


def _mask(key: Optional[str]) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "*" * (len(key) - 8) + key[-4:]


_runtime: Optional[AgentRuntime] = None
_runtime_lock = threading.Lock()


def get_runtime() -> AgentRuntime:
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            _runtime = AgentRuntime()
        return _runtime