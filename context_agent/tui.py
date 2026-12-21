"""Rich + prompt_toolkit terminal UI for the interactive CLI.

One renderer owns the screen during a turn: streamed tokens, tool blocks,
reasoning and trace lines are committed as Rich renderables inside a single
``Live`` region, so output from different modules can no longer overwrite
each other (the old hand-rolled ANSI cursor tracking in
``llm.streaming.LiveTokenMeter`` is bypassed in this mode). Input is read
through a prompt_toolkit session (correct wrap/redraw for long and
multi-line input, persistent history, slash-command completion).

Everything degrades gracefully: when rich/prompt_toolkit are missing or
stdout/stdin is not a TTY, ``tui_available()`` is False and the CLI keeps
its plain ``input()`` + ``StreamPrinter`` path (pipes, ``--query``, evals).
"""

from __future__ import annotations

import io
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .utilities.text import clip, head_tail

try:
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.spinner import Spinner
    from rich.text import Text
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.key_binding import KeyBindings

    _IMPORT_ERROR: Optional[BaseException] = None
except Exception as exc:  # rich/prompt_toolkit not installed: plain fallback
    _IMPORT_ERROR = exc

SLASH_COMMANDS = [
    "/help", "/attach", "/model", "/provider", "/sessions", "/resume",
    "/new", "/compact", "/context", "/state", "/stats", "/ctx", "/quit", "/exit",
]


def tui_available() -> bool:
    """True when the Rich/prompt_toolkit UI can run on this terminal."""
    if _IMPORT_ERROR is not None:
        return False
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except Exception:
        return False


# --------------------------------------------------------------------- args


def format_args(name: str, args: Any) -> str:
    """Pretty, tool-aware rendering of tool-call arguments.

    The point of the fix: the *done* line used to drop args entirely, and
    the running line clipped everything to one JSON line. Here ``bash``
    commands print verbatim, file tools show path (+range, +content
    preview), and everything else falls back to indented JSON.
    """
    if not isinstance(args, dict) or not args:
        return "" if args in (None, {}, "") else str(args)
    if name == "bash" and isinstance(args.get("command"), str):
        text = args["command"]
        cwd = args.get("cwd")
        return f"$ {text}" + (f"\n  (cwd: {cwd})" if cwd else "")
    if name == "bash" and isinstance(args.get("script"), str):
        return args["script"]
    lines: List[str] = []
    path = args.get("path") or args.get("directory")
    if path:
        extra = ""
        if args.get("offset") is not None or args.get("limit") is not None:
            extra = f" (offset={args.get('offset', 1)}, limit={args.get('limit', 'all')})"
        lines.append(f"{path}{extra}")
    if name == "search_text" and args.get("pattern"):
        lines.append(f"pattern: {args['pattern']}")
    for key in ("query", "url"):
        if args.get(key):
            lines.append(f"{key}: {args[key]}")
    content = args.get("content") or args.get("new_text") or args.get("text")
    if isinstance(content, str) and content:
        body = head_tail(content, 500, 200)
        lines.append(body + f"\n  [{len(content)} chars total]")
    shown = {k for k in ("path", "directory", "pattern", "query", "url",
                         "content", "new_text", "text", "offset", "limit",
                         "cwd", "command", "script") if k in args}
    rest = {k: v for k, v in args.items() if k not in shown}
    if rest:
        try:
            lines.append(json.dumps(rest, ensure_ascii=False, indent=2, default=str))
        except Exception:
            lines.append(str(rest))
    if not lines:  # only special-cased keys, already handled above
        return ""
    return "\n".join(str(x) for x in lines)


# ----------------------------------------------------------------- tool block


class _ToolBlock:
    def __init__(self, name: str, args: Any) -> None:
        self.name = name
        self.args = args
        self.status = "running"
        self.note = ""
        self.text = ""
        self.started = time.monotonic()
        self.duration = 0.0

    def finish(self, status: str, note: str, text: str) -> None:
        self.status = status
        self.note = note
        self.text = text or ""
        self.duration = time.monotonic() - self.started

    def render(self) -> Any:
        icon = {"running": "…", "ok": "✓", "failed": "✗", "blocked": "⚠"}.get(self.status, "•")
        style = {"running": "yellow", "ok": "green", "failed": "red", "blocked": "yellow"}.get(
            self.status, "dim")
        header = Text()
        header.append(f"{icon} [{self.name}]", style=style)
        if self.status == "running":
            header.append("  running…", style="dim")
        elif self.note:
            header.append(f"  {self.note}", style=style)
            if self.duration:
                header.append(f" · {self.duration:.1f}s", style="dim")
        body_text = Text()
        body_text.append(header)
        args_text = format_args(self.name, self.args)
        if args_text:
            body_text.append("\n" + args_text, style="dim")
        if self.status != "running" and self.text.strip():
            preview = head_tail(self.text.strip(), 450, 150)
            body_text.append("\n" + preview, style="dim")
        return Panel(body_text, border_style=style, expand=False,
                     title=self.status if self.status != "running" else None)


# ------------------------------------------------------------------- renderer


class TurnRenderer:
    """Owns one turn's screen: segments + live stream + status line."""

    def __init__(self, console: Optional[Any] = None) -> None:
        # Bind Rich to the real stdout *now*. Console(file=None) follows
        # sys.stdout dynamically, and capture_stdout() swaps sys.stdout for
        # a line proxy during a turn -- with a dynamic file every Live frame
        # (including the spinner-only "thinking" frame, which has no newline)
        # sat buffered in the proxy and never reached the screen, so a turn
        # looked completely frozen until it finished.
        self._real_stdout = sys.stdout
        self.console = console or Console(file=self._real_stdout)
        # Rich's Live deliberately renders only the final frame when
        # TERM=dumb/unknown (some terminal panes report dumb): a multi-minute
        # generation would show no progress at all. In that case the renderer
        # runs in plain mode -- unbuffered writes to the real stdout, no ANSI.
        try:
            self._dumb = bool(self.console.is_dumb_terminal)
        except Exception:
            self._dumb = False
        self._dumb_open = False  # streamed tokens printed, line not terminated
        self._items: List[Any] = []
        self._stream = ""
        self._reasoning = ""
        self._tools: List[_ToolBlock] = []
        self._stats: Dict[str, Any] = {}
        self._phase = "thinking"
        self._started = 0.0
        self._live: Optional[Any] = None
        self._lock = threading.RLock()
        self._last_draw = 0.0
        self.saw_text = False

    # -- lifecycle ------------------------------------------------------
    def begin(self) -> None:
        with self._lock:
            self._items, self._tools = [], []
            self._stream, self._reasoning = "", ""
            self._stats, self._phase = {}, "thinking"
            self._started = time.monotonic()
            self.saw_text = False

    def _write_plain(self, text: str) -> None:
        try:
            self._real_stdout.write(text)
            self._real_stdout.flush()
        except Exception:
            pass

    def _plain_break(self) -> None:
        if self._dumb_open:
            self._write_plain("\n")
            self._dumb_open = False

    def start_live(self) -> Any:
        if self._dumb:
            self._write_plain("thinking...\n")
            return None
        # Bounded live region by design: it only ever holds the *current*
        # stream/running tools + status line, is cropped (never overflows
        # into scrollback), is erased on stop (transient), and does not ask
        # Rich to redirect stdout/stderr (capture_stdout already does that).
        # Finished blocks are printed once above it -- keeping the whole
        # transcript in the live renderable made every refresh redraw all of
        # it, duplicating blocks in scrollback and fighting terminal scroll.
        self._live = Live(self._render(), console=self.console,
                          refresh_per_second=8, transient=True,
                          vertical_overflow="crop",
                          redirect_stdout=False, redirect_stderr=False)
        self._live.start()
        return self._live

    def stop_live(self) -> None:
        if self._dumb:
            self._plain_break()
            return
        if self._live is not None:
            # Anything not yet committed (final reply tail flushed by the
            # printer, a tool that never reported done) is printed above the
            # live region first; transient stop then erases only the status.
            for block in list(self._tools):
                self._print_above(block.render())
            self._tools = []
            self.commit_segment()
            live, self._live = self._live, None
            live.stop()

    def _print_above(self, renderable: Any) -> None:
        """Print a finished block once, above the live region (scrollback)."""
        self.console.print(renderable)

    # -- render ---------------------------------------------------------
    def _render(self) -> Any:
        # Only in-progress content lives here; finished blocks were printed
        # above via _print_above and must not be redrawn in the live region.
        with self._lock:
            parts: List[Any] = [block.render() for block in self._tools]
            if self._reasoning.strip():
                parts.append(Text(self._reasoning[-900:], style="dim italic"))
            if self._stream.strip():
                parts.append(Panel(Text(self._stream), title="assistant",
                                   border_style="green", expand=False))
            elapsed = time.monotonic() - self._started if self._started else 0.0
            from .utilities.formatting import format_stats

            bits = clip(format_stats(self._stats, compact=True), 90) if self._stats else ""
            status = f"{self._phase}"
            if bits:
                status += f"  ·  {bits}"
            if elapsed:
                status += f"  ·  {elapsed:.0f}s"
            parts.append(Spinner("dots", text=Text(status, style="cyan")))
            return Group(*parts) if len(parts) > 1 else parts[0]

    def _update(self, force: bool = False) -> None:
        if self._live is None:
            return
        now = time.monotonic()
        if not force and now - self._last_draw < 0.08:
            return
        self._last_draw = now
        self._live.update(self._render())

    # -- callbacks wired into agent.process_query / trace ----------------
    def feed(self, text: str) -> None:
        if not text:
            return
        if self._dumb:
            with self._lock:
                self.saw_text = True
                self._phase = "streaming"
            self._write_plain(text)
            self._dumb_open = not text.endswith("\n")
            return
        with self._lock:
            self._stream += text
            self.saw_text = True
            self._phase = "streaming"
        self._update()

    def on_reasoning(self, text: str) -> None:
        if text:
            with self._lock:
                self._reasoning += text
        self._update()

    def on_stats(self, stats: Dict[str, Any]) -> None:
        if stats:
            with self._lock:
                self._stats = stats
        self._update()

    def on_trace(self, stage: str, action: str, details: Dict[str, Any]) -> None:
        try:
            detail = json.dumps(details, ensure_ascii=False, default=str)
        except Exception:
            detail = str(details)
        line = clip(f"[ctx:{stage}] {action} {detail}", 600)
        if self._dumb:
            self._plain_break()
            self.console.print(Text(line))
            return
        self._print_above(Text(line, style="dim"))
        self._update(force=True)

    def note_line(self, line: str) -> None:
        """A stray print() from agent/llm code, captured during the turn."""
        if not line.strip():
            return
        if self._dumb:
            self._plain_break()
            self.console.print(Text(line.rstrip()))
            return
        self._print_above(Text(line.rstrip(), style="dim"))
        self._update(force=True)

    def on_reply(self) -> None:
        self.commit_segment()

    def commit_segment(self) -> None:
        """Close the current model reply (on_reply) into a fixed block."""
        if self._dumb:
            # Streamed text already went straight to the terminal; only the
            # reasoning buffer still needs printing, as plain lines.
            with self._lock:
                reasoning, self._reasoning = self._reasoning, ""
                self._phase = "thinking"
            if reasoning.strip():
                self._plain_break()
                self.console.print(Text("reasoning:\n" + reasoning.strip()[-1200:]))
            return
        with self._lock:
            reasoning, self._reasoning = self._reasoning, ""
            stream, self._stream = self._stream, ""
            self._phase = "thinking"
        if reasoning.strip():
            self._print_above(Panel(Text(reasoning[-1200:], style="dim italic"),
                                    title="reasoning", border_style="dim", expand=False))
        if stream.strip():
            self._print_above(Panel(Text(stream), title="assistant",
                                    border_style="green", expand=False))
        self._update(force=True)

    def on_tool_start(self, name: str, args: Any) -> None:
        self.commit_segment()
        block = _ToolBlock(name, args)
        object.__setattr__(block, "announced", False)
        if self._dumb:
            self._plain_break()
            lines = [f"[{name}] running..."]
            args_text = format_args(name, args)
            if args_text:
                lines.append(args_text)
            self.console.print(Text("\n".join(lines)))
            object.__setattr__(block, "announced", True)
            with self._lock:
                self._tools.append(block)
                self._phase = f"running {name}"
            return
        with self._lock:
            self._tools.append(block)  # live region only; printed when done
            self._phase = f"running {name}"
        self._update(force=True)

    def on_tool_done(self, name: str, status: str, note: str, text: str,
                     args: Any = None) -> None:
        created = False
        with self._lock:
            block = next((b for b in self._tools if b.name == name and b.status == "running"), None)
            if block is None:
                block = _ToolBlock(name, args)
                object.__setattr__(block, "announced", False)
                created = True
            if args is not None:
                block.args = args
            block.finish(status, note, text)
            self._phase = "thinking"
            if not self._dumb and block in self._tools:
                self._tools.remove(block)
        if self._dumb:
            self._plain_break()
            lines = [f"[{name}] {status}  {note}  ({block.duration:.1f}s)"]
            if created:
                args_text = format_args(name, block.args)
                if args_text:
                    lines.append(args_text)
            if text.strip():
                lines.append(head_tail(text.strip(), 450, 150))
            self.console.print(Text("\n".join(lines)))
            return
        self._print_above(block.render())  # once, in scrollback
        self._update(force=True)

    def print_final(self, answer: str) -> None:
        """Show a reply that was never streamed (no-stream / non-stream LLM)."""
        if answer and answer.strip():
            if self._dumb:
                self._plain_break()
                self.console.print(Text(answer))
                return
            self.console.print(Panel(Text(answer), title="assistant",
                                     border_style="green", expand=False))


# --------------------------------------------------------------- stdout proxy


class _LineProxy(io.TextIOBase):
    """Line-buffering stdout stand-in forwarding stray prints to the renderer.

    Agent/LLM code still calls plain ``print()`` in places (trace lines are
    hooked properly; retry warnings are not). During a TUI turn those prints
    go through this proxy into the Live region instead of corrupting it.
    """

    def __init__(self, renderer: TurnRenderer, real: Any) -> None:
        super().__init__()
        self._renderer = renderer
        self._real = real
        self._buffer = ""
        self._lock = threading.RLock()

    @property
    def encoding(self) -> str:
        return "utf-8"

    errors = "replace"  # type: ignore[assignment]

    def isatty(self) -> bool:
        try:
            return bool(self._real.isatty())
        except Exception:
            return False

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            text = str(text)
        lines: List[str] = []
        with self._lock:
            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                lines.append(line.rstrip("\r"))
        # Emit outside the lock: note_line() triggers a Live redraw, which
        # must never re-enter this proxy while its lock is held.
        for line in lines:
            self._renderer.note_line(line)
        return len(text)

    def flush(self) -> None:
        with self._lock:
            rest, self._buffer = self._buffer, ""
        if rest.strip():
            self._renderer.note_line(rest)


class capture_stdout:
    """Context manager: route stdout through the renderer's line proxy."""

    def __init__(self, renderer: TurnRenderer) -> None:
        self._renderer = renderer
        self._real = sys.stdout
        self._proxy: Optional[_LineProxy] = None

    def __enter__(self) -> _LineProxy:
        self._proxy = _LineProxy(self._renderer, self._real)
        sys.stdout = self._proxy  # type: ignore[assignment]
        return self._proxy

    def __exit__(self, *exc: Any) -> None:
        if self._proxy is not None:
            self._proxy.flush()
        sys.stdout = self._real


# ---------------------------------------------------------------------- input


class _SlashCompleter(Completer):
    def get_completions(self, document: Any, complete_event: Any):
        text = document.current_line_before_cursor
        if not text.startswith("/") or " " in text:
            return
        for cmd in SLASH_COMMANDS:
            if cmd.startswith(text):
                yield Completion(cmd, start_position=-len(text))


def make_prompt_session(**session_kwargs: Any) -> Optional[Any]:
    """prompt_toolkit session: multiline, persistent history, slash completion.

    Enter submits; Esc+Enter inserts a newline. Returns None if unavailable.
    """
    if _IMPORT_ERROR is not None:
        return None
    kb = KeyBindings()

    @kb.add("enter")
    def _submit(event: Any) -> None:
        # Buffer.validate_and_handle() in prompt_toolkit 3.0.x (older docs
        # call it validate_and_accept); it runs the session accept handler,
        # which exits the prompt with the buffer text.
        buf = event.current_buffer
        handler = getattr(buf, "validate_and_handle", None) or buf.validate_and_accept
        handler()

    @kb.add("escape", "enter")
    def _newline(event: Any) -> None:
        event.current_buffer.insert_text("\n")

    history_file = Path.home() / ".context_agent_history"
    kwargs: Dict[str, Any] = dict(
        history=FileHistory(str(history_file)),
        completer=_SlashCompleter(),
        complete_while_typing=True,
        multiline=True,
        prompt_continuation="·· ",
        key_bindings=kb,
    )
    kwargs.update(session_kwargs)
    return PromptSession(**kwargs)
