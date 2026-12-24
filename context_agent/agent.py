"""Agent orchestration: turn loop, tool execution, persistence and slash commands."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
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
from .tools.result import ToolResult
from .utilities.files import file_version, merge_ranges, path_key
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
    r"^\s*(?:ls|pwd|cat|head|tail|find|grep|rg|wc|file|echo|printf|sed|awk|sort|uniq|stat|which|type|"
    r"id|whoami|uname|ps|df|du|free|w|who|users|env|printenv|date|uptime)\b",
    re.I,
)
_SHELL_FD_REDIR_RE = re.compile(r"\b[12]?>(?:&[12]|/dev/null)\b")
_SHELL_MUTATION_RE = re.compile(
    # Redirection must be a shell operator (whitespace/digit before `>`, or
    # attached to a word like `cat x>out`) — a bare `>` also appears inside
    # quoted sed replacements (`s/=.*/=<redacted>/`) and `->` arrows, which
    # are not writes. Callers additionally strip quoted text before searching.
    r"(?:(?:^|\s)\d*>>?\s*\S+|\w>+\s*\S+|\|\s*tee\b|\bsed\s+-i\b|\b(?:mkdir|rm|mv|cp|chmod|chown|chgrp|setfacl|touch|ln|"
    r"install|apt(?:-get)?|dpkg|useradd|usermod|groupadd|tee)\b|"
    r"\b(?:pip3?|uv\s+pip|npm)\s+install\b|\bgit\s+(?:commit|checkout|reset|clean|apply|merge|rebase)\b)",
    re.I,
)
_NOOP_ENV_PROBE_RE = re.compile(
    r"^\s*(?:pip3?\s+(?:show|list|freeze|check)|conda\s+list|npm\s+list|"
    r"(?:which|type|command\s+-v)\b|python3?\s+--version)\b",
    re.I,
)
_PIP_INSTALL_RE = re.compile(r"\b(?:pip3?|uv\s+pip)\s+install\b", re.I)
_READ_ONLY_TOOLS = frozenset({
    "read_file", "search_text", "search_files", "list_files", "view_image",
    "web_search", "fetch_url", "search_history", "read_history",
})
_WORKSPACE_WRITE_TOOLS = frozenset({"write_file", "edit_file"})
_BASH_TOOLS = frozenset({"bash", "bash_action"})
# Live-desktop actions change the world outside the workspace: they count as
# turn mutations so goal checks do not nag about "no file modified" mid-UI-task.
_UI_MUTATION_TOOLS = frozenset({"computer"})
# Screenshots are observations whose whole point is re-checking a screen that
# may legitimately be unchanged (loading spinners, waits). Exempt them from
# the identical-result blockers/ledger below; stall detection (no progress on
# an unchanged screen) still applies, so polling a static screen is nudged -
# just not falsely "blocked" while its image must stay visible.
_SCREENSHOT_TOOLS = frozenset({"take_screenshot"})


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
        self._on_reasoning: Optional[Callable[[str], None]] = None
        self._on_tool_start: Optional[Callable[[str, Any], None]] = None
        self._on_tool_done: Optional[Callable[[str, str, str, str, Any], None]] = None
        self._last_chat_streamed = False
        self._streamed_content = False
        self.last_streamed = False
        self.last_stats: Optional[Dict[str, Any]] = None
        self.last_error: Optional[str] = None
        self.last_turn_outcome: Dict[str, Any] = {}
        self.tool_stats: Dict[str, int] = {"calls": 0, "ok": 0, "failed": 0, "blocked": 0}
        # Which optional chat() kwargs the active adapter declares.
        self._llm_capabilities: Dict[str, bool] = {}
        # Set once an endpoint rejects image input: images are stripped to
        # text placeholders for the rest of this LLM's lifetime.
        self._vision_rejected = False
        self.tools.context.vision_available = (
            lambda: (not self._vision_rejected) and self.ctx._vision_enabled()
        )
        # Lazily-built adapter for cfg.vision_model (a separate vision-capable
        # model used only for turns that carry images). None when unset.
        self._vision_llm_adapter: Optional[Any] = None
        self._vision_llm_built_for = ""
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
        # A vision rejection in a previous session must not latch forever:
        # the resumed session gets a fresh chance at image input.
        self._vision_rejected = False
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
        self._vision_rejected = False
        self._llm_capabilities = {}
        # The vision adapter is built from cfg; a provider/model swap may have
        # changed the endpoint or key it needs, so rebuild it lazily.
        self._vision_llm_adapter = None
        self._vision_llm_built_for = ""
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
                    "/state  show memory + ledger\n/goal  show goal, milestones & last turn outcome\n"
                    "/context  show token usage\n"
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
        if cmd == "/goal":
            g = self.state.goal or {}
            health = self.state.recent_step_health()
            lines = [f"Goal status: {g.get('status', 'active')}"]
            if g.get("objective"):
                lines.append(f"Objective: {g['objective']}")
            if g.get("followups"):
                lines.append(f"Latest follow-up: {g['followups'][-1]}")
            milestones = g.get("milestones") or []
            if milestones:
                lines.append("Milestones:")
                for m in milestones:
                    ev = f" ({m['evidence']})" if m.get("evidence") else ""
                    lines.append(f"  - [{m['id']}:{m['status']}] {m['text']}{ev}")
            if self.state.last_turn_outcome:
                o = self.state.last_turn_outcome
                lines.append(f"Last turn outcome: {o.get('status')} ({o.get('reason')}) in {o.get('steps')} step(s)")
            if health.get("recent"):
                lines.append("Recent steps:")
                for e in health["recent"]:
                    lines.append(f"  - S{e['step']} {e['tool']}: [{e['outcome']}] {e.get('delta', '')}".rstrip())
            return "\n".join(lines)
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
                      on_stats: Optional[Callable[[Dict[str, Any]], None]] = None,
                      on_reasoning: Optional[Callable[[str], None]] = None,
                      images: Optional[List[Any]] = None,
                      on_tool_start: Optional[Callable[[str, Any], None]] = None,
                      on_tool_done: Optional[Callable[[str, str, str, str, Any], None]] = None) -> str:
        self._on_token = on_token
        self._on_reply = on_reply
        self._on_stats = on_stats
        self._on_reasoning = on_reasoning
        self._on_tool_start = on_tool_start
        self._on_tool_done = on_tool_done
        self.last_streamed = False
        self.last_stats = None
        self.last_error = None
        user_input = (user_input or "").strip()
        if not user_input and not images:
            return ""
        # Slash commands are text-only; an images-only turn falls through.
        if user_input and not images:
            reply = self._command(user_input)
            if reply is not None:
                return reply
        self.tool_stats = {"calls": 0, "ok": 0, "failed": 0, "blocked": 0}
        try:
            self._start_turn(user_input, images=images)
            return self._run_turn()
        except ValueError as exc:
            # User-facing input problems (bad/oversized image, token budget):
            # the turn never started, so nothing is in history to repair.
            self.last_error = str(exc)
            return str(exc)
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

    _BOOKKEEPING_TOOLS = frozenset({"update_plan", "mark_milestone", "save_note", "search_history", "read_history"})
    _MAX_FREE_BOOKKEEPING = 6

    def _ingest_image(self, item: Any) -> Dict[str, Any]:
        """Copy+process one user-supplied image into the session attachments store.

        Accepts a path string, ``{"path": …}``, or ``{"data": bytes, "name": …}``
        (web uploads). Raises ``ValueError`` with a user-facing message.
        """
        from .utilities.images import make_descriptor, process_image_bytes

        region = None
        detail = str(getattr(self.cfg, "image_detail", "auto") or "auto")
        source_name = ""
        raw: bytes
        if isinstance(item, (str, os.PathLike)):
            source = str(item)
            source_name = os.path.basename(source)
            resolved = self.tools.context.resolve(source)
            if not os.path.isfile(resolved):
                raise ValueError(f"attached image not found: {source}")
            raw = open(resolved, "rb").read()
        elif isinstance(item, dict):
            detail = str(item.get("detail") or detail)
            region = item.get("region") if isinstance(item.get("region"), dict) else None
            source_name = str(item.get("name") or item.get("source_name") or "")
            data = item.get("data")
            if isinstance(data, (bytes, bytearray)):
                raw = bytes(data)
            elif item.get("path"):
                source = str(item["path"])
                source_name = source_name or os.path.basename(source)
                if source.startswith("attachments/"):
                    resolved = self.store.attachment_path(source)
                else:
                    resolved = self.tools.context.resolve(source)
                if not os.path.isfile(resolved):
                    raise ValueError(f"attached image not found: {source}")
                raw = open(resolved, "rb").read()
            else:
                raise ValueError("image attachment needs a path or bytes")
        else:
            raise ValueError(f"unsupported image attachment: {type(item).__name__}")
        cap = int(getattr(self.cfg, "max_image_bytes", 10 * 1024 * 1024) or 10 * 1024 * 1024)
        if len(raw) > cap:
            raise ValueError(f"image {source_name or 'attachment'} is {len(raw)} bytes, "
                             f"over the {cap}-byte limit")
        try:
            processed = process_image_bytes(
                raw, detail=detail, region=region,
                edge_auto=int(getattr(self.cfg, "max_image_edge_auto", 1568) or 1568),
                edge_high=int(getattr(self.cfg, "max_image_edge_high", 3072) or 3072),
                jpeg_quality=int(getattr(self.cfg, "image_jpeg_quality", 82) or 82),
            )
        except ValueError as exc:
            raise ValueError(f"image {source_name or 'attachment'}: {exc}") from exc
        rel = self.store.save_attachment(processed.data, processed.ext)
        desc = make_descriptor(processed, rel_path=rel, source_name=source_name or rel,
                               detail=detail, region=region)
        return desc

    def _start_turn(self, text: str, images: Optional[List[Any]] = None) -> None:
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
        descriptors = [self._ingest_image(item) for item in (images or [])]
        max_count = int(getattr(self.cfg, "max_images_per_message", 4) or 4)
        if len(descriptors) > max_count:
            raise ValueError(f"too many images: {len(descriptors)} attached, max {max_count} per message")
        if descriptors:
            est = sum(int(d.get("est_tokens") or 0) for d in descriptors)
            budget = int(lim.prompt_limit * float(getattr(self.cfg, "max_image_ratio", 0.25) or 0.25))
            if est > budget:
                names = ", ".join(str(d.get("source_name") or d.get("path")) for d in descriptors)
                raise ValueError(
                    f"Images too large for this context window: {names} need ~{est} tokens, "
                    f"over the {budget}-token image budget (25% of the usable prompt). "
                    "Downscale/crop them, use a larger context (/ctx), or attach fewer images."
                )
        if not raw_text.strip() and descriptors:
            names = ", ".join(str(d.get("source_name") or d.get("path")) for d in descriptors)
            raw_text = f"[User attached {len(descriptors)} image(s): {names}. Analyze/describe them and answer accordingly.]"
        self.state.set_goal_for_turn(raw_text)
        msg: Dict[str, Any] = {"role": "user", "content": raw_text}
        if descriptors:
            msg["_meta"] = {"images": descriptors}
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
                raw_args = args
                try:
                    args = json.loads(raw_args) if raw_args.strip() else {}
                except json.JSONDecodeError as exc:
                    stripped_raw = raw_args.strip()
                    args = {
                        "__invalid_json__": raw_args[:300],
                        "__invalid_json_error__": f"{exc.msg} (at char {exc.pos} of {len(raw_args)})",
                        "__invalid_json_len__": len(raw_args),
                        "__invalid_json_truncated__": bool(stripped_raw and not stripped_raw.endswith("}")),
                    }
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

    @staticmethod
    def _view_has_images(messages: List[Dict[str, Any]]) -> bool:
        for m in messages or []:
            content = m.get("content")
            if isinstance(content, list) and any(
                isinstance(p, dict) and (p.get("type") == "image_url" or "image_url" in p)
                for p in content
            ):
                return True
        return False

    @staticmethod
    def _strip_view_images(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for m in messages or []:
            msg = dict(m)
            msg.pop("_meta", None)
            content = msg.get("content")
            if isinstance(content, list):
                texts = []
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        texts.append(part["text"])
                    elif isinstance(part, dict) and (part.get("type") == "image_url" or "image_url" in part):
                        texts.append(f"[image unavailable: {part.get('_image_name') or 'image'} — "
                                     "the configured model rejected vision input]")
                msg["content"] = "\n".join(texts)
            out.append(msg)
        return out

    def _vision_adapter(self) -> Optional[Any]:
        """Adapter for ``cfg.vision_model`` (built lazily; None when unset).

        A separate vision-capable model used ONLY for turns that carry images,
        so a text-only chat model (e.g. NVIDIA NIM's qwen) can still "see"
        attachments. For NVIDIA, an unset vision_model falls back to a known
        vision-capable NIM model; if that endpoint also refuses, the normal
        strip-and-retry fallback answers the turn as text.
        """
        name = str(getattr(self.cfg, "vision_model", "") or "").strip()
        if not name and (self.cfg.provider or "").strip().lower() == "nvidia":
            from .llm.provider import DEFAULT_NVIDIA_VISION_MODEL
            name = DEFAULT_NVIDIA_VISION_MODEL
        if not name:
            return None
        if self._vision_llm_adapter is not None and self._vision_llm_built_for == name:
            return self._vision_llm_adapter
        try:
            from dataclasses import replace as _replace
            vcfg = _replace(self.cfg, model=name)
            vcfg._explicit.add("model")
            adapter = create_llm(vcfg)
        except Exception:
            return None  # unbuildable: fall through to the main model
        self._vision_llm_adapter = adapter
        self._vision_llm_built_for = name
        return adapter

    def _active_llm(self, messages: List[Dict[str, Any]]) -> Any:
        """Adapter for this call: the vision model when images are attached.

        A configured vision model (cfg.vision_model, or the NVIDIA default)
        wins whenever the turn carries images: OpenAI-compatible adapters
        declare ``supports_vision = True`` blanket-style (the endpoint only
        accepts image parts for vision-capable models), so that flag must not
        short-circuit the dedicated vision routing. Otherwise the main model
        handles everything (including the stripped-image retry).
        """
        if self._vision_rejected:
            return self.llm
        if self._view_has_images(messages):
            adapter = self._vision_adapter()
            if adapter is not None and adapter is not self.llm:
                return adapter
        return self.llm

    def _chat_once(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
                   num_predict: Optional[int], reasoning: Optional[str],
                   on_token: Optional[Callable[[str], None]]) -> LLMReply:
        llm = self._active_llm(messages)
        self._last_chat_llm = llm  # web layer uses this to surface vision routing
        overrides: Dict[str, Any] = {}
        if num_predict:
            overrides["num_predict"] = num_predict
        if reasoning:
            overrides["reasoning"] = reasoning
        supported = {k: v for k, v in overrides.items() if self._llm_accepts(k)}
        if on_token is not None and getattr(llm, "supports_streaming", False):
            self._last_chat_streamed = True
            stream_kwargs: Dict[str, Any] = dict(supported)
            if self._on_reasoning is not None and self._llm_accepts("on_reasoning"):
                stream_kwargs["on_reasoning"] = self._on_reasoning
            if self._on_stats is None:
                return llm.chat_stream(messages, tools, on_token=on_token, **stream_kwargs)
            return llm.chat_stream(messages, tools, on_token=on_token,
                                   on_stats=self._on_stats, **stream_kwargs)
        if supported:
            return llm.chat(messages, tools, **supported)
        return llm.chat(messages, tools)

    def _chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
                  num_predict: Optional[int] = None, reasoning: Optional[str] = None) -> LLMReply:
        self._last_chat_streamed = False
        if self._on_reply:
            self._on_reply()
        emitted = {"n": 0}

        def _forward(tok: str) -> None:
            emitted["n"] += 1
            if self._on_token is not None:
                self._on_token(tok)

        try:
            return self._chat_once(messages, tools, num_predict, reasoning,
                                   _forward if self._on_token is not None else None)
        except LLMError as exc:
            # Vision fallback: exactly once, only before any token streamed
            # (a replay after partial output would duplicate the prefix), and
            # only for errors an image plausibly caused — a 429/503 storm or a
            # network failure must not permanently disable vision.
            err = str(exc).lower()
            image_plausible = any(k in err for k in (
                "image", "vision", "multimodal", "safety screening",
                "content part", "unsupported content", "invalid content", "400",
            ))
            if (self._vision_rejected or emitted["n"] or not image_plausible
                    or not self._view_has_images(messages)):
                raise
            self._vision_rejected = True
            try:
                self.llm.supports_vision = False
            except Exception:
                pass
            self.ctx.note("vision", "rejected_stripped")
            self._last_chat_streamed = False
            return self._chat_once(self._strip_view_images(messages), tools,
                                   num_predict, reasoning,
                                   _forward if self._on_token is not None else None)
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
        raw_soft = int(getattr(self.cfg, "soft_steps_per_turn", 0) or 0)
        soft_steps = raw_soft if 0 < raw_soft < self.cfg.max_steps_per_turn else 0
        checkpoint_interval = max(1, int(getattr(self.cfg, "goal_checkpoint_interval", 8) or 8))
        stall_limit = max(2, int(getattr(self.cfg, "goal_stall_steps", 8) or 8))
        goal_loop_on = bool(getattr(self.cfg, "enable_goal_loop", True))
        step_fail_nudge = max(2, int(getattr(self.cfg, "step_failure_nudge_threshold", 2) or 2))
        max_premature_checks = max(0, int(getattr(self.cfg, "max_premature_finish_checks", 1)))
        max_pivots = max(0, int(getattr(self.cfg, "max_loop_pivots", 2)))
        pivot_reflection = bool(getattr(self.cfg, "loop_pivot_reflection", True))
        steps, free_bookkeeping, empties, thinking_retries, ephemeral = 0, 0, 0, 0, None
        stalled = 0
        narrated = 0
        premature_retries = 0
        pivots_used = 0
        last_newly_blocked = 0
        last_step_nudge_streak = 0
        turn_mutations = 0
        retry_budget: Optional[int] = None
        retry_effort: Optional[str] = None
        loop: Dict[str, Any] = {}
        self._loop_stop = False
        self._terminal_attempts: List[str] = []
        try:
            while True:
                if steps >= self.cfg.max_steps_per_turn:
                    self._record_turn_outcome("step_limit", "step limit reached", steps)
                    return self._wrap_up("step limit reached")
                steps += 1
                self.state.step = steps
                self.state.max_steps = self.cfg.max_steps_per_turn
                self.state.soft_steps = soft_steps
                self.state.steps_since_progress = stalled
                if goal_loop_on and ephemeral is None:
                    health = self.state.recent_step_health()
                    unprod = int(health.get("consecutive_unproductive") or 0)
                    if unprod == 0:
                        last_step_nudge_streak = 0
                    elif unprod >= step_fail_nudge and unprod >= last_step_nudge_streak + step_fail_nudge:
                        last_step_nudge_streak = unprod
                        ephemeral = self._step_health_prompt(health)
                        self.ctx.note(
                            "agent", "step_health_nudge",
                            steps=steps, consecutive_unproductive=unprod,
                            last_outcome=health.get("last_outcome"),
                        )
                if (
                    ephemeral is None
                    and soft_steps > 0
                    and steps >= soft_steps
                    and (
                        steps == soft_steps
                        or (steps - soft_steps) % checkpoint_interval == 0
                        or stalled == max(2, stall_limit // 2)
                        or stalled == stall_limit
                    )
                ):
                    # Escalation only: a stalled turn is nudged harder, never
                    # wrapped up early. Termination stays with the hard cap,
                    # loop-stop, or the model finishing (premature guard).
                    ephemeral = self._goal_check_prompt(
                        steps, self.cfg.max_steps_per_turn, soft_steps, stalled, stall_limit,
                        turn_mutations=turn_mutations,
                        escalated=stalled >= stall_limit,
                    )
                if ephemeral is None and soft_steps > 0 and steps == 4 and not self.state.plan:
                    # Multi-step turn with still no plan: one nudge to commit
                    # to phases so goal checks and finish guards have something
                    # concrete to reference. Skipped on fixed-cap benchmarks
                    # (soft_steps == 0 there).
                    ephemeral = (
                        "No plan exists yet and this task is taking multiple steps. "
                        "Call update_plan now with the phases for this task "
                        "(inspect -> build -> verify), then continue."
                    )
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
                        premature_retries < max_premature_checks
                        and steps < self.cfg.max_steps_per_turn
                        and self._premature_finish_reason(steps, soft_steps, last_newly_blocked)
                    ):
                        # The model wants to end the turn with prose while the
                        # goal is not verifiably done (unchecked plan items, a
                        # just-blocked repeat with no progress since, or past
                        # the soft budget). Give it exactly one verification
                        # chance; a second prose reply is accepted as final.
                        premature_retries += 1
                        ephemeral = self._premature_finish_prompt(
                            steps, soft_steps, last_newly_blocked
                        )
                        self.ctx.note(
                            "agent", "premature_finish_guard",
                            attempt=premature_retries, steps=steps,
                            preview=clip(content, 120),
                        )
                        self._save()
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
                    health_end = self.state.recent_step_health()
                    if health_end.get("all_milestones_completed"):
                        self._record_turn_outcome("goal_completed", "all milestones completed", steps)
                    elif (self.state.goal or {}).get("status") == "blocked":
                        self._record_turn_outcome("blocked", "one or more milestones marked blocked/failed", steps)
                    else:
                        self._record_turn_outcome("completed", "final response delivered", steps)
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
                term_state = loop.get("__tracker__")
                loop_trigger_kind = ""
                loop_trigger_reason = ""
                loop_trigger_attempts: List[str] = []
                if isinstance(term_state, dict) and term_state.get("terminal_reason"):
                    loop_trigger_kind = "terminal_ledger"
                    loop_trigger_reason = str(term_state["terminal_reason"])
                    loop_trigger_attempts = list(term_state.get("terminal_attempts") or [])
                elif self._loop_stop:
                    loop_trigger_kind = "loop_stop"
                    loop_trigger_reason = "the same call kept repeating without progress"
                if loop_trigger_kind:
                    if pivots_used < max_pivots and steps + 2 <= self.cfg.max_steps_per_turn:
                        pivots_used += 1
                        ephemeral = self._run_approach_pivot(
                            loop_trigger_reason,
                            loop_trigger_attempts,
                            pivots_used,
                            max_pivots,
                            loop,
                            use_reflection=pivot_reflection,
                        )
                        stalled = 0
                        last_newly_blocked = 0
                        self._save()
                        continue
                    self._terminal_attempts = loop_trigger_attempts
                    self._record_turn_outcome(loop_trigger_kind, loop_trigger_reason, steps)
                    return self._wrap_up(loop_trigger_reason)
                ran_calls = self.tool_stats["calls"] - prev_calls
                newly_blocked = self.tool_stats["blocked"] - prev_blocked
                last_newly_blocked = newly_blocked
                if newly_blocked > 0 and ephemeral is None:
                    ephemeral = (
                        "[APPROACH PIVOT] Your previous tool call was blocked for repeating without progress. "
                        "Do NOT retry a cosmetic variation of that same call. "
                        "Switch to a genuinely different approach (different tool, different parameters/scope, "
                        "or smaller incremental step) to move the goal forward."
                    )
                for _c in calls:
                    _nm = _c["function"]["name"]
                    _args = _c["function"]["arguments"]
                    if _nm in _WORKSPACE_WRITE_TOOLS or _nm in _UI_MUTATION_TOOLS or (
                        _nm in _BASH_TOOLS
                        and not self._is_read_only_bash(self._bash_command(_nm, _args))
                    ):
                        turn_mutations += 1
                tracker_state = loop.get("__tracker__")
                progress_made = bool(
                    isinstance(tracker_state, dict) and tracker_state.get("progress_made")
                )
                if progress_made:
                    stalled = 0
                elif ran_calls > 0:
                    stalled += 1
                self.state.steps_since_progress = stalled
                # No early wrap-up on stall: the [GOAL CHECK] escalation at the
                # top of the loop + per-target inspection budgets steer the
                # model instead of killing the turn mid-task.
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
        """Show an in-progress header; return True when it can be rewritten in place.

        With a TUI hook (Rich renderer) the hook owns display: no stdout
        print and no in-place rewrite, which is what used to clobber lines.
        """
        if not self.cfg.show_tools:
            return False
        if self._on_tool_start is not None:
            self._on_tool_start(name, args)
            return False
        if not color_enabled():
            return False
        print(self._tool_header("running", name, args), flush=True)
        return True

    def _tool_done(self, name: str, status: str, note: str, text: str, rewrite: bool,
                   args: Optional[Dict[str, Any]] = None) -> None:
        if not self.cfg.show_tools:
            return
        if self._on_tool_done is not None:
            # Include args: the plain path below rewrites the running header
            # with a header built without args, losing them (kept for compat).
            self._on_tool_done(name, status, note, text, args)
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
    def _canonical_path(raw: Any) -> str:
        """Canonical spelling of a path arg so `spill/x` == `…/sessions/<id>/spill/x`."""
        text = str(raw or "").strip().strip("'\"")
        m = re.search(r"/spill/([^/\s'\"]+)$", text)
        if m:
            return "spill/" + m.group(1)
        if text.startswith(("spill/", "./spill/", "/workspace/spill/")):
            return "spill/" + text.split("spill/", 1)[1].lstrip("/")
        return path_key(text) if text else text

    @staticmethod
    def _loop_key(name: str, args: Dict[str, Any]) -> str:
        """Significant-parameters key: cosmetic args never change identity.

        ``step_hint`` (a label for humans) and amount-only knobs such as
        ``context_lines``/``max_results`` are dropped, so rewording a hint or
        tweaking context size cannot reset repeat counts. Parameters that
        change *which* information is returned (path, offset/limit, pattern,
        command text) stay in the key: same file, different lines or a
        different pattern is a different key and is not redundant by itself.
        Redundancy across different keys is handled separately via output
        digests and held-line coverage in ``_finalize_call_outcome``.
        """
        if not isinstance(args, dict):
            args = {}
        if name == "bash" and isinstance(args.get("command"), str):
            cmd = re.sub(r"\s*2>(?:&1|/dev/null)\b", "", args["command"]).strip()
            cmd = re.sub(r"^pwd\s*&&\s*", "", cmd)
            if "curl" in cmd:
                # Timeout flags do not change what a probe checks; normalising
                # them stops `-m 5` / `-m 10` variants evading repeat detection.
                cmd = re.sub(r"\s--max-time\s*\S+", "", cmd)
                cmd = re.sub(r"\s--connect-timeout\s*\S+", "", cmd)
                cmd = re.sub(r"\s-m\s*\d+", "", cmd)
                cmd = re.sub(r"\s-m\d+\b", "", cmd)
            # A spill file spelled with its full session path is the same file.
            cmd = re.sub(r"\S*/spill/([^\s'\"]+)", r"spill/\1", cmd)
            # Keep the whole command (only whitespace is normalised). Different
            # targets such as `ls src` and `ls tests` must not share a key.
            cmd = re.sub(r"\s+", " ", cmd)
            return "bash:" + cmd + ":" + str(args.get("cwd", "."))
        cleaned = dict(args)
        cleaned.pop("step_hint", None)
        if name in ("search_text", "search_files"):
            cleaned.pop("context_lines", None)
            cleaned.pop("max_results", None)
        for pkey in ("path", "directory", "dir"):
            if isinstance(cleaned.get(pkey), str):
                cleaned[pkey] = IntelligentAgent._canonical_path(cleaned[pkey])
        return name + json.dumps(cleaned, sort_keys=True, default=str)

    @staticmethod
    def _candidate_files(command: str) -> List[str]:
        """Explicit file paths mentioned in a bash command (globs kept as-is).

        Route-like tokens (``"/api/chat"`` inside a grep pattern) are not
        files: a leading-slash token counts only if it exists on disk, lives
        under ``/tmp/``, or names a file by extension. Without this filter a
        grep like ``grep "/api/chat" server.py`` looks like it touches two
        files and evades single-target coverage accounting.
        """
        out: List[str] = []
        for tok in re.findall(r"'([^']+)'|\"([^\"]+)\"|([^\s|;&<>]+)", command or ""):
            raw = next(g for g in tok if g)
            raw = raw.strip().rstrip(",")
            if not raw or raw.startswith(("-", "http://", "https://", "/dev/")):
                continue
            has_ext = bool(re.search(r"\.[A-Za-z0-9]{1,8}$", raw))
            if raw.startswith("/") and not has_ext and not raw.startswith("/tmp/") \
                    and not os.path.exists(raw):
                continue  # route/URL fragment, not a filesystem path
            if "/" in raw or has_ext:
                canon = IntelligentAgent._canonical_path(raw)
                if canon not in out:
                    out.append(canon)
        return out

    def _single_file_candidate(self, cmd: str) -> Optional[str]:
        """The one concrete file a bash command operates on, if unambiguous."""
        files = []
        for cand in self._candidate_files(cmd):
            if "*" in cand or "?" in cand:
                continue
            if re.search(r"\.[A-Za-z0-9]{1,8}$", cand) or os.path.isfile(self._resolve_tracked(cand)):
                if cand not in files:
                    files.append(cand)
        return files[0] if len(files) == 1 else None

    def _resolve_tracked(self, raw: str) -> str:
        """Absolute on-disk path for tracker ops (handles the spill/ alias)."""
        try:
            return self.tools.context.resolve(raw)
        except Exception:
            return os.path.abspath(raw)

    @staticmethod
    def _file_lines_version(path: str) -> tuple[Optional[str], Optional[int]]:
        version = file_version(path)
        if version is None or not os.path.isfile(path) or os.path.getsize(path) > 5_000_000:
            return version, None
        try:
            n = 0
            last = b""
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    n += chunk.count(b"\n")
                    last = chunk[-1:]
            if last and last != b"\n":
                n += 1
            return version, n
        except OSError:
            return version, None

    def _in_workspace(self, resolved: str) -> bool:
        """Whether a resolved path belongs under the workspace root (excluding session store)."""
        try:
            abs_res = os.path.abspath(resolved)
            cwd = os.path.abspath(os.getcwd())
            if os.path.commonpath([cwd, abs_res]) != cwd:
                return False
            store_dir = getattr(self.store, "dir", None)
            if store_dir:
                abs_store = os.path.abspath(store_dir)
                if os.path.commonpath([abs_store, abs_res]) == abs_store:
                    return False
            return True
        except ValueError:
            return False

    def _turn_range_key(self, raw: str, version: Optional[str] = None) -> tuple[str, str, int]:
        """Key for lines surfaced *this turn* for a file at a given version & eviction epoch.

        Coverage/redundancy is judged against what this turn has already
        shown the model — not against the persistent FileTracker, whose
        ranges survive across turns (and may outlive the actual prompt
        copies after clearing/compaction). Including eviction_epoch ensures
        that once OutputClearStrategy evicts a file's read output, re-reading
        via any tool (read_file, sed, cat, search_text) is never falsely blocked.
        """
        resolved = self._resolve_tracked(raw)
        ver = file_version(resolved) if version is None else version
        return (resolved, ver or "", self.files.eviction_epoch(resolved))

    @staticmethod
    def _register_turn_ranges(tracker: Dict[str, Any], key: tuple,
                              ranges: List[List[int]]) -> None:
        if not ranges:
            return
        store = tracker.setdefault("turn_ranges", {})
        store[key] = merge_ranges(list(store.get(key) or []) + [list(r) for r in ranges])

    @staticmethod
    def _ranges_cover(held: List[List[int]], start: int, end: int) -> bool:
        if start > end:
            return False
        cur = start
        for a, b in sorted(held):
            if a > cur:
                return False
            cur = max(cur, b + 1)
            if cur > end:
                return True
        return cur > end

    def _requested_ranges(self, name: str, args: Any, cmd: str) -> List[tuple[str, int, int]]:
        """Explicit (file, start, end) ranges a read-like call asks for, if parseable."""
        out: List[tuple[str, int, int]] = []
        if name == "read_file" and isinstance(args, dict) and args.get("path"):
            try:
                off = max(1, int(args.get("offset") or 1))
                lim = args.get("limit")
                lim = int(lim) if lim is not None else int(self.cfg.read_default_lines or 450)
            except (TypeError, ValueError):
                return out
            _v, total = self._file_lines_version(self._resolve_tracked(str(args["path"])))
            end = off + max(1, lim) - 1
            if total is not None:
                end = min(end, total)
            out.append((str(args["path"]), off, end))
            return out
        if name in _BASH_TOOLS and cmd:
            # Parse per command segment: compound commands such as
            # `cat a.txt; echo ---; sed -n 1,80p b.txt` must attribute each
            # range to the file in its own segment, not the first candidate
            # in the whole string. Heuristic split (quoted `|` alternations
            # in grep patterns can over-split, but grep segments yield no
            # requested ranges anyway).
            segments = re.split(r"\s*(?:&&|\|\||;|\|)\s*", cmd)
            for seg in segments:
                seg_files = [f for f in self._candidate_files(seg)
                             if "*" not in f and "?" not in f]
                if not seg_files:
                    continue
                target = seg_files[0]
                m = re.search(r"\bsed\s+-n\s+'?\"?(\d+)(?:,(\d+|\$))?p\b", seg)
                if m:
                    start = int(m.group(1))
                    end_s = m.group(2)
                    _v, total = self._file_lines_version(self._resolve_tracked(target))
                    if end_s in (None, "$"):
                        end = total if end_s == "$" and total else start
                    else:
                        end = int(end_s)
                    if total:
                        end = min(end, total)
                    out.append((target, start, max(start, end)))
                    continue
                m = re.search(r"\bhead\s+(?:-n\s+|\-)(\d+)\b", seg)
                if m:
                    _v, total = self._file_lines_version(self._resolve_tracked(target))
                    end = int(m.group(1))
                    if total:
                        end = min(end, total)
                    out.append((target, 1, end))
                    continue
                m = re.search(r"\btail\s+(?:-n\s+|\-)?(\d+)\b", seg)
                if m:
                    _v, total = self._file_lines_version(self._resolve_tracked(target))
                    if total:
                        out.append((target, max(1, total - int(m.group(1)) + 1), total))
                    continue
                if re.search(r"\bcat\b", seg) and not re.search(r"\bcat\b[^|;&]*>", seg):
                    for f in seg_files:
                        _v, total = self._file_lines_version(self._resolve_tracked(f))
                        if total:
                            out.append((f, 1, total))
                    continue
        return out

    @staticmethod
    def _output_line_numbers(text: str) -> List[int]:
        """Line numbers explicitly shown in tool output (grep/search/read formats)."""
        nums: List[int] = []
        for ln in (text or "").splitlines():
            m = re.match(r"\s*(\d+)[|:]", ln) or re.search(r":(\d+)[:|]", ln) or re.match(r".*-(\d+)-", ln)
            if m:
                nums.append(int(m.group(1)))
            if len(nums) >= 200:
                break
        return nums

    @classmethod
    def _coarse_target(cls, name: str, args: Any, cmd: str) -> str:
        """What a call is *about*, regardless of tool spelling or exact parameters."""
        if not isinstance(args, dict):
            args = {}
        if name == "search_text":
            return "search_text:" + cls._canonical_path(args.get("path") or ".") + ":" + str(args.get("pattern") or "")
        if name == "view_image" and args.get("path"):
            base_img = "image:" + cls._canonical_path(args["path"])
            if args.get("w") and args.get("h"):
                cspace = str(args.get("coord_space") or "pixels").strip().lower()
                return f"{base_img}:{args.get('x', 0)},{args.get('y', 0)},{args.get('w', 0)},{args.get('h', 0)},{cspace}"
            return base_img
        if name in ("read_file", "write_file", "edit_file") and args.get("path"):
            return "file:" + cls._canonical_path(args["path"])
        if name == "search_files":
            return "search:" + cls._canonical_path(args.get("path") or args.get("directory") or ".") + ":" + str(args.get("pattern") or "")
        if name == "list_files":
            return "dir:" + cls._canonical_path(args.get("directory") or args.get("path") or ".")
        if name == "fetch_url":
            return "url:" + str(args.get("url") or "")
        if name == "web_search":
            return "web:" + " ".join(str(args.get("query") or "").split()).lower()
        if name in _BASH_TOOLS:
            files = cls._candidate_files(cmd)
            if files:
                return "file:" + "|".join(files)
            norm = re.sub(r"\s+", " ", (cmd or "").strip())[:160]
            return "bash:" + norm
        return name

    @staticmethod
    def _bash_command(name: str, args: Any) -> str:
        if not isinstance(args, dict) or name not in _BASH_TOOLS:
            return ""
        raw = args.get("command") if name == "bash" else args.get("script")
        return raw if isinstance(raw, str) else ""

    @staticmethod
    def _strip_quoted(command: str) -> str:
        """Blank same-line quoted spans so `>`/keywords inside strings or
        sed replacements don't look like shell operators."""
        return re.sub(r"'[^'\n]*'|\"[^\"\n]*\"", "''", command or "")

    @staticmethod
    def _is_inspect_bash(command: str) -> bool:
        """Whether a bash command performs read-only inspection without writes/mutations."""
        cmd = (command or "").strip()
        if not cmd or not _INSPECT_BASH_RE.match(cmd):
            return False
        stripped = IntelligentAgent._strip_quoted(_SHELL_FD_REDIR_RE.sub("", cmd))
        return not _SHELL_MUTATION_RE.search(stripped)

    @staticmethod
    def _is_python_read_probe(command: str) -> bool:
        """Whether a python3 -c/heredoc command only reads files and prints.

        Models often probe a file with `python3 - <<EOF … open('x').read() …`.
        That is inspection, not a mutation: classifying it read-only lets
        repeat/coverage accounting see it (and lets bash-read registration
        record what it showed). The check is conservative: any write-shaped
        marker (write_text/.write(/write-mode open/os mutation/subprocess)
        disqualifies it, as does any shell mutation in the unquoted code.
        """
        cmd = command or ""
        if not re.search(r"\bpython3?\s+(?:-c\b|-\s*<<|<<)", cmd):
            return False
        if re.search(r"open\s*\([^)]*['\"][wax+]", cmd):
            return False
        code = IntelligentAgent._strip_quoted(cmd)
        if re.search(r"\b(?:write_text|write_bytes|os\.remove|os\.rename|os\.mkdir|os\.rmdir|"
                     r"shutil|subprocess|os\.system|exec\s*\(|eval\s*\()", code):
            return False
        if re.search(r"\.write\s*\(", code):
            return False
        stripped = IntelligentAgent._strip_quoted(_SHELL_FD_REDIR_RE.sub("", cmd))
        if _SHELL_MUTATION_RE.search(stripped):
            return False
        return bool(re.search(r"\bopen\s*\(|\bread_text\s*\(|\.read\s*\(", code))

    @staticmethod
    def _is_read_only_bash(command: str) -> bool:
        """Read-only bash: classic inspect verbs, or a python read probe."""
        return IntelligentAgent._is_inspect_bash(command) or IntelligentAgent._is_python_read_probe(command)

    @classmethod
    def _bash_reads_file(cls, cmd: str, path: str) -> bool:
        """Whether this bash command actually reads ``path`` (vs merely
        mentioning it in a ps/grep pattern, curl URL, or echo text)."""
        if cls._is_python_read_probe(cmd) and path in cls._candidate_files(cmd):
            return True
        target = cls._canonical_path(path)
        for seg in re.split(r"\s*(?:&&|\|\||;|\|)\s*", cmd or ""):
            vm = re.match(r"\s*(cat|sed|head|tail|grep|rg|awk)\b", seg)
            if not vm:
                continue
            # Unquoted tokens only: a quoted grep *pattern* that happens to
            # look like a filename (`grep -E "server.py"` over ps output)
            # is not a read of that file. Quoted filenames still count for
            # cat/sed/head/tail, whose argument is the file itself.
            if target in cls._candidate_files(cls._strip_quoted(seg)):
                return True
            if vm.group(1) in ("cat", "sed", "head", "tail") and target in cls._candidate_files(seg):
                return True
        return False

    @staticmethod
    def _is_noop_env_probe(command: str, output: str) -> bool:
        """Whether a bash command only probed env state or ran a no-op package check."""
        cmd = (command or "").strip()
        if not cmd:
            return False
        if _NOOP_ENV_PROBE_RE.match(cmd):
            return True
        if _PIP_INSTALL_RE.search(cmd) and "Successfully installed" not in (output or ""):
            return True
        return False

    @staticmethod
    def _bash_modifies_files(command: str, output: str) -> bool:
        """Whether a passing bash command actually wrote files or installed packages."""
        cmd = (command or "").strip()
        if not cmd or IntelligentAgent._is_read_only_bash(cmd) or IntelligentAgent._is_noop_env_probe(cmd, output):
            return False
        stripped = IntelligentAgent._strip_quoted(_SHELL_FD_REDIR_RE.sub("", cmd))
        return bool(_SHELL_MUTATION_RE.search(stripped))

    @staticmethod
    def _normalize_bash_output(text: str) -> str:
        """Strip transient noise (durations, timestamps, hex pointers, ps PIDs) from bash outputs."""
        norm = re.sub(r"\|\s*\d+(?:\.\d+)?s\s*\|", "|", text)
        norm = re.sub(r"(\b(?:in|after|took|elapsed)\s+)\d+(?:\.\d+)?\s*(?:ms|s)\b", r"\1<DUR>", norm, flags=re.I)
        norm = re.sub(
            r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b",
            "<TS>",
            norm,
        )
        norm = re.sub(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b", "<TIME>", norm)
        norm = re.sub(
            r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}\b",
            "<DATETIME>",
            norm,
        )
        norm = re.sub(r"\bload average:\s*[\d.,\s]+", "load average: <LOAD>", norm)
        norm = re.sub(r"\bup\s+\d+\s+(?:min|days?|hours?)\b", "up <UP>", norm)
        norm = re.sub(r"\b0x[0-9a-fA-F]{6,}\b", "<HEX>", norm)
        norm = re.sub(r"(?i)\b(pid\s*[=:]\s*)\d+", r"\1<PID>", norm)
        norm = re.sub(r"/proc/\d+/", "/proc/<PID>/", norm)
        if re.search(r"(?m)^\s*(?:\S+\s+){0,2}PID\b", norm):
            pid_col: Optional[int] = None
            out_lines: List[str] = []
            for ln in norm.splitlines():
                if not ln.strip() or ln.strip() == "---":
                    pid_col = None
                    out_lines.append(ln)
                    continue
                if re.match(r"^\s*(?:\S+\s+){0,2}PID\b", ln):
                    toks = ln.split()
                    pid_col = toks.index("PID") if "PID" in toks else 0
                    out_lines.append(ln)
                    continue
                if pid_col is not None:
                    ln = re.sub(
                        rf"^(\s*(?:\S+\s+){{{pid_col}}})\d+(?=\s|$)",
                        r"\1<PID>",
                        ln,
                    )
                out_lines.append(ln)
            norm = "\n".join(out_lines)
        return norm

    @staticmethod
    def _result_digest(name: str, text: str) -> str:
        norm = IntelligentAgent._normalize_bash_output(text) if name in _BASH_TOOLS else text
        return hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()

    @staticmethod
    def _error_signature(name: str, text: str) -> str:
        """Compute a normalized signature of the failing error core across varying args/flags."""
        norm = IntelligentAgent._normalize_bash_output(text) if name in _BASH_TOOLS else text
        norm = re.sub(r'(File "[^"]+", line )\d+', r"\1<N>", norm)
        lines = [ln.strip() for ln in norm.splitlines() if ln.strip()]
        if len(lines) > 1 and lines[0].startswith("[bash exit "):
            lines = lines[1:]
        tail = "\n".join(lines[-6:])
        return hashlib.sha1(f"{name}:{tail}".encode("utf-8", "replace")).hexdigest()

    @staticmethod
    def _is_empty_inspect_output(name: str, command: str, res: ToolResult) -> bool:
        """Whether a read-only/inspection call returned empty output."""
        if not res.ok:
            return False
        if (getattr(res, "meta", None) or {}).get("benign_exit1"):
            return False
        if name not in _READ_ONLY_TOOLS and not (
            name in _BASH_TOOLS and IntelligentAgent._is_read_only_bash(command)
        ):
            return False
        body = (res.text or "").strip()
        if name == "bash" and body.startswith("[bash "):
            _, _, body = body.partition("\n")
            body = body.strip()
        return body in ("", "(no output)", "The output of the OS is empty.")

    @staticmethod
    def _detect_oscillation(window: List[tuple[str, int, str, int]]) -> tuple[int, int]:
        """Return ``(cycles, period)`` if consecutive turns end in a period-2 or period-3 loop."""
        n = len(window)
        best_cycles, best_period = 1, 0
        for period in (2, 3):
            if n < period * 2:
                continue
            pattern = window[-period:]
            pat_keys = [(k, e, d) for k, e, d, *_ in pattern]
            if len(set(pat_keys)) <= 1:
                continue
            # Require at least two distinct turns in one cycle so parallel calls in one turn aren't flagged at 2x.
            if len({t for _, _, _, t, *_ in pattern}) <= 1:
                continue
            cycles = 1
            pos = n - period
            while pos - period >= 0:
                chunk = window[pos - period:pos]
                if [(k, e, d) for k, e, d, *_ in chunk] != pat_keys:
                    break
                cycles += 1
                pos -= period
            if cycles >= 2 and cycles > best_cycles:
                best_cycles, best_period = cycles, period
        return best_cycles, best_period

    @staticmethod
    def _clear_loop_keys(loop: Dict[str, Any]) -> None:
        """Reset cached repeat counts while preserving the structured tracker bucket."""
        tracker = loop.get("__tracker__")
        loop.clear()
        if isinstance(tracker, dict):
            for slot in ("blocked_keys", "window", "param_counts", "target_last",
                         "target_digest", "target_redundant", "turn_ranges"):
                bucket = tracker.get(slot)
                if bucket is not None:
                    bucket.clear()
            ledger = tracker.get("result_ledger")
            if isinstance(ledger, dict):
                for lk in [k for k, ent in ledger.items() if ent.get("kind") == "digest"]:
                    ledger.pop(lk, None)
            loop["__tracker__"] = tracker

    def _unchecked_plan_items(self) -> List[str]:
        if self.state.goal.get("milestones"):
            return [
                f"[{m['id']}:{m['status']}] {m['text']}"
                for m in self.state.pending_milestones()
            ]
        if not self.state.plan:
            return []
        return [
            ln.strip() for ln in self.state.plan.splitlines()
            if re.match(r"^\s*(?:[-*]|\d+\.)\s+\[\s\]", ln)
        ]

    def _step_health_prompt(self, health: Dict[str, Any]) -> str:
        """Non-deterministic step-level recovery nudge when recent steps fail, block, or no-op."""
        consec = int(health.get("consecutive_unproductive") or 0)
        parts = [
            f"[STEP CHECK · {consec} consecutive unproductive step(s)]",
            "Your recent steps failed, were blocked, or made no progress. Do NOT repeat the same failing call or pattern.",
            "Choose a different strategy now: try an alternative tool/method, inspect the root cause, or — if a milestone is genuinely unachievable — call mark_milestone(mark_id=..., mark_status='blocked', evidence='...') and explain clearly.",
        ]
        recent = health.get("recent") or []
        if recent:
            lines = []
            for entry in recent[-4:]:
                delta = f" — {entry['delta']}" if entry.get("delta") else ""
                tgt = f"({entry['target']})" if entry.get("target") else ""
                lines.append(f"- S{entry['step']} {entry['tool']}{tgt}: [{entry['outcome']}]{delta}")
            parts.append("Recent step outcomes:\n" + "\n".join(lines))
        pending = self._unchecked_plan_items()
        if pending:
            parts.append("Pending milestones:\n" + "\n".join(pending[:5]))
        return "\n".join(parts)

    def _premature_finish_reason(self, steps: int, soft_steps: int, last_newly_blocked: int) -> Optional[str]:
        """Why a prose final answer should not be accepted yet, or None to accept it."""
        health = self.state.recent_step_health()
        if health.get("all_milestones_completed") and last_newly_blocked == 0 and not health.get("has_unresolved_failure"):
            return None
        pending = self._unchecked_plan_items()
        if pending:
            return f"{len(pending)} plan item(s) are still unchecked"
        if last_newly_blocked > 0:
            return "the last step's tool call(s) were loop-blocked with no progress since"
        if (
            bool(getattr(self.cfg, "enable_goal_loop", True))
            and health.get("has_unresolved_failure")
            and int(health.get("consecutive_unproductive") or 0) >= max(2, int(getattr(self.cfg, "step_failure_nudge_threshold", 2) or 2))
        ):
            return "recent steps failed repeatedly without resolution or explicit blocker status"
        if soft_steps > 0 and steps >= soft_steps:
            return f"the turn is past the soft step budget ({steps}/{soft_steps})"
        return None

    def _premature_finish_prompt(self, steps: int, soft_steps: int, last_newly_blocked: int) -> str:
        """Verification ephemeral shown instead of accepting a premature final answer."""
        reason = self._premature_finish_reason(steps, soft_steps, last_newly_blocked) or "goal not verified"
        parts = [
            "[VERIFY BEFORE FINISHING]",
            f"You tried to give a final answer, but it is not acceptable yet: {reason}.",
            "Inspection or research alone is not completion when the request asks to build, create, fix, or edit something.",
            "If any deliverable is missing or unverified, continue NOW with the highest-value tool call toward it "
            "(or mark an unachievable milestone via mark_milestone with mark_status='blocked' and evidence). "
            "Only if every deliverable is complete and verified, repeat your final answer.",
        ]
        pending = self._unchecked_plan_items()
        if pending:
            parts.append("Pending milestones / plan items:\n" + "\n".join(pending[:5]))
        touched = [
            rec for rec in self.files.records.values() if rec.created or rec.writes or rec.edits
        ]
        if touched:
            names = ", ".join(self.files._short_path(r.path) for r in touched[:5])
            parts.append(f"Files created/modified so far: {names}")
        else:
            parts.append("No files have been created or modified yet in this session.")
        goal_txt = self.state.active_goal_text(280)
        if goal_txt:
            parts.append(f"Goal: {goal_txt}")
        return "\n".join(parts)

    def _goal_check_prompt(
        self, step: int, max_steps: int, soft_steps: int, stalled: int, stall_limit: int,
        turn_mutations: int = 0, escalated: bool = False,
    ) -> str:
        """Build a zero-cost ephemeral checkpoint prompt nudging goal verification."""
        health = self.state.recent_step_health()
        parts = [
            f"[GOAL CHECK · step {step}/{max_steps} (soft budget {soft_steps})]",
        ]
        if health.get("all_milestones_completed"):
            parts.append(
                "All planned milestones are already marked completed. "
                "Stop taking extra tool calls and give your concise final answer now."
            )
        else:
            parts.extend([
                "Evaluate whether the user's goal is already complete and verified:",
                "- If DONE: only when you can name the verified deliverable/result. Reading or inspecting files does "
                "not by itself finish a request to build, create, fix, or edit something — then give your final answer.",
                "- If NOT DONE: take only the highest-value remaining action(s) (batch independent read-only inspections in parallel where helpful).",
            ])
        goal_txt = self.state.active_goal_text(280)
        if goal_txt:
            parts.append(f"Goal: {goal_txt}")
        pending = self._unchecked_plan_items()
        if pending:
            parts.append("Unchecked plan items:\n" + "\n".join(pending[:5]))
        if stalled > 0:
            parts.append(
                f"Notice: {stalled} recent step(s) surfaced nothing new "
                "(duplicates, errors, or empty results)."
            )
        if escalated:
            parts.append(
                "ESCALATED GOAL CHECK: recent steps keep surfacing nothing new. "
                "Stop inspecting files/targets you already have or that were just blocked. "
                "Your next call must create/edit the deliverable, verify a different target, "
                "or finish — repeated inspection of the same lines will be blocked."
            )
        if turn_mutations == 0 and not health.get("all_milestones_completed"):
            parts.append(
                "You have not created or modified any file yet in this turn. Inspection is not the "
                "deliverable: unless one specific unknown still blocks you, transition to building NOW — "
                "write/create the first deliverable file in your next step, then verify it."
            )
        return "\n".join(parts)

    @staticmethod
    def _is_parallel_safe(name: str, args: Any) -> bool:
        """Whether a tool call performs independent read-only work safe for worker threads."""
        if name in _READ_ONLY_TOOLS:
            return True
        if name == "bash":
            return IntelligentAgent._is_read_only_bash(IntelligentAgent._bash_command(name, args))
        return False

    @classmethod
    def _partition_call_batches(
        cls, calls: List[Dict[str, Any]]
    ) -> List[tuple[bool, List[Dict[str, Any]]]]:
        """Group contiguous distinct read-only calls into parallel batches."""
        batches: List[tuple[bool, List[Dict[str, Any]]]] = []
        current_parallel: List[Dict[str, Any]] = []
        current_keys: set[str] = set()
        for call in calls:
            name, args = call["function"]["name"], call["function"]["arguments"]
            if cls._is_parallel_safe(name, args):
                key = cls._loop_key(name, args)
                if key in current_keys:
                    batches.append((True, current_parallel))
                    current_parallel = []
                    current_keys = set()
                current_parallel.append(call)
                current_keys.add(key)
            else:
                if current_parallel:
                    batches.append((True, current_parallel))
                    current_parallel = []
                    current_keys = set()
                batches.append((False, [call]))
        if current_parallel:
            batches.append((True, current_parallel))
        return batches

    def _prescreen_call(
        self,
        call: Dict[str, Any],
        loop: Dict[str, Any],
        tracker: Dict[str, Any],
        warn_at: int,
        cap: int,
        read_cap: int,
        total_calls: int,
    ) -> Dict[str, Any]:
        """Compute loop key, epoch, pre-block status, and effective character cap for a call.

        Epoch is the target file's current version (plus the read_file
        eviction epoch), so a real file change — or a cleared read_file
        output — automatically invalidates old counts and old blocks for
        that target. Different lines of the same file keep the same epoch
        but a different loop key (offset/limit stay significant), so paging
        forward is never treated as a repeat.
        """
        name, args = call["function"]["name"], call["function"]["arguments"]
        if not isinstance(args, dict):
            args = {}
        cmd = self._bash_command(name, args)
        is_read_only = (name in _READ_ONLY_TOOLS) or (
            name in _BASH_TOOLS and self._is_read_only_bash(cmd)
        )
        if name == "read_file" and args.get("path"):
            resolved = self._resolve_tracked(str(args["path"]))
            epoch: Any = f"{file_version(resolved) or ''}:{self.files.eviction_epoch(resolved)}"
        elif name in _BASH_TOOLS:
            cands = self._candidate_files(cmd)
            if len(cands) == 1:
                resolved = self._resolve_tracked(cands[0])
                epoch = f"{file_version(resolved) or ''}:{self.files.eviction_epoch(resolved)}"
            else:
                epoch = 0
        elif name == "search_text" and args.get("path"):
            resolved = self._resolve_tracked(str(args["path"]))
            epoch = f"{file_version(resolved) or ''}:{self.files.eviction_epoch(resolved)}"
        elif name == "view_image" and args.get("path"):
            raw_img = str(args["path"]).strip()
            resolved = self.store.attachment_path(raw_img) if raw_img.startswith("attachments/") else self._resolve_tracked(raw_img)
            epoch = f"{file_version(resolved) or ''}:{self.files.eviction_epoch(resolved)}"
        else:
            epoch = 0
        key = self._loop_key(name, args)
        coarse = self._coarse_target(name, args, cmd)
        entry = loop.get(key)
        if not (isinstance(entry, list) and len(entry) >= 3 and entry[2] == epoch):
            entry = None

        # Block expiry: a block lasts a few steps for this epoch. After that
        # (or after a cleared/version-changed target) the call may run again
        # with fresh counters instead of being blocked forever.
        blocked_at = tracker["blocked_keys"].get((key, epoch))
        if blocked_at is not None and int(tracker.get("turn") or 0) - int(blocked_at) > 8:
            tracker["blocked_keys"].pop((key, epoch), None)
            tracker["param_counts"].pop((key, epoch), None)
            tracker["target_redundant"].pop((coarse, epoch), None)
            tracker["target_last"].pop(coarse, None)
            for dk in [k for k in tracker["target_digest"] if k[0] == coarse]:
                tracker["target_digest"].pop(dk, None)
            entry = None
            blocked_at = None

        # Coverage snapshot *before* execution: lines already surfaced in
        # THIS turn (turn_ranges), at the file's current version. A request
        # whose lines are all inside this turn's surfaced set is redundant
        # even if spelled with a different tool; a first-in-turn request for
        # different lines is new information however much a *previous* turn
        # read — the persistent tracker is a hint, never a block basis.
        requested = self._requested_ranges(name, args, cmd) if is_read_only else []
        turn_before: Dict[str, List[List[int]]] = {}
        for pth, _s, _e in requested:
            tkey = self._turn_range_key(pth)
            turn_before[pth] = [list(r) for r in (tracker.get("turn_ranges") or {}).get(tkey) or []]
        coverage_redundant = bool(requested) and all(
            turn_before.get(p) and self._ranges_cover(turn_before[p], s, e)
            for p, s, e in requested
        )
        single_file = self._single_file_candidate(cmd) if name in _BASH_TOOLS else None
        if not coverage_redundant and is_read_only and single_file and self._bash_reads_file(cmd, single_file):
            tkey = self._turn_range_key(single_file)
            surfaced = [list(r) for r in (tracker.get("turn_ranges") or {}).get(tkey) or []]
            turn_before.setdefault(single_file, surfaced)
            _v, total = self._file_lines_version(self._resolve_tracked(single_file))
            if surfaced and total and self._ranges_cover(surfaced, 1, total):
                # Whole file already surfaced this turn: any further look
                # (grep etc.) can only resurface lines already shown.
                coverage_redundant = True
                requested = requested or [(single_file, 1, total)]

        versions_before: Dict[str, Optional[str]] = {}
        if name in _BASH_TOOLS:
            for cand in self._candidate_files(cmd):
                versions_before[cand] = file_version(self._resolve_tracked(cand))
            if not is_read_only:
                # Also snapshot currently tracked workspace files so scripts
                # (python heredocs, sed -i, loops) that mutate files not listed
                # as bare shell tokens are recorded in FileTracker even on error.
                for rec in list(self.files.records.values()):
                    if self._in_workspace(rec.path):
                        versions_before.setdefault(rec.path, file_version(rec.path))
        if isinstance(args.get("path"), str) and name in ("read_file", "search_text", "write_file", "edit_file"):
            versions_before[args["path"]] = file_version(self._resolve_tracked(args["path"]))

        pre_blocked = False
        pre_count = 0
        pre_reason = ""
        if blocked_at is not None:
            pre_blocked = True
            pre_count = (entry[0] + 1) if entry else warn_at
            pre_reason = "blocked"
        elif is_read_only and coverage_redundant and tracker["target_redundant"].get((coarse, epoch), 0) >= warn_at - 1:
            pre_blocked = True
            pre_count = int(tracker["target_redundant"].get((coarse, epoch), 0)) + 1
            pre_reason = "coverage"
        elif (is_read_only or name in _BASH_TOOLS) and entry is not None and entry[0] >= warn_at - 1:
            # For non-read-only bash, the digest count only accumulates on
            # consecutive identical results, so a count of 2 already proves
            # the next identical run would be the blocked 3rd — don't execute it.
            pre_blocked = True
            pre_count = entry[0] + 1
            pre_reason = "identical"
        elif is_read_only and (not requested or coverage_redundant):
            last_t = tracker["target_last"].get(coarse)
            if last_t and len(last_t) > 3 and last_t[3] and last_t[2] == epoch and last_t[1] >= warn_at - 1:
                pre_blocked = True
                pre_count = int(last_t[1]) + 1
                pre_reason = "identical"

        effective_cap = read_cap if (total_calls > 1 and is_read_only) else cap
        return {
            "call": call,
            "name": name,
            "args": args,
            "cmd": cmd,
            "is_read_only": is_read_only,
            "epoch": epoch,
            "key": key,
            "coarse": coarse,
            "entry": entry,
            "pre_blocked": pre_blocked,
            "pre_count": pre_count,
            "pre_reason": pre_reason,
            "coverage_redundant": coverage_redundant,
            "requested_ranges": requested,
            "turn_before": turn_before,
            "single_file": single_file,
            "versions_before": versions_before,
            "cap": effective_cap,
            "rewrite": False,
        }

    def _read_file_offset_hint(self, name: str, args: Dict[str, Any]) -> str:
        """Diagnostic hint when read_file omits offset on a partially-read multi-page file."""
        if name != "read_file" or not isinstance(args, dict) or not args.get("path"):
            return ""
        if args.get("offset") is not None:
            return ""
        resolved = self._resolve_tracked(str(args["path"]))
        rec = self.files.get(resolved)
        if rec is None or not rec.reads or not rec.lines:
            return ""
        first_end = rec.reads[0][1]
        if first_end >= rec.lines:
            return ""
        held = ", ".join(f"{a}-{b}" for a, b in rec.reads[:4])
        next_off = first_end + 1
        return (
            f" Hint: you omitted 'offset' (defaulting to 1). Lines {held} of {rec.lines} "
            f"are already read — pass offset={next_off} to read the next unread section."
        )

    def _finalize_call_outcome(
        self,
        item: Dict[str, Any],
        res: Optional[ToolResult],
        loop: Dict[str, Any],
        tracker: Dict[str, Any],
        turn_id: int,
        warn_at: int,
        stop_at: int,
    ) -> None:
        """Apply loop detection, progress tracking, stats, and context updates for one call."""
        call = item["call"]
        name = item["name"]
        args = item["args"]
        cmd = item["cmd"]
        is_read_only = item["is_read_only"]
        epoch = item["epoch"]
        key = item["key"]
        coarse = item.get("coarse") or name
        entry = item["entry"]
        rewrite = item["rewrite"]

        blocked = False
        stop_hit = False
        partial_mutation = False
        changed_candidates: List[tuple[str, Optional[str], str]] = []
        file_mutated = False
        noop_probe = False
        empty_inspect = False
        offset_hint = self._read_file_offset_hint(name, args)
        if item["pre_blocked"]:
            count = item["pre_count"]
            prev_digest = entry[1] if entry else ""
            loop[key] = [count, prev_digest, epoch]
            tracker["blocked_keys"].setdefault((key, epoch), turn_id)
            tracker["window"].append((key, epoch, prev_digest, turn_id, False))
            del tracker["window"][:-24]
            blocked = True
            stop_hit = count >= stop_at
            if item.get("pre_reason") == "coverage":
                tkey = (coarse, epoch)
                tracker["target_redundant"][tkey] = int(tracker["target_redundant"].get(tkey, 0)) + 1
                count = int(tracker["target_redundant"][tkey])
                stop_hit = count >= stop_at
                res = ToolResult(
                    f"[loop-guard BLOCKED] You already hold these lines of {coarse.split(':', 1)[-1]} "
                    f"in context and have inspected it redundantly {count} times without modifying it. "
                    f"Act on what you have: edit/write that file (or inspect a different target). "
                    f"Reading different lines of the file is fine; repeating lines you already hold is not."
                    f"{offset_hint}",
                    ok=False,
                )
            else:
                res = ToolResult(
                    f"[loop-guard BLOCKED] You already ran {name} with identical results {count} times "
                    f"without modifying files. The identical output is already in the conversation above — "
                    f"act on it now: take the next step toward the goal with a different call (or edit/create "
                    f"the deliverable). Only finalize if the goal's deliverables are complete and verified."
                    f"{offset_hint}",
                    ok=False,
                )
        else:
            assert res is not None
            digest = self._result_digest(name, res.text)
            noop_probe = name in _BASH_TOOLS and self._is_noop_env_probe(cmd, res.text)
            workspace_mutated = res.ok and (
                name in _WORKSPACE_WRITE_TOOLS
                or (name in _BASH_TOOLS and not self._is_read_only_bash(cmd) and not noop_probe)
            )
            # Real mutation = a candidate file's version actually changed
            # during this call (even if a trailing command in the same bash
            # call exited non-zero — partial mutations must still be recorded
            # so FileTracker never emits phantom 'CHANGED outside your edits').
            real_file_mutated = False
            if name in _BASH_TOOLS:
                for cand, before_v in (item.get("versions_before") or {}).items():
                    resolved_c = self._resolve_tracked(cand)
                    after_v = file_version(resolved_c)
                    if after_v != before_v and after_v:
                        real_file_mutated = True
                        changed_candidates.append((cand, before_v, after_v))
                if real_file_mutated and not res.ok:
                    partial_mutation = True
            file_mutated = real_file_mutated or (
                res.ok and (
                    name in _WORKSPACE_WRITE_TOOLS
                    or (name in _BASH_TOOLS and self._bash_modifies_files(cmd, res.text))
                )
            )
            # Immediate-repeat tracking survives the mutation clear below: the
            # same mutating bash command + identical result back-to-back (e.g.
            # mkdir/cp) is a useless repeat even though mutations reset counts.
            if (
                tracker.get("last_key") == key
                and tracker.get("last_epoch") == epoch
                and tracker.get("last_digest") == digest
            ):
                immediate_repeat = int(tracker.get("last_repeat") or 0) + 1
            else:
                immediate_repeat = 1
            tracker["last_key"] = key
            tracker["last_epoch"] = epoch
            tracker["last_digest"] = digest
            tracker["last_repeat"] = immediate_repeat
            if real_file_mutated:
                if name in _BASH_TOOLS:
                    # The agent wrote these files itself (possibly via a bash
                    # heredoc script): record the new version as known so the
                    # freshness scan does not later flag it "changed outside"
                    # and instruct a pointless re-read.
                    for cand, before_v, after_v in changed_candidates:
                        resolved_c = self._resolve_tracked(cand)
                        if not self._in_workspace(resolved_c) or not os.path.isfile(resolved_c):
                            continue
                        _v, total_c = self._file_lines_version(resolved_c)
                        self.files.note_write(resolved_c, after_v, total_c,
                                              created=before_v is None, edit=False)
                self._clear_loop_keys(loop)
                entry = None

            # --- semantic redundancy accounting (new-information test) ---
            # param_count: same significant parameters again, whatever the
            # output. target_digest_count: same output for the same target
            # under any spelling/tool. coverage: requested/shown lines are
            # all already held at this file version. Different lines of the
            # same file (new ranges, new output, not held) increment none
            # of these and are never warned about.
            pkey = (key, epoch)
            # Only successful calls count toward parameter repeats: two
            # failed attempts (e.g. wrong spill-path spelling) produced no
            # information, so the eventual successful call with the same
            # canonical parameters must not be treated as a third repeat.
            param_count = int(tracker["param_counts"].get(pkey, 0)) + (1 if res.ok else 0)
            tracker["param_counts"][pkey] = param_count
            benign_exit1 = bool((getattr(res, "meta", None) or {}).get("benign_exit1"))
            target_digest_count = 0
            if is_read_only and res.ok and not benign_exit1:
                tdkey = (coarse, digest, epoch)
                target_digest_count = int(tracker["target_digest"].get(tdkey, 0)) + 1
                tracker["target_digest"][tdkey] = target_digest_count
                tracker["target_last"][coarse] = [digest, target_digest_count, epoch, True]
            coverage_redundant = bool(item.get("coverage_redundant"))
            out_line_target: Optional[str] = None
            if res.ok and is_read_only and name != "read_file":
                if name in _BASH_TOOLS:
                    single_now = item.get("single_file") or self._single_file_candidate(cmd)
                    # Mentioning a file (ps/curl/echo) is not reading it:
                    # only read-shaped commands earn output-line coverage.
                    out_line_target = single_now if single_now and self._bash_reads_file(cmd, single_now) else None
                elif name == "search_text" and isinstance(args.get("path"), str):
                    out_line_target = args["path"]
                if out_line_target and not coverage_redundant:
                    nums = self._output_line_numbers(res.text)
                    surfaced_now = (item.get("turn_before") or {}).get(out_line_target) or \
                        (tracker.get("turn_ranges") or {}).get(self._turn_range_key(out_line_target)) or []
                    if nums and surfaced_now and all(
                        self._ranges_cover(surfaced_now, n, n) for n in nums
                    ):
                        coverage_redundant = True
            target_redundant_count = 0
            if is_read_only and coverage_redundant and res.ok:
                tkey = (coarse, epoch)
                target_redundant_count = int(tracker["target_redundant"].get(tkey, 0)) + 1
                tracker["target_redundant"][tkey] = target_redundant_count
            # Register what this step actually showed, for *this turn's*
            # coverage accounting (all read spellings) and — for bash reads,
            # which tool handlers don't register — the persistent tracker.
            if res.ok and is_read_only:
                for pth, s_line, e_line in item.get("requested_ranges") or []:
                    self._register_turn_ranges(
                        tracker, self._turn_range_key(pth), [[s_line, e_line]])
                    if name != "read_file":
                        resolved_r = self._resolve_tracked(pth)
                        if self._in_workspace(resolved_r):
                            ver_r, tot_r = self._file_lines_version(resolved_r)
                            if ver_r and tot_r is not None:
                                self.files.note_read(resolved_r, s_line, e_line, tot_r, ver_r)
                if out_line_target and name != "read_file":
                    nums_now = self._output_line_numbers(res.text)[:50]
                    if nums_now:
                        self._register_turn_ranges(
                            tracker, self._turn_range_key(out_line_target),
                            [[n_line, n_line] for n_line in nums_now])
                        resolved_o = self._resolve_tracked(out_line_target)
                        if self._in_workspace(resolved_o):
                            ver_o, tot_o = self._file_lines_version(resolved_o)
                            if ver_o and tot_o is not None:
                                for n_line in nums_now:
                                    self.files.note_read(resolved_o, n_line, n_line, tot_o, ver_o)
            if res.ok and name in _WORKSPACE_WRITE_TOOLS and isinstance(args.get("path"), str):
                # Content this turn just authored/shown counts as surfaced
                # this turn (whole file for write_file, snippet for edit_file).
                resolved_w = self._resolve_tracked(args["path"])
                ver_w, tot_w = self._file_lines_version(resolved_w)
                if ver_w and tot_w:
                    if name == "write_file":
                        self._register_turn_ranges(tracker, self._turn_range_key(args["path"]), [[1, tot_w]])
                    else:
                        span = (getattr(res, "meta", {}) or {}).get("edit_span")
                        if span and len(span) == 3:
                            lo_w = max(1, int(span[0]) - 2)
                            hi_w = min(tot_w, int(span[1]) + int(span[2]) + 2)
                            self._register_turn_ranges(
                                tracker, self._turn_range_key(args["path"]), [[lo_w, max(lo_w, hi_w)]])

            last_step = tracker["window"][-1] if tracker["window"] else None
            same_prev_call = last_step is not None and last_step[0] == key and last_step[1] == epoch
            prev_count, prev_digest = (entry[0], entry[1]) if entry else (0, None)
            if is_read_only or name in self._BOOKKEEPING_TOOLS:
                count = prev_count + 1 if prev_digest == digest else 1
            else:
                # State-transition tools may revisit prior states cleanly after intermediate actions.
                count = prev_count + 1 if (same_prev_call and prev_digest == digest) else 1
            loop[key] = [count, digest, epoch]
            tracker["window"].append((key, epoch, digest, turn_id, bool(res.ok)))
            del tracker["window"][:-24]
            consec_same_key = 0
            for w_key, w_epoch, _w_digest, _w_turn, *w_rest in reversed(tracker["window"]):
                # Only informative (successful) calls count: failed attempts
                # with the same canonical key must not make the eventual
                # successful call look like the 3rd consecutive repeat.
                if w_key == key and w_epoch == epoch and (not w_rest or w_rest[0]):
                    consec_same_key += 1
                else:
                    break

            osc_cycles, osc_period = self._detect_oscillation(tracker["window"])

            empty_inspect = self._is_empty_inspect_output(name, cmd, res)
            ledger_esig: Optional[str] = None
            if not res.ok:
                esig = self._error_signature(name, res.text)
                ledger_esig = esig
                tracker["error_count"] = tracker["error_count"] + 1 if tracker["error_sig"] == esig else 1
                tracker["error_sig"] = esig
                tracker["empty_count"] = 0
            elif (
                file_mutated
                or (not is_read_only and name not in self._BOOKKEEPING_TOOLS and not noop_probe)
                or (is_read_only and not empty_inspect and not noop_probe)
            ):
                tracker["error_sig"] = None
                tracker["error_count"] = 0

            if empty_inspect:
                tracker["empty_count"] += 1
            elif res.ok and (res.text or "").strip() and not noop_probe:
                tracker["empty_count"] = 0

            # --- turn-wide result ledger (any order, survives mutations) ---
            # Bench evidence (AgentBench scaled237-lite): 111/122 OS failures
            # were a dead sandbox returning empty output for every command
            # across many *different* attempts; same-result repeats >=3 in
            # any order occurred in 30 failures and 0 passes. Per-spelling
            # counters reset on every edit/rename, so they miss exactly the
            # "tried several paths, same outcome" pattern. This ledger does
            # not reset on mutations: it warns at the 3rd recurrence and, at
            # 5 recurrences across >=3 distinct attempts (empty: >=4 distinct
            # commands), marks the turn terminal — _run_turn then wraps up
            # with an issue + paths-explored brief instead of burning
            # steps to the cap pretending progress is possible.
            ledger_warn: Optional[str] = None
            ledger = tracker.setdefault("result_ledger", {})

            def _ledger_add(lkey: tuple, kind: str) -> Dict[str, Any]:
                ent = ledger.setdefault(lkey, {"count": 0, "distinct": {}, "kind": kind})
                ent["count"] += 1
                ent["distinct"].setdefault(key, f"{name} {short_args(args, 80)}")
                return ent

            def _ledger_terminal(ent: Dict[str, Any], reason: str) -> None:
                tracker["terminal_reason"] = reason
                tracker["terminal_attempts"] = list(ent["distinct"].values())[:8]

            if empty_inspect and res.ok:
                ent = _ledger_add(("empty", "*"), "empty")
                if ent["count"] == 3:
                    ledger_warn = (
                        f"inspection calls have now returned empty results {ent['count']} times "
                        f"across {len(ent['distinct'])} different attempts in this turn. If the "
                        f"environment/tool itself is failing, say so with a brief of what you tried "
                        f"instead of retrying variants."
                    )
                if ent["count"] >= 5 and len(ent["distinct"]) >= 4:
                    _ledger_terminal(
                        ent,
                        "environment/tool failure suspected: inspection calls keep returning "
                        "empty results across multiple different attempts",
                    )
            elif not res.ok and ledger_esig:
                ent = _ledger_add(("error", ledger_esig), "error")
                if ent["count"] == 3 and len(ent["distinct"]) >= 2:
                    ledger_warn = (
                        f"the same error has now occurred {ent['count']} times across "
                        f"{len(ent['distinct'])} different attempts in this turn (edits in "
                        f"between did not change it). If the cause is environmental, brief "
                        f"the issue and the paths you explored instead of retrying."
                    )
                if ent["count"] >= 5 and len(ent["distinct"]) >= 3:
                    _ledger_terminal(
                        ent,
                        "same error kept recurring across multiple different attempts",
                    )
            elif res.ok:
                # A success with this param key clears its error-ledger traces.
                for lk in [k for k, e in ledger.items() if e["kind"] == "error" and key in e["distinct"]]:
                    del ledger[lk]["distinct"][key]
                    if not ledger[lk]["distinct"]:
                        del ledger[lk]
                if is_read_only and not empty_inspect:
                    # The inspection tool demonstrably works again.
                    ledger.pop(("empty", "*"), None)
                silent_bash_ok = False
                if name in _BASH_TOOLS and not is_read_only:
                    _b = (res.text or "").strip()
                    if _b.startswith("[bash "):
                        _, _, _b = _b.partition("\n")
                        _b = _b.strip()
                    silent_bash_ok = _b in ("", "(no output)")
                if not benign_exit1 and not silent_bash_ok and name not in _SCREENSHOT_TOOLS:
                    ent = _ledger_add(("digest", coarse, digest), "digest")
                    if ent["count"] == 3 and len(ent["distinct"]) >= 2:
                        ledger_warn = (
                            f"this same result has now occurred {ent['count']} times across "
                            f"{len(ent['distinct'])} different attempts in this turn, in any order. "
                            f"Act on it or change strategy instead of re-checking."
                        )
                    if ent["count"] >= 5 and len(ent["distinct"]) >= 3:
                        _ledger_terminal(
                            ent,
                            "same result kept recurring across multiple different attempts",
                        )

            exact_blocked = count >= warn_at and name not in _SCREENSHOT_TOOLS
            osc_blocked = osc_cycles >= 3
            osc_warned = osc_cycles == 2
            err_blocked = tracker["error_count"] >= warn_at
            empty_blocked = tracker["empty_count"] >= warn_at
            consec_blocked = is_read_only and consec_same_key >= 3
            param_blocked = is_read_only and param_count >= warn_at
            digest_blocked = is_read_only and target_digest_count >= warn_at
            coverage_blocked = is_read_only and target_redundant_count >= warn_at
            repeat_mut_blocked = (
                name in _BASH_TOOLS and workspace_mutated and immediate_repeat >= warn_at
            )
            blocked = (
                exact_blocked or osc_blocked or err_blocked or empty_blocked
                or consec_blocked or repeat_mut_blocked or param_blocked
                or digest_blocked or coverage_blocked
            )
            stop_hit = (
                (count >= stop_at and name not in _SCREENSHOT_TOOLS)
                or osc_cycles >= 3
                or tracker["error_count"] >= stop_at
                or tracker["empty_count"] >= stop_at
                or consec_same_key >= stop_at
                or param_count >= stop_at
                or target_digest_count >= stop_at
                or target_redundant_count >= stop_at
                or (name in _BASH_TOOLS and workspace_mutated and immediate_repeat >= stop_at)
            )
            if exact_blocked or osc_blocked or err_blocked or empty_blocked or consec_blocked or param_blocked or digest_blocked or coverage_blocked:
                tracker["blocked_keys"].setdefault((key, epoch), turn_id)

            if exact_blocked:
                tracker["blocked_keys"].setdefault((key, epoch), turn_id)
                res.ok = False
                unchanged_from_prev = last_step is not None and last_step[2] == digest
                notice = (
                    f"[loop-guard BLOCKED] You already ran {name} with identical results {count} times "
                    f"without modifying files. Output suppressed — the identical output is already above; "
                    f"act on it now: take the next step toward the goal with a different call (or "
                    f"edit/create the deliverable). Only finalize if the goal's deliverables are "
                    f"complete and verified.{offset_hint}"
                )
                if unchanged_from_prev or is_read_only:
                    res.text = notice
                else:
                    # Stateful action produced a different observation than the prior step: keep it visible.
                    res.text = f"{res.text}\n{notice}"
            elif repeat_mut_blocked:
                count = max(count, immediate_repeat)
                res.ok = False
                res.text = (
                    f"[loop-guard BLOCKED] You already ran {name} with identical results {immediate_repeat} times "
                    f"back-to-back. Output suppressed — the identical output is already in the conversation above; "
                    f"take the next step toward the goal instead of re-running it."
                )
            elif consec_blocked:
                count = max(count, consec_same_key)
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] The same inspection call ran {consec_same_key} times in a row "
                    f"without an intervening change. Act on the output above and take the next step toward the "
                    f"goal with a different call."
                )
            elif coverage_blocked:
                count = max(count, target_redundant_count)
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] These lines of {coarse.split(':', 1)[-1]} are already "
                    f"in context ({target_redundant_count} redundant inspections without modifying the file). "
                    f"Act on them: edit/write the file, or inspect a different target. Reading different "
                    f"lines of the file would be fine — repeating lines you already hold is not."
                )
            elif param_blocked:
                count = max(count, param_count)
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] The same call parameters ran {param_count} times "
                    f"without an intervening file change. Act on the output above and take the next step "
                    f"toward the goal with a different call (edit/create the deliverable)."
                )
            elif digest_blocked:
                count = max(count, target_digest_count)
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] This target already returned identical output "
                    f"{target_digest_count} times (under varying call spellings). The output is already "
                    f"above; take the next step toward the goal instead of re-checking it."
                )
            elif osc_blocked:
                count = max(count, osc_cycles)
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] Detected a repeating {osc_period}-step cycle "
                    f"({osc_cycles}x) without progress. Change strategy: take the next goal step with a "
                    f"different call, or finalize only if deliverables are complete and verified."
                )
            elif err_blocked:
                count = max(count, tracker["error_count"])
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] The same error repeated {tracker['error_count']} times "
                    f"without resolving the cause. Fix the underlying issue or give your final answer."
                )
            elif empty_blocked:
                count = max(count, tracker["empty_count"])
                res.ok = False
                res.text = (
                    f"{res.text}\n[loop-guard BLOCKED] {tracker['empty_count']} consecutive inspection calls "
                    f"returned empty output. Change strategy: inspect a different target/source, or finalize "
                    f"only if deliverables are complete and verified."
                )
            elif res.ok:
                obs_changed = prev_digest is None or prev_digest != digest
                nothing_happened = (res.text or "").strip().lower().startswith("nothing happens")
                if workspace_mutated or file_mutated:
                    tracker["progress_made"] = True
                elif (
                    not is_read_only
                    and name not in self._BOOKKEEPING_TOOLS
                    and not noop_probe
                    and not nothing_happened
                    and (count == 1 or obs_changed)
                ):
                    tracker["progress_made"] = True
                elif (
                    is_read_only
                    and not empty_inspect
                    and not noop_probe
                    and obs_changed
                    and not coverage_redundant
                    and target_digest_count <= 1
                ):
                    # New-information reads count as progress past the soft
                    # budget too: a long inspection phase over *different*
                    # lines/targets is legitimate progress. Repeats of the
                    # same lines/output (coverage/digest counts above) and
                    # empties/errors/blocks are not progress — the escalated
                    # [GOAL CHECK] nudges instead of terminating the turn.
                    tracker["progress_made"] = True

            # Warn on the first repeat (ok or failed), before the guard blocks:
            # the model often does not realise it already has this output.
            if not blocked and is_read_only and count >= 2 and prev_digest == digest and not empty_inspect:
                res.text += (
                    "\n[duplicate warning: this call just returned output identical to its "
                    "previous run. Do not re-run it — act on the output already above and "
                    f"take the next step toward the goal.{offset_hint}]"
                )
            if (
                not blocked and name in _BASH_TOOLS and workspace_mutated
                and immediate_repeat == 2
            ):
                res.text = (
                    "[duplicate warning: identical bash command just ran back-to-back with "
                    "identical result. Do not re-run it — move to the next step.]\n" + res.text
                )
            # Semantic warnings: same parameters again, same output for the
            # target under a new spelling, lines already held, or a 2-cycle
            # oscillation. Different lines/new output trigger none of these.
            if not blocked and is_read_only and "[duplicate warning" not in res.text:
                if coverage_redundant and target_redundant_count >= 1:
                    res.text += (
                        "\n[duplicate warning: the lines this call returned are already in "
                        "context. Do not re-read them — act on them (edit/write the file or "
                        f"verify a different target). Reading different lines is fine.{offset_hint}]"
                    )
                elif param_count == 2 and prev_digest != digest:
                    res.text += (
                        "\n[duplicate warning: this call ran again with the same parameters. "
                        "If the target file has not changed, its output above is current — "
                        f"act on it instead of re-running.{offset_hint}]"
                    )
                elif target_digest_count == 2:
                    res.text += (
                        "\n[duplicate warning: this target already returned this identical "
                        "output. Do not re-check it — act on the output above.]"
                    )
                elif osc_warned:
                    res.text += (
                        "\n[duplicate warning: a repeating cycle was detected. Change "
                        "strategy on the next step instead of continuing the cycle.]"
                    )
            if not blocked and osc_warned and "[duplicate warning" not in res.text:
                # Oscillation warning also applies to state-transition tools,
                # which are not read-only but can still cycle A -> B -> A -> B.
                res.text += (
                    "\n[duplicate warning: a repeating cycle was detected. Change "
                    "strategy on the next step instead of continuing the cycle.]"
                )
            if not blocked and ledger_warn and "[duplicate warning" not in res.text:
                res.text += f"\n[duplicate warning: {ledger_warn}]"
            if (
                not blocked and name in _SCREENSHOT_TOOLS and res.ok
                and prev_digest is not None and prev_digest == digest
            ):
                # Not a block: the image stays visible. Just steer the model
                # off blind polling of a static screen.
                res.text += (
                    "\n[screen unchanged since the last screenshot - act on what "
                    "you see, use a wait action inside computer(), or change approach]"
                )

        if stop_hit:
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
        # Record semantic step outcome for the volatile step-outcome ledger.
        if blocked:
            step_outcome, step_delta = "blocked", f"repeated {count}x"
        elif partial_mutation:
            step_outcome = "partial"
            step_delta = f"modified {len(changed_candidates)} file(s) before error"
        elif (getattr(res, "meta", None) or {}).get("benign_exit1"):
            step_outcome, step_delta = "done-negative", "no matches/diff"
        elif not res.ok:
            step_outcome = "failed"
            first_err = next((ln.strip() for ln in (res.text or "").splitlines() if ln.strip()), "error")
            step_delta = clip(first_err, 80)
        elif noop_probe or empty_inspect:
            step_outcome, step_delta = "no-op", "empty/no-op"
        else:
            step_outcome = "done"
            step_delta = "modified file" if file_mutated else f"{len(res.text)} chars"
        self.state.record_step(self.state.step, name, coarse, step_outcome, step_delta)
        self._tool_done(name, status, note, res.text, rewrite, args)
        self.ctx.add_tool_result(name, args, res, call_id=call.get("id"))

    def _execute_calls(self, calls: List[Dict[str, Any]], loop: Dict[str, Any]) -> None:
        lim = self.ctx.limits()
        unit_chars = int(lim.prompt_limit * self.cfg.max_unit_ratio * 3.2)
        cap = max(800, min(self.cfg.max_tool_chars, unit_chars // max(1, len(calls))))
        read_cap = min(
            self.cfg.max_tool_chars,
            max(cap, max(2400, int(lim.prompt_limit * 0.4 * 3.2) // max(1, len(calls)))),
        )
        if self.cfg.show_tools and self._streamed_content and self._on_tool_start is None:
            print()
        tracker = loop.setdefault("__tracker__", {
            "blocked_keys": {},
            "window": [],
            "param_counts": {},
            "target_last": {},
            "target_digest": {},
            "target_redundant": {},
            "turn_ranges": {},
            "result_ledger": {},
            "error_sig": None,
            "error_count": 0,
            "empty_count": 0,
            "turn": 0,
            "progress_made": False,
            "last_key": None,
            "last_epoch": None,
            "last_digest": None,
            "last_repeat": 0,
        })
        # Older in-flight trackers (same turn) may lack the semantic maps.
        for slot, empty in (("blocked_keys", {}), ("param_counts", {}), ("target_last", {}),
                            ("target_digest", {}), ("target_redundant", {}), ("turn_ranges", {}),
                            ("result_ledger", {})):
            if slot not in tracker:
                tracker[slot] = empty
        tracker["turn"] += 1
        tracker["progress_made"] = False
        turn_id = tracker["turn"]
        warn_at = max(2, int(self.cfg.loop_warn))
        stop_at = max(warn_at, int(self.cfg.loop_stop))
        max_workers = max(1, int(getattr(self.cfg, "parallel_read_workers", 4) or 4))

        for is_parallel, batch in self._partition_call_batches(calls):
            if is_parallel and len(batch) > 1:
                prepared = [
                    self._prescreen_call(c, loop, tracker, warn_at, cap, read_cap, len(calls))
                    for c in batch
                ]
                for item in prepared:
                    # Disable in-place cursor rewrite when multiple headers print together.
                    self._tool_start(item["name"], item["args"])
                    item["rewrite"] = False
                to_run = [(idx, item) for idx, item in enumerate(prepared) if not item["pre_blocked"]]
                results_by_idx: Dict[int, ToolResult] = {}
                if len(to_run) > 1 and max_workers > 1:
                    with ThreadPoolExecutor(max_workers=min(len(to_run), max_workers)) as pool:
                        futures = [
                            (idx, pool.submit(self.tools.run, item["name"], item["args"], item["cap"]))
                            for idx, item in to_run
                        ]
                        for idx, fut in futures:
                            try:
                                results_by_idx[idx] = fut.result()
                            except Exception as exc:  # one bad worker must not abort the turn
                                results_by_idx[idx] = ToolResult(
                                    f"Error: parallel tool execution failed: {type(exc).__name__}: {exc}",
                                    ok=False,
                                )
                else:
                    results_by_idx = {
                        idx: self.tools.run(item["name"], item["args"], item["cap"])
                        for idx, item in to_run
                    }
                for idx, item in enumerate(prepared):
                    self._finalize_call_outcome(
                        item, results_by_idx.get(idx), loop, tracker, turn_id, warn_at, stop_at
                    )
            else:
                for call in batch:
                    item = self._prescreen_call(call, loop, tracker, warn_at, cap, read_cap, len(calls))
                    item["rewrite"] = self._tool_start(item["name"], item["args"])
                    res = None if item["pre_blocked"] else self.tools.run(item["name"], item["args"], item["cap"])
                    self._finalize_call_outcome(
                        item, res, loop, tracker, turn_id, warn_at, stop_at
                    )

    def _record_turn_outcome(self, status: str, reason: str, steps: int) -> Dict[str, Any]:
        health = self.state.recent_step_health()
        outcome = {
            "status": status,
            "reason": reason,
            "steps": int(steps),
            "milestones": dict(health.get("milestone_summary") or {}),
            "unproductive_streak": int(health.get("consecutive_unproductive") or 0),
        }
        self.state.last_turn_outcome = outcome
        self.last_turn_outcome = outcome
        if self.last_stats is not None:
            self.last_stats["turn_outcome"] = outcome
        self.ctx.note(
            "agent", "turn_outcome",
            status=status, reason=reason, steps=int(steps),
            milestones=outcome["milestones"],
            unproductive_streak=outcome["unproductive_streak"],
        )
        return outcome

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
        milestones = (self.state.goal or {}).get("milestones") or []
        if milestones:
            m_lines = []
            for m in milestones:
                ev = f" ({m['evidence']})" if m.get("evidence") else ""
                m_lines.append(f"- [{m['id']}:{m['status']}] {m['text']}{ev}")
            parts.append("Milestones:\n" + "\n".join(m_lines))
        elif self.state.plan:
            parts.append("Plan:\n" + clip(self.state.plan, 800))
        recent_issues = [e for e in self.state.step_ledger[-4:] if e.get("outcome") in ("failed", "blocked", "no-op")]
        if recent_issues:
            i_lines = [f"- S{e['step']} {e['tool']}: [{e['outcome']}] {e.get('delta', '')}".rstrip() for e in recent_issues]
            parts.append("Recent step issues:\n" + "\n".join(i_lines))
        if self.state.notes:
            notes = "\n".join(f"- {k}: {clip(v, 200)}" for k, v in self.state.notes.items())
            parts.append("Notes:\n" + notes)
        parts.append("Progress is saved in context; say 'continue' to keep going.")
        return "\n\n".join(parts)

    def _run_approach_pivot(
        self,
        reason: str,
        attempts: List[str],
        pivot_index: int,
        max_pivots: int,
        loop: Dict[str, Any],
        use_reflection: bool = True,
    ) -> str:
        """Reset loop counters and steer the model onto a genuinely different approach.

        When ``use_reflection`` is True, runs a single ``tools=None`` reflection
        step so the model articulates why the repeated approach failed and what
        alternative strategy it will take next — breaking autoregressive
        tool-call fixation without aborting the turn mid-task.
        """
        self._loop_stop = False
        tracker = loop.get("__tracker__")
        self._clear_loop_keys(loop)
        if isinstance(tracker, dict):
            tracker.pop("terminal_reason", None)
            tracker.pop("terminal_attempts", None)
            tracker["error_sig"] = None
            tracker["error_count"] = 0
            tracker["empty_count"] = 0
            tracker["last_repeat"] = 0
            ledger = tracker.get("result_ledger")
            if isinstance(ledger, dict):
                ledger.clear()

        recent_issues = [
            f"- S{e['step']} {e['tool']}({e.get('target', '')}): [{e['outcome']}] {e.get('delta', '')}".rstrip()
            for e in self.state.step_ledger[-5:]
            if e.get("outcome") in ("failed", "blocked", "no-op")
        ]
        summary_lines = [
            f"[APPROACH PIVOT {pivot_index}/{max_pivots}]",
            f"You are stuck in a repeating loop ({reason}).",
        ]
        if attempts:
            summary_lines.append("Repeated attempts:\n" + "\n".join(f"- {a}" for a in attempts[:6]))
        elif recent_issues:
            summary_lines.append("Recent unproductive steps:\n" + "\n".join(recent_issues))

        pivot_plan = ""
        if use_reflection:
            reflect_prompt = "\n".join(summary_lines + [
                "Tools are temporarily paused for this single reflection step.",
                "In 3 concise bullets (no tool calls yet):",
                "1. Root cause: why did the repeated approach fail or stall?",
                "2. Different approach: what fundamentally different strategy avoids that failure "
                "(e.g., different tool, smaller incremental steps, verifying assumptions, or changing scope/parameters)?",
                "3. Immediate next action: what is the single smallest concrete step to execute next?",
            ])
            try:
                self.ctx.maintain()
                reply = self._chat(self.ctx.build_view(reflect_prompt), None)
                text = strip_think(reply.message.get("content") or "")
                text, _ignored = _parse_text_tool_calls(text)
                cut = len(text)
                for marker in ("<|", "<tool_call", "<invoke", "<function="):
                    idx = text.lower().find(marker.lower())
                    if idx != -1:
                        cut = min(cut, idx)
                pivot_plan = text[:cut].strip()
                if pivot_plan:
                    self.ctx.add({"role": "assistant", "content": pivot_plan})
            except LLMError:
                pivot_plan = ""

        self.ctx.note(
            "agent", "approach_pivot",
            pivot=pivot_index, max_pivots=max_pivots, reason=reason,
            reflected=bool(pivot_plan),
        )
        if pivot_plan:
            return (
                f"[APPROACH PIVOT {pivot_index}/{max_pivots} — EXECUTE NEW PLAN] "
                "Tools are re-enabled. Execute step (3) of your new approach above now. "
                "Do NOT repeat the previously failing/blocked pattern."
            )
        return "\n".join(summary_lines + [
            "Do NOT repeat the failing pattern above. Choose a fundamentally different strategy "
            "(different tool, smaller incremental steps, or different parameters/scope) and execute its first step now."
        ])

    def _wrap_up(self, reason: str) -> str:
        note = (f"Stop using tools now ({reason}). Reply briefly: what is done, what remains, "
                f"and the best next step.")
        pending = self._unchecked_plan_items()
        if pending:
            note += " Pending milestones:\n" + "\n".join(pending[:5])
        attempts = getattr(self, "_terminal_attempts", None) or []
        if attempts and ("recurring" in reason or "environment/tool failure" in reason):
            note += (" Attempts explored so far:\n" + "\n".join(f"- {a}" for a in attempts) +
                     "\nBrief the issue, what you tried (paths explored), what remains, and the "
                     "best next step. Do not claim success for work that is not verified.")
        text = ""
        try:
            self.ctx.maintain()
            reply = self._chat(self.ctx.build_view(note), None)
            text = strip_think(reply.message.get("content") or "")
            # No more tools can run here. Strip any text-mode tool markup the
            # model emits so the final answer is prose, not raw XML.
            text, _ignored = _parse_text_tool_calls(text)
            # Incomplete/trailing markup (e.g. `<|message_model|>bash<|…|>`)
            # is not a complete <tool_call> block, so the parser above keeps
            # it; truncate at the first stray marker instead.
            cut = len(text)
            for marker in ("<|", "<tool_call", "<invoke", "<function="):
                idx = text.lower().find(marker.lower())
                if idx != -1:
                    cut = min(cut, idx)
            text = text[:cut].rstrip()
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
