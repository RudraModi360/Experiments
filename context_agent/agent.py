"""Agent orchestration: turn loop, tool execution, persistence and slash commands."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import sys
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from .config import Config
from .context.manager import ContextManager
from .context.prompts import BASE_PROMPT
from .context.token_counter import TokenCounter
from .llm.errors import LLMError
from .llm.provider import create_llm
from .llm.reply import LLMReply
from .state.file_tracker import FileTracker
from .state.working_state import WorkingState
from .storage.session_store import SessionStore
from .tools.registry import Toolbox
from .utilities.formatting import color_enabled, dim, fail, fmt_tokens, ok, warn
from .utilities.text import clip, head_tail, short_args, strip_think


# Some GGUF chat templates render function calls as XML inside `content`
# instead of populating the native `tool_calls` array. If we only look at
# `tool_calls`, those turns end prematurely and the raw markup becomes the
# final answer. The parser below is deliberately conservative: only complete
# <tool_call> blocks are recognised, so ordinary prose is never mistaken for a
# tool invocation.
_TOOL_CALL_RE = re.compile(r"<\s*tool_call\b[^>]*>(.*?)<\s*/\s*tool_call\s*>", re.I | re.S)
_FUNCTION_NAME_RE = re.compile(r"<\s*function\s*=\s*([A-Za-z0-9_.-]+)\s*>", re.I)
_PARAMETER_RE = re.compile(
    r"<\s*parameter\s*=\s*([A-Za-z0-9_.-]+)\s*>(.*?)<\s*/\s*parameter\s*>",
    re.I | re.S,
)
_INSPECT_BASH_RE = re.compile(
    r"^\s*(?:ls|pwd|cat|head|tail|find|grep|wc|file|echo|printf|sed|sort|uniq|stat|which|type)\b",
    re.I,
)


def _parse_text_tool_calls(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Return ``(clean_text, calls)`` extracted from text-mode tool markup.

    Handles both Qwen/Hermes XML (``<function=name><parameter=k>v``) and a
    JSON object inside ``<tool_call>``. Scalar parameters that are valid JSON
    (numbers, booleans, arrays, objects) are coerced; everything else stays a
    string. Unknown or partial markup is ignored.
    """
    if not text or "<tool_call" not in text.lower():
        return text, []
    calls: list[dict[str, Any]] = []
    spans: list[tuple[int, int]] = []
    for match in _TOOL_CALL_RE.finditer(text):
        body = match.group(1) or ""
        name_match = _FUNCTION_NAME_RE.search(body)
        name = ""
        args: dict[str, Any] = {}
        if name_match:
            name = name_match.group(1)
            for param in _PARAMETER_RE.finditer(body):
                key, raw = param.group(1), param.group(2).strip()
                value: Any = raw
                try:
                    decoded = json.loads(raw)
                    if isinstance(decoded, (int, float, bool, list, dict)):
                        value = decoded
                except (ValueError, TypeError):
                    pass
                args[key] = value
        else:
            json_match = re.search(r"\{.*\}", body, re.S)
            if json_match:
                try:
                    data = json.loads(json_match.group(0))
                    if isinstance(data, dict):
                        name = str(data.get("name") or data.get("function") or "")
                        raw_args = data.get("arguments")
                        if isinstance(raw_args, str) and raw_args.strip():
                            raw_args = json.loads(raw_args)
                        if isinstance(raw_args, dict):
                            args = raw_args
                except (ValueError, TypeError):
                    name = ""
        if name:
            calls.append({"function": {"name": name, "arguments": args}})
            spans.append(match.span())
    if not calls:
        return text, []
    cleaned = text
    for start, end in reversed(spans):
        cleaned = cleaned[:start] + cleaned[end:]
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip(), calls


# A reply whose only content is "let me do X" is a model describing its next
# step instead of calling the tool that performs it. Those turns end at the
# agent's turn boundary and leave the task half-done, so the agent nudges for
# the call. The bar is deliberately high: an explicit announcement of an
# imminent action, at the start of a sentence.
_NEXT_STEP_RE = re.compile(
    r"(?:^|[\n.!?]\s*)"
    # an optional qualifier: "Now", "Next,", "First,"
    r"(?:(?:now|next|first|then|also|just|briefly|quickly)\s*,?\s+){0,2}"
    # the announcement itself
    r"(?:let\s+me|let's|let\s+us|i(?:['’]\s*ll|\s+will)|(?:i\s+am|we\s+are)\s+going\s+to)\s+"
    # sometimes adverbs appear after "let me": "Let me also verify ...", "Next, I'll now run ..."
    r"(?:(?:now|next|first|then|also|just|briefly|quickly)\s*,?\s+){0,2}"
    r"(?:write|create|check|run|read|install|build|scaffold|update|start|look|verify|"
    r"set\s+up|add|try|execute|generate|modify|delete|move|copy|fetch|search|inspect|"
    r"explore|open|save|edit|test|configure|implement|continue|pull|clean)\b",
    re.IGNORECASE,
)
# How many consecutive times one turn may be nudged before the text is accepted
# as the answer. Keeps a chatty model from turning this into an endless loop.
_MAX_NARRATED_RETRIES = 2


def _announces_next_step(text: str) -> bool:
    """Whether a reply only announces or ends by announcing the step it was about to take."""
    stripped = (text or "").strip()
    if not stripped:
        return False
    if len(stripped) <= 400:
        return bool(_NEXT_STEP_RE.search(stripped))
    if len(stripped) > 2000:
        return False
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    tail = lines[-1] if lines else ""
    if len(tail) > 350:
        parts = re.split(r"(?<=[.!?])\s+", tail)
        tail = parts[-1].strip() if parts else ""
    if not tail or len(tail) > 350:
        return False
    return bool(_NEXT_STEP_RE.search(tail))


class IntelligentAgent:
    def __init__(self, cfg: Optional[Config] = None, llm: Any = None, resume: Optional[str] = None):
        self.cfg = cfg or Config()
        self.cfg.apply_context_scale()
        self.counter = TokenCounter()
        self.store = SessionStore(self.cfg)
        self.state = WorkingState(self.cfg)
        self.files = FileTracker()
        self.tools = Toolbox(self.cfg, self.files, self.state, self.store)
        self.llm = llm or create_llm(self.cfg)
        self.ctx = ContextManager(self.cfg, self.counter, self.llm, self.files, self.state, self.store,
                                  self.tools.schemas)
        self._loop_stop = False
        self._on_token: Optional[Callable[[str], None]] = None
        self._on_reply: Optional[Callable[[], None]] = None
        self._on_stats: Optional[Callable[[Dict[str, Any]], None]] = None
        self._last_chat_streamed = False
        self._streamed_content = False
        self.last_streamed = False
        self.last_stats: Optional[Dict[str, Any]] = None
        self.last_error: Optional[str] = None
        self.tool_stats: Dict[str, int] = {"calls": 0, "ok": 0, "failed": 0, "blocked": 0}
        # Which optional chat() kwargs the active adapter declares.
        self._llm_capabilities: Dict[str, bool] = {}
        self.last_reasoning: Optional[str] = None
        if self.cfg.num_ctx < 8192:
            print(f"[warn] num_ctx={self.cfg.num_ctx} is small; tool definitions alone use ~{self.ctx.tools_tokens} tokens.")
        resumed = False
        if resume is not None:
            sid = resume or self.store.latest()
            resumed = bool(sid) and self.store.open_session(sid) and self._restore()
        if not resumed:
            self.store.new_session()
        self.store.prune(self.cfg.retention_days)

    # ------------------------------------------------------------------ persistence
    def _save(self) -> None:
        self.store.save_snapshot({
            "v": 2, "session": self.store.sid, "saved": datetime.now().isoformat(timespec="seconds"),
            "model": self.cfg.model, "provider": self.cfg.provider,
            "history": [self.ctx.public(m) for m in self.ctx.history],
            "state": self.state.to_dict(), "files": self.files.to_dict(), "scale": self.counter.scale})

    def _restore(self) -> bool:
        data = self.store.load_snapshot()
        if not data:
            return False
        self.ctx.history = data.get("history", [])
        self.state.from_dict(data.get("state", {}))
        self.files.from_dict(data.get("files", {}))
        self.counter.scale = float(data.get("scale", 1.0))
        self.ctx.repair("restored")
        self.ctx.refresh_files()  # anything that changed while we were away becomes STALE
        self.ctx.telemetry.load(self.store.read_context_events())
        return True

    # ------------------------------------------------------------------ commands
    def reset_session(self) -> str:
        self.ctx.reset()
        self.ctx.telemetry.reset()
        self.state.reset()
        self.files.reset()
        self.tools.memory.set_turn_start_seq(None)
        self._loop_stop = False
        self.store.new_session()
        self._save()
        return (f"Started a fresh session ({self.store.sid}). The previous conversation, summary, notes, plan, "
                f"file tracking and saved outputs are no longer in context (the old session stays on disk).")

    def resume_session(self, sid: str) -> str:
        """Open a saved session and restore its context."""
        if not self.store.open_session(sid):
            return f"No saved session '{sid}'."
        if not self._restore():
            return f"Session '{sid}' has no restorable state."
        self.ctx.force_compact = False
        self.ctx.active_turn_start_seq = None
        self.tools.memory.set_turn_start_seq(None)
        self._loop_stop = False
        self.ctx.repair("resumed")
        self._save()
        return (f"Resumed session {self.store.sid} "
                f"({len(self.ctx.history)} messages in context, model {self.cfg.model}).")

    def switch_model(self, model: str) -> str:
        """Rebuild the LLM with a different model, keeping the conversation."""
        return self._swap_llm(model=model)

    def switch_provider(self, provider: str, model: Optional[str] = None) -> str:
        """Rebuild the LLM with a different provider, keeping the conversation."""
        return self._swap_llm(provider=provider, model=model)

    def set_context_window(self, num_ctx: Any) -> str:
        """Resize num_ctx and recompute all derived context/tool budgets live."""
        self.cfg.apply_context_scale(num_ctx)
        self.tools._cap = self.tools.context.cap = self.cfg.max_tool_chars
        self.ctx.clear_strategy.arg_limit = self.cfg.clear_arg_chars
        lim = self.ctx.limits()
        return (f"Context window set to {self.cfg.num_ctx} (num_predict={self.cfg.num_predict}, "
                f"usable_prompt={lim.prompt_limit}, max_tool_chars={self.cfg.max_tool_chars}, "
                f"keep_recent_units={self.cfg.keep_recent_units}).")

    def _swap_llm(self, provider: Optional[str] = None, model: Optional[str] = None) -> str:
        old = self.llm
        old_provider, old_model = self.cfg.provider, self.cfg.model
        if provider:
            self.cfg.provider = provider
        if model:
            self.cfg.model = model
            # Remember the choice: a provider that carries its own default model
            # (NVIDIA NIM) must not overwrite it on the next rebuild.
            self.cfg._explicit.add("model")
        try:
            new = create_llm(self.cfg)
        except Exception:
            self.cfg.provider, self.cfg.model = old_provider, old_model
            raise
        self.llm = new
        self.ctx.llm = new
        self.ctx.summarizer.llm = new
        close = getattr(old, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        self._save()
        return f"Now using provider={self.cfg.provider} model={self.cfg.model}."

    def _command(self, text: str) -> Optional[str]:
        if not text.startswith("/"):
            return None
        cmd = text.split(None, 1)[0].lower()
        if cmd in ("/clear", "/new", "/reset"):
            return self.reset_session()
        if cmd == "/help":
            return ("/clear (/new, /reset)  fresh session\n/compact  force compaction now\n"
                    "/state  show memory + ledger\n/context  show token usage\n"
                    "/ctx [SIZE]  show or resize the context window (16k, 32k, 131072)\n"
                    "/quit  exit")
        if cmd == "/compact":
            lim, before = self.ctx.limits(), self.ctx.view_tokens()
            self.ctx.repair()
            self.ctx.clear_old_outputs(lim.clear_target, self.cfg.keep_recent_units)
            self.ctx.compact(lim.keep)
            self._save()
            return f"Context: {before} -> {self.ctx.view_tokens()} tokens (limit {lim.prompt_limit})."
        if cmd == "/state":
            return self.ctx.system_text().replace(BASE_PROMPT, "").strip() + "\n\n" + \
                (self.state.render_volatile(self.files) or "(no working state yet)")
        if cmd == "/ctx":
            parts = text.split()
            if len(parts) < 2:
                lim = self.ctx.limits()
                return (f"num_ctx={self.cfg.num_ctx}  num_predict={self.cfg.num_predict}  "
                        f"usable_prompt={lim.prompt_limit}  trigger={lim.trigger}  "
                        f"max_tool_chars={self.cfg.max_tool_chars}")
            try:
                return self.set_context_window(parts[1])
            except ValueError as exc:
                return f"Could not resize the context window: {exc}"
        if cmd == "/context":
            lim, view = self.ctx.limits(), self.ctx.view_tokens()
            tools = self.ctx.tools_tokens
            actual = self.ctx.actual_prompt_tokens
            if not actual and self.ctx.telemetry.totals.get("last"):
                actual = self.ctx.telemetry.totals["last"].actual_before
            stubbed = sum(1 for m in self.ctx.history if (m.get("_meta") or {}).get("stubbed"))
            cleared = sum(1 for m in self.ctx.history if (m.get("_meta") or {}).get("cleared"))
            tool_msgs = sum(1 for m in self.ctx.history if m.get("role") == "tool")
            lines = [
                f"session {self.store.sid}",
                (f"window {fmt_tokens(self.cfg.num_ctx)} | out reserve {fmt_tokens(self.cfg.num_predict)} | "
                 f"tools {fmt_tokens(tools)} | usable prompt {fmt_tokens(lim.prompt_limit)} | "
                 f"trigger {fmt_tokens(lim.trigger)} | clear target {fmt_tokens(lim.clear_target)}"),
                (f"now view {fmt_tokens(view)} + tools {fmt_tokens(tools)} = {fmt_tokens(view + tools)} prompt"
                 + (f" | last actual {fmt_tokens(actual)}" if actual else "")
                 + f" | headroom {fmt_tokens(max(0, lim.prompt_limit - view))}"),
                (f"messages {len(self.ctx.history)} | tool results {tool_msgs} ({stubbed} stubbed, {cleared} cleared) | "
                 f"summary {len(self.state.summary)} chars | episodic {len(self.state.episodic)} | "
                 f"notes {len(self.state.notes)} | saved outputs {len(self.state.saved)}"),
                f"maintenance {self.ctx.telemetry.summary()}",
            ]
            recent = self.ctx.telemetry.recent(6)
            if recent:
                lines.append("recent passes (compress = folded into summary, mask = stubbed/cleared):")
                lines.extend("  " + item.render() for item in recent)
            lines.append(f"full event log: {os.path.join(self.store.dir, 'context_events.jsonl')}")
            return "\n".join(lines)
        return None  # unknown slash text (e.g. a path) goes to the model

    # ------------------------------------------------------------------ turn handling
    def process_query(self, user_input: str, on_token: Optional[Callable[[str], None]] = None,
                      on_reply: Optional[Callable[[], None]] = None,
                      on_stats: Optional[Callable[[Dict[str, Any]], None]] = None) -> str:
        self._on_token = on_token
        self._on_reply = on_reply
        self._on_stats = on_stats
        self.last_streamed = False
        self.last_stats = None
        self.last_error = None
        user_input = (user_input or "").strip()
        if not user_input:
            return ""
        reply = self._command(user_input)
        if reply is not None:
            return reply
        self.tool_stats = {"calls": 0, "ok": 0, "failed": 0, "blocked": 0}
        try:
            self._start_turn(user_input)
            return self._run_turn()
        except KeyboardInterrupt:
            self.ctx.repair("interrupted by user")
            self._save()
            return "Interrupted. Context is intact - say 'continue' to resume or give a new instruction."
        except LLMError as exc:
            self.last_error = str(exc)
            self.ctx.repair("model call failed")
            self._save()
            if self.cfg.raise_on_llm_error:
                raise
            return f"Model error: {exc}\nYour request is kept in context; say 'continue' to retry."
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.ctx.repair("internal error")
            self._save()
            return f"Internal error ({type(exc).__name__}): {exc}\nContext is intact; you can continue."
        finally:
            self.ctx.active_turn_start_seq = None
            self.tools.memory.set_turn_start_seq(None)

    _BOOKKEEPING_TOOLS = frozenset({"update_plan", "save_note", "search_history", "read_history"})
    _MAX_FREE_BOOKKEEPING = 6

    def _start_turn(self, text: str) -> None:
        self.ctx.repair()
        self.ctx.view.refresh_workspace()
        turn_seq = self.store.transcript_count() + 1
        self.ctx.active_turn_start_seq = turn_seq
        self.tools.memory.set_turn_start_seq(turn_seq)
        self.ctx.view.history_tools = any(
            ((s or {}).get("function") or {}).get("name") in ("search_history", "read_history")
            for s in self.tools.schemas
        )
        lim = self.ctx.limits()
        raw_text = text
        self.state.current_request = clip(raw_text, 2500)
        msg: Dict[str, Any] = {"role": "user", "content": raw_text}
        # Persist the verbatim message in transcript.jsonl before replacing oversized live body
        self.ctx.add(msg)
        if self.counter.text(raw_text) > int(lim.prompt_limit * self.cfg.max_user_ratio):
            path = self.tools._save_spill("user_message", raw_text)
            disp = self.tools.context.short_path(path)
            self.state.add_saved(
                disp,
                f"user turn T{turn_seq} long message ({len(raw_text)} chars; read via read_history or read_file)",
            )
            keep = int(lim.prompt_limit * self.cfg.max_user_ratio * 3.0)
            salience = self.ctx.summarizer.extract_salience(
                raw_text, role="user", turn_tag=f"T{turn_seq}", char_budget=max(500, int(keep * 0.65))
            )
            preview = salience or head_tail(raw_text, int(keep * 0.7), int(keep * 0.2))
            msg["content"] = (
                f"[The user's message is very long ({len(raw_text)} chars); full text in turn T{turn_seq} & {disp}. "
                f"Read with read_history(start_turn={turn_seq}) or read_file('{disp}').]\n{preview}"
            )
            meta = msg.setdefault("_meta", {})
            meta["full"] = raw_text
            meta["spill"] = disp
            self.ctx.emit("ingestion", "user_message_spilled", path=path, turn=turn_seq)

    @staticmethod
    def _normalize_calls(calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for call in calls:
            fn = (call or {}).get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    args = {"__invalid_json__": args[:300]}
            if not isinstance(args, dict):
                args = {}
            normalized: Dict[str, Any] = {
                "function": {"name": fn.get("name") or "", "arguments": args}
            }
            call_id = call.get("id")
            if call_id:
                normalized["id"] = call_id
            out.append(normalized)
        return out

    def _record_stats(self, reply: LLMReply) -> None:
        """Accumulate token/timing stats across every model call in this turn."""
        stats = self.last_stats or {
            "prompt_tokens": 0, "output_tokens": 0, "duration": 0.0, "steps": 0,
            "tokens_per_second": None, "time_to_first_token": None,
            "prefill_tokens_per_second": None,
        }
        stats["prompt_tokens"] += reply.prompt_tokens or 0
        stats["output_tokens"] += reply.output_tokens or 0
        stats["duration"] += reply.duration or 0.0
        stats["steps"] += 1
        for key in ("tokens_per_second", "time_to_first_token", "prefill_tokens_per_second"):
            value = getattr(reply, key, None)
            if value is not None:
                stats[key] = value
        self.last_stats = stats
        if reply.prompt_tokens:
            self.ctx.actual_prompt_tokens = reply.prompt_tokens

    def _after_reply(self, estimated: int, reply: LLMReply) -> None:
        self.counter.calibrate(estimated + self.ctx.tools_tokens, reply.prompt_tokens)
        usable = self.ctx.limits().prompt_limit + self.ctx.tools_tokens
        if reply.prompt_tokens and reply.prompt_tokens >= int(usable * 0.97):
            self.ctx.force_compact = True
            self.ctx.emit("budget", "prompt_hit_window", prompt_tokens=reply.prompt_tokens,
                          usable=usable, num_ctx=self.cfg.num_ctx)

    def _chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
                  num_predict: Optional[int] = None, reasoning: Optional[str] = None) -> LLMReply:
        self._last_chat_streamed = False
        if self._on_reply:
            self._on_reply()
        try:
            # ``num_predict`` / ``reasoning`` are passed only when the active
            # adapter declares them, so stubs and older backends keep working.
            overrides: Dict[str, Any] = {}
            if num_predict:
                overrides["num_predict"] = num_predict
            if reasoning:
                overrides["reasoning"] = reasoning
            supported = {k: v for k, v in overrides.items() if self._llm_accepts(k)}
            if self._on_token is not None and getattr(self.llm, "supports_streaming", False):
                self._last_chat_streamed = True
                if self._on_stats is None and not supported:
                    return self.llm.chat_stream(messages, tools, on_token=self._on_token)
                if self._on_stats is None:
                    return self.llm.chat_stream(messages, tools, on_token=self._on_token, **supported)
                if not supported:
                    return self.llm.chat_stream(messages, tools, on_token=self._on_token, on_stats=self._on_stats)
                return self.llm.chat_stream(messages, tools, on_token=self._on_token,
                                            on_stats=self._on_stats, **supported)
            if supported:
                return self.llm.chat(messages, tools, **supported)
            return self.llm.chat(messages, tools)
        finally:
            # Close the live status before tool output / trace lines are printed,
            # so they never overwrite it and the next reply starts clean.
            if self._on_reply:
                self._on_reply()

    def _llm_accepts(self, name: str) -> bool:
        """Whether the active adapter's chat methods accept ``name``."""
        cached = self._llm_capabilities.get(name)
        if cached is None:
            cached = False
            for method in ("chat", "chat_stream"):
                fn = getattr(self.llm, method, None)
                if fn is None:
                    continue
                try:
                    params = inspect.signature(fn).parameters
                except (TypeError, ValueError):  # pragma: no cover - builtins
                    continue
                if name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD
                                          for p in params.values()):
                    cached = True
                    break
            self._llm_capabilities[name] = cached
        return cached

    def _run_turn(self) -> str:
        steps, free_bookkeeping, empties, thinking_retries, ephemeral = 0, 0, 0, 0, None
        narrated = 0
        retry_budget: Optional[int] = None
        retry_effort: Optional[str] = None
        loop: Dict[str, List[Any]] = {}
        self._loop_stop = False
        try:
            while True:
                if steps >= self.cfg.max_steps_per_turn:
                    return self._wrap_up("step limit reached")
                steps += 1
                self.state.step = steps
                self.state.max_steps = self.cfg.max_steps_per_turn
                self.ctx.maintain()
                view = self.ctx.build_view(ephemeral)
                ephemeral = None
                estimated = sum(self.counter.message(m) for m in view)
                reply = self._chat(view, self.tools.schemas,
                                   num_predict=retry_budget, reasoning=retry_effort)
                retry_budget = retry_effort = None  # one-shot, only for the retry attempt
                self._record_stats(reply)
                self._after_reply(estimated, reply)
                self.last_reasoning = reply.reasoning
                content = strip_think(reply.message.get("content") or "")
                calls = self._normalize_calls(reply.message.get("tool_calls") or [])
                if not calls and content:
                    # Recover tool calls rendered as text by GGUF chat templates.
                    content, calls = _parse_text_tool_calls(content)
                if not calls and reply.is_truncated and "<tool_call>" in content.lower():
                    content = re.sub(r"<tool_call>.*$", "", content, flags=re.S | re.I).strip()
                if not calls:
                    if not content:
                        empties += 1
                        if reply.reasoning_only or reply.is_truncated:
                            # The model was mid-thought: it was truncated, not blank.
                            # Re-ask with a bigger budget and a capped effort before
                            # treating this as an infrastructure failure.
                            thinking_retries += 1
                            # Never request more output tokens than the window can
                            # hold: the retry ladder multiplies num_predict (a
                            # quarter of the window) and used to ask for 16x the
                            # whole window on the third attempt.
                            retry_budget = min(
                                int(self.cfg.num_predict
                                    * (self.cfg.reasoning_retry_multiplier ** thinking_retries)),
                                int(self.cfg.num_ctx),
                            )
                            if thinking_retries > 1:
                                retry_effort = self.cfg.reasoning_retry_effort or None
                            ephemeral = self._truncated_nudge(retry_budget, retry_effort)
                            self.ctx.note(
                                "agent", "empty_reply",
                                attempt=empties,
                                kind=reply.empty_kind(),
                                finish_reason=reply.finish_reason,
                                reasoning_tokens=reply.reasoning_tokens,
                                reasoning_chars=len(reply.reasoning or ""),
                                num_predict=retry_budget,
                                reasoning_effort=retry_effort,
                            )
                            if thinking_retries <= self.cfg.reasoning_retry_max:
                                continue
                            raise LLMError(
                                "the model returned only reasoning after "
                                f"{thinking_retries} attempts with up to "
                                f"{retry_budget} output tokens "
                                f"(finish_reason={reply.finish_reason!r}, "
                                f"reasoning_tokens={reply.reasoning_tokens}). "
                                "Raise num_predict or cap the thinking effort."
                            )
                        if empties <= 2:
                            ephemeral = ("Your last reply was empty. "
                                          "Continue with a tool call, or give your final answer.")
                            self.ctx.note("agent", "empty_reply_blank", attempt=empties)
                            continue
                        # An empty model response is an infrastructure failure, not
                        # a quality verdict. surface it as such instead of handing
                        # a placeholder string to the user and the judge.
                        raise LLMError("the model returned empty responses after 3 attempts")
                    elif self._last_chat_streamed:
                        self.last_streamed = True
                    if (
                        reply.is_truncated
                        and thinking_retries < self.cfg.reasoning_retry_max
                        and steps < self.cfg.max_steps_per_turn
                    ):
                        thinking_retries += 1
                        retry_budget = min(
                            int(self.cfg.num_predict
                                * (self.cfg.reasoning_retry_multiplier ** thinking_retries)),
                            int(self.cfg.num_ctx),
                        )
                        if thinking_retries > 1:
                            retry_effort = self.cfg.reasoning_retry_effort or None
                        ephemeral = (
                            "Your previous output was truncated before completing. "
                            "Emit your next tool call directly in your first line, or "
                            "give a concise complete final answer."
                        )
                        self.ctx.note("agent", "truncated_content_retry", attempt=thinking_retries,
                                      finish_reason=reply.finish_reason, preview=clip(content, 120))
                        continue
                    if (
                        narrated < _MAX_NARRATED_RETRIES
                        and steps < self.cfg.max_steps_per_turn
                        and _announces_next_step(content)
                    ):
                        # The model wrote a description of the step it was about to
                        # take instead of calling the tool that takes it. Left alone
                        # the turn ends here and the user has to type "continue" by
                        # hand, which is exactly how a long task gets stuck midway.
                        narrated += 1
                        ephemeral = (
                            "You described your next step instead of taking it: that "
                            "reply contained no tool call. Emit the tool call now, in "
                            "your first line. If the task really is finished, say so "
                            "explicitly and give the final answer instead."
                        )
                        self.ctx.note("agent", "narrated_next_step", attempt=narrated,
                                      preview=clip(content, 120))
                        self._save()
                        continue
                    self.ctx.add({"role": "assistant", "content": content})
                    self._save()
                    return content
                # Keep the reasoning beside the call so the next request can echo it
                # back; reasoning-aware servers accept it and stop re-deriving it.
                turn = {"role": "assistant", "content": content, "tool_calls": calls}
                if reply.reasoning:
                    turn["reasoning"] = reply.reasoning
                self.ctx.add(turn)
                self._streamed_content = bool(content) and self._last_chat_streamed
                prev_calls = self.tool_stats["calls"]
                prev_blocked = self.tool_stats["blocked"]
                self._execute_calls(calls, loop)
                self._save()
                if self._loop_stop:
                    return self._wrap_up("the same call kept repeating without progress")
                ran_calls = self.tool_stats["calls"] - prev_calls
                newly_blocked = self.tool_stats["blocked"] - prev_blocked
                if ran_calls > newly_blocked:
                    narrated = 0
                    empties = 0
                    thinking_retries = 0
                if (
                    free_bookkeeping < self._MAX_FREE_BOOKKEEPING
                    and self.tool_stats["blocked"] == prev_blocked
                    and calls
                    and all(c["function"]["name"] in self._BOOKKEEPING_TOOLS for c in calls)
                ):
                    free_bookkeeping += 1
                    steps -= 1
        finally:
            if self.last_stats is not None:
                self.last_stats["agent_steps"] = steps

    @staticmethod
    def _truncated_nudge(num_predict: int, effort: Optional[str]) -> str:
        """Nudge for a reply that was nothing but chain-of-thought.

        Telling the model "your last reply was empty" is useless advice here: it
        *was* answering. Say that the budget changed and that it must act now.
        """
        budget = f"The output budget is now {num_predict} tokens"
        capped = " with a capped thinking effort" if effort else ""
        return (
            "Your previous turn was cut off while you were still reasoning: only "
            "your chain-of-thought came through, so no tool ran. "
            f"{budget}{capped}. Do NOT keep thinking - decide with what you "
            "already know and emit the next tool call in your very first line. "
            "If the task is finished, give the final answer instead of a tool call."
        )

    # ------------------------------------------------------------------ tool output
    @staticmethod
    def _term_width() -> int:
        try:
            return shutil.get_terminal_size((80, 24)).columns or 80
        except Exception:
            return 80

    def _tool_header(self, status: str, name: str, args: Optional[Dict[str, Any]] = None,
                     note: str = "") -> str:
        icon = {"running": "⏳", "ok": "✓", "failed": "✗", "blocked": "⚠"}.get(status, "•")
        color = {"running": warn, "ok": ok, "failed": fail, "blocked": warn}.get(status, dim)
        bits = [color(f"{icon} [tool] {name}")]
        if args:
            prefix = f"{icon} [tool] {name} "
            budget = max(16, self._term_width() - len(prefix) - 3)  # icon is 2 cells
            bits.append(dim(short_args(args, budget)))
        if note:
            bits.append(color(note))
        return " ".join(bits)

    def _tool_start(self, name: str, args: Dict[str, Any]) -> bool:
        """Show an in-progress header; return True when it can be rewritten in place."""
        if not self.cfg.show_tools or not color_enabled():
            return False
        print(self._tool_header("running", name, args), flush=True)
        return True

    def _tool_done(self, name: str, status: str, note: str, text: str, rewrite: bool) -> None:
        if not self.cfg.show_tools:
            return
        line = self._tool_header(status, name, note=note)
        if rewrite:
            sys.stdout.write("\033[1A\r\033[2K" + line + "\n")
        else:
            print(line, flush=True)
        body = clip((text or "").strip(), 300)
        if not body:
            return
        paint = {"ok": dim, "failed": fail, "blocked": warn}.get(status, dim)
        for row in body.splitlines():
            print("    " + paint(row), flush=True)

    @staticmethod
    def _loop_key(name: str, args: Dict[str, Any]) -> str:
        if name == "bash" and isinstance(args.get("command"), str):
            cmd = re.sub(r"\s*2>(?:&1|/dev/null)\b", "", args["command"]).strip()
            cmd = re.sub(r"^pwd\s*&&\s*", "", cmd)
            # Keep the whole command (only whitespace is normalised). Different
            # targets such as `ls src` and `ls tests` must not share a key.
            cmd = re.sub(r"\s+", " ", cmd)
            return "bash:" + cmd + ":" + str(args.get("cwd", "."))
        return name + json.dumps(args, sort_keys=True, default=str)

    @staticmethod
    def _result_digest(name: str, text: str) -> str:
        norm = re.sub(r"\|\s*\d+\.\d+s\s*\|", "|", text) if name == "bash" else text
        return hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()

    def _execute_calls(self, calls: List[Dict[str, Any]], loop: Dict[str, List[Any]]) -> None:
        lim = self.ctx.limits()
        unit_chars = int(lim.prompt_limit * self.cfg.max_unit_ratio * 3.2)
        cap = max(800, min(self.cfg.max_tool_chars, unit_chars // max(1, len(calls))))
        if self.cfg.show_tools and self._streamed_content:
            print()
        for call in calls:
            name, args = call["function"]["name"], call["function"]["arguments"]
            rewrite = self._tool_start(name, args)
            res = self.tools.run(name, args, cap)
            # Any successful mutation invalidates earlier repetition counts:
            # an edit followed by the same test command is progress, not a loop.
            mutated = name in ("write_file", "edit_file") or (
                name == "bash" and res.ok
                and not _INSPECT_BASH_RE.match(str(args.get("command") or ""))
            )
            if mutated:
                loop.clear()
            key = self._loop_key(name, args)
            digest = self._result_digest(name, res.text)
            epoch = (
                self.files.eviction_epoch(str(args.get("path")))
                if name == "read_file" and isinstance(args, dict) and args.get("path")
                else 0
            )
            entry = loop.get(key)
            if entry and len(entry) >= 3 and entry[2] != epoch:
                entry = None
            count, last = (entry[0], entry[1]) if entry else (0, None)
            count = count + 1 if last == digest else 1
            loop[key] = [count, digest, epoch]
            blocked = count >= self.cfg.loop_warn
            if blocked:
                res.ok = False
                res.text = (f"[loop-guard BLOCKED] You already ran {name} with identical results {count} times "
                            f"without modifying files. Output suppressed — edit the file, try a different command, "
                            f"or give your final answer.")
            if count >= self.cfg.loop_stop:
                self._loop_stop = True
            status = "blocked" if blocked else ("ok" if res.ok else "failed")
            if status == "blocked":
                note = f"BLOCKED · repeated {count}x"
            elif status == "ok":
                note = f"OK · {len(res.text)} chars"
            else:
                note = "FAILED"
            self.tool_stats["calls"] += 1
            self.tool_stats[status] += 1
            self._tool_done(name, status, note, res.text, rewrite)
            self.ctx.add_tool_result(name, args, res, call_id=call.get("id"))

    def _mechanical_wrap_up(self, reason: str) -> str:
        parts = [f"Stopped early ({reason}). Current progress on disk:"]
        touched = sorted(self.files.records.values(), key=lambda r: r.last_ts, reverse=True)
        if touched:
            items = []
            for rec in touched[:10]:
                actions = []
                if rec.created:
                    actions.append("created")
                if rec.writes:
                    actions.append(f"written x{rec.writes}")
                if rec.edits:
                    actions.append(f"edited x{rec.edits}")
                tag = ", ".join(actions) if actions else "read"
                items.append(f"- {self.files._short_path(rec.path)} ({tag})")
            parts.append("Files:\n" + "\n".join(items))
        if self.state.plan:
            parts.append("Plan:\n" + clip(self.state.plan, 800))
        if self.state.notes:
            notes = "\n".join(f"- {k}: {clip(v, 200)}" for k, v in self.state.notes.items())
            parts.append("Notes:\n" + notes)
        parts.append("Progress is saved in context; say 'continue' to keep going.")
        return "\n\n".join(parts)

    def _wrap_up(self, reason: str) -> str:
        note = (f"Stop using tools now ({reason}). Reply briefly: what is done, what remains, "
                f"and the best next step.")
        text = ""
        try:
            self.ctx.maintain()
            reply = self._chat(self.ctx.build_view(note), None)
            text = strip_think(reply.message.get("content") or "")
            # No more tools can run here. Strip any text-mode tool markup the
            # model emits so the final answer is prose, not raw XML.
            text, _ignored = _parse_text_tool_calls(text)
        except LLMError:
            pass
        if text:
            suffix = f"\n\n(Stopped early: {reason}. Say 'continue' to resume.)"
            text += suffix
            if self._last_chat_streamed:
                self.last_streamed = True
                if self._on_token is not None:
                    self._on_token(suffix)
        else:
            text = self._mechanical_wrap_up(reason)
        self.ctx.add({"role": "assistant", "content": text})
        self._save()
        return text
