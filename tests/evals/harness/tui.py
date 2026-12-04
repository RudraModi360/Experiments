"""Terminal UI for eval runs: scrollback blocks plus a footer pinned to the bottom.

``deepeval test run`` runs pytest with ``-s``, so nothing is captured: the agent
under test, the harness loggers, DeepEval's rich progress bars and pytest itself
all write straight to the terminal, interleaved and uncoordinated.  This module
is the single renderer instead: it owns the controlling terminal and draws every
event itself.

The UI is deliberately small.  A scroll region stops two rows short of the
bottom of the screen, and those two rows hold the footer (key hints + the case
status with a live timer), so the telemetry never scrolls away and printed
output never overwrites it.  Everything else is one collapsible *block* per
observable event - a model step's reasoning, a tool call and its result, a
verification command, a serving fallback - appended to the scrollback above the
footer.

Blocks start collapsed.  Expand/shrink them by clicking the header (SGR mouse
reporting) or with the keyboard: ``t`` tool, ``r`` reasoning, ``a``/``c``
all/none, arrows to move, ``enter`` to toggle.

Because the terminal is write-only, expanding a block rewrites the *visible*
tail of the transcript in place; blocks that already scrolled off cannot be
rewritten.  That is the one limitation of a scrollback UI, and it is the reason
this is not an alt-screen application: the run log stays usable, selectable and
piped.
"""

from __future__ import annotations

import io
import os
import re
import select
import sys
import termios
import threading
import time
import unicodedata
from contextlib import contextmanager
from typing import Any, Callable, Optional

# Two rows below the scroll region: key hints, then the status line.
FOOTER_ROWS = 2
MIN_REGION_ROWS = 4
MAX_BLOCKS = 4000
MAX_BLOCK_LINES = 60
REASONING_CHARS = 2400
OUTPUT_CHARS = 1600
MESSAGE_CHARS = 800
ARG_VALUE_CHARS = 160
HELP_HINT = "click a ▸ header · t tool · r think · a all · c none · ↑↓ focus · ⏎ toggle"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

_MOUSE_RE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


# --------------------------------------------------------------------------- text helpers


def _cells(text: str) -> int:
    return sum(
        0 if unicodedata.combining(ch)
        else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)
        for ch in text
    )


def _clip(text: str, cells: int) -> str:
    """Truncate to *cells* display cells (ANSI escapes cost nothing)."""
    if cells <= 0:
        return ""
    out: list[str] = []
    width = 0
    index = 0
    while index < len(text):
        match = _ANSI_RE.match(text, index)
        if match:
            out.append(match.group(0))
            index = match.end()
            continue
        ch = text[index]
        index += 1
        cost = 0 if unicodedata.combining(ch) else (
            2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        )
        if width + cost > cells:
            break
        out.append(ch)
        width += cost
    return "".join(out)


def _clip_styled(text: str, cells: int) -> str:
    return _clip(text, cells) + "\033[0m"


def _wrap(text: str, cells: int) -> list[str]:
    """Hard-wrap to *cells* display cells, preserving explicit line breaks."""
    if cells <= 4:
        return [""]
    rows: list[str] = []
    for raw in (text or "").replace("\t", "    ").splitlines() or [""]:
        raw = raw.rstrip()
        while _cells(raw) > cells:
            low, high = 0, len(raw)
            while low < high:
                mid = (low + high + 1) // 2
                if _cells(raw[:mid]) <= cells:
                    low = mid
                else:
                    high = mid - 1
            rows.append(raw[:low].rstrip())
            raw = raw[low:]
        rows.append(raw)
    return rows


def _bounded_lines(text: str, char_limit: int, cells: int, line_limit: int) -> list[str]:
    """Keep the head and the tail of *text*, wrapped to the block width."""
    raw = "" if text is None else str(text)
    if len(raw) > char_limit:
        head = char_limit // 2
        tail = char_limit - head
        omitted = len(raw) - char_limit
        raw = f"{raw[:head]}\n… {omitted} more chars …\n{raw[-tail:]}"
    lines = _wrap(raw, cells)
    if len(lines) > line_limit:
        lines = lines[:line_limit] + [f"… {len(lines) - line_limit} more lines …"]
    return lines


def _one_line(value: Any, limit: int = ARG_VALUE_CHARS) -> str:
    text = " ".join(str(value).split())
    return text[: limit - 1] + "…" if len(text) > limit else text


def _compact_size(count: int) -> str:
    for size, suffix in ((1_000_000, "M"), (1_000, "k")):
        if count >= size:
            return f"{count / size:.1f}{suffix}"
    return str(count)


def _clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


# --------------------------------------------------------------------------- styling


def _colors_enabled() -> bool:
    return os.environ.get("NO_COLOR") is None and os.environ.get("TERM", "") != "dumb"


def _paint(text: str, code: str) -> str:
    if not _colors_enabled():
        return text
    return f"\033[{code}m{text}\033[0m"


def _styled(text: str, style: str) -> str:
    if style == "dim":
        return _paint(text, "2")
    if style == "ok":
        return _paint(text, "32")
    if style == "fail":
        return _paint(text, "31")
    if style == "run":
        return _paint(text, "33")
    if style == "think":
        return _paint(text, "36")
    if style == "focus":
        return _paint(text, "7")
    return text


def _env_off(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"0", "false", "no", "off", "disabled"}


def live_enabled() -> bool:
    """Whether this process should try to render a live UI.

    A shared terminal can only host one live UI, so xdist workers stay on the
    static log lines, and CI/redirected output never sees escape codes.
    """
    if _env_off("EVAL_LIVE_PROGRESS") or _env_off("EVAL_TUI"):
        return False
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return False
    return True


# --------------------------------------------------------------------------- sink


_SINK: Optional[Callable[[str], None]] = None


def set_sink(sink: Optional[Callable[[str], None]]) -> None:
    """Register the live UI's log sink (serving/judge fallback notices)."""
    global _SINK
    _SINK = sink


def note(text: str) -> bool:
    """Route one harness log line to the live UI; ``True`` when it consumed it."""
    sink = _SINK
    if sink is None:
        return False
    try:
        sink(text)
    except Exception:
        return False
    return True


def is_active() -> bool:
    """Whether a live UI currently owns the terminal."""
    return _SINK is not None


@contextmanager
def quiet_stdout():
    """Silence library output while the live UI owns the screen.

    ``deepeval test run`` runs pytest with ``-s``, so DeepEval's own rich
    progress bars render straight onto the terminal - exactly where the footer
    is painted, and rich knows nothing about the scroll region.  Redirecting the
    standard streams for the duration of the judge call keeps a single renderer;
    the live UI writes to the tty descriptor directly and is unaffected.  When
    no UI is live this is a no-op, so plain runs keep DeepEval's output.
    """
    if not is_active():
        yield None
        return
    sink = io.StringIO()
    saved = (sys.stdout, sys.stderr)
    sys.stdout = sys.stderr = sink
    try:
        yield sink
    finally:
        sys.stdout, sys.stderr = saved


# --------------------------------------------------------------------------- blocks


class Block:
    """One collapsible unit of the transcript."""

    __slots__ = ("kind", "header", "body", "expanded", "style")

    def __init__(self, kind: str, header: str, body: Optional[list[str]] = None,
                 expanded: bool = False, style: str = "") -> None:
        self.kind = kind
        self.header = header
        self.body = list(body or [])
        self.expanded = expanded
        self.style = style


def _tool_header(name: str, args: dict[str, Any], status: str = "") -> str:
    friendly = dict(args or {})
    if name == "bash":
        command = _one_line(friendly.pop("command", ""), 120)
        head = f"bash {command}" if command else "bash"
    else:
        parts = [f"{key}={_one_line(value)}" for key, value in list(friendly.items())[:4]]
        if len(friendly) > 4:
            parts.append(f"…+{len(friendly) - 4}")
        head = f"{name}({', '.join(parts)})" if parts else f"{name}()"
    return f"{head} · {status}" if status else head


def _tool_body(name: str, args: dict[str, Any], output: str, cells: int) -> list[str]:
    rows: list[str] = []
    friendly = dict(args or {})
    if name == "bash":
        # The header already shows the command; only its options are new.
        friendly.pop("command", None)
    for key, value in list(friendly.items())[:8]:
        rows.extend(_wrap(f"{key}={_one_line(value)}", cells))
    if len(friendly) > 8:
        rows.append(f"… {len(friendly) - 8} more arguments …")
    text = "" if output is None else str(output)
    if text.strip():
        if rows:
            rows.append("")
        rows.extend(_bounded_lines(text, OUTPUT_CHARS, cells, MAX_BLOCK_LINES))
    return rows[:MAX_BLOCK_LINES]


# --------------------------------------------------------------------------- the UI


class TerminalUI:
    """Owns the controlling terminal: scroll region, footer, blocks and input."""

    def __init__(self, *, case_id: str = "", index: int = 0, total: int = 0,
                 profile: str = "", suite: str = "", max_steps: int = 0) -> None:
        # identity
        self._case_id = case_id
        self._index = index
        self._total = total
        self._profile = profile
        self._suite = suite
        self._max_steps = max_steps
        # state shown in the footer
        self._phase = "workspace"
        self._phase_started = time.monotonic()
        self._started_at = time.monotonic()
        self._steps = 0
        self._tools_ok = 0
        self._tools_failed = 0
        self._last_tool = ""
        self._stats: dict[str, Any] = {}
        self._finished = False
        # transcript
        self._blocks: list[Block] = []
        self._pending: Optional[Block] = None
        self._focus = -1
        self._any_lines = False
        # terminal
        self._fd = -1
        self._broken = False
        self._height = 24
        self._width = 80
        self._region_bottom = 22
        self._old_termios: Optional[list] = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._ticker: Optional[threading.Thread] = None
        self._reader: Optional[threading.Thread] = None
        self._started = False
        self._closed = False

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> bool:
        if not live_enabled():
            return False
        try:
            fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        except OSError:
            return False
        try:
            size = os.get_terminal_size(fd)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        self._height, self._width = size.lines, size.columns
        if self._height - FOOTER_ROWS < MIN_REGION_ROWS:
            self._close_fd()
            return False
        self._region_bottom = self._height - FOOTER_ROWS
        if not self._setup_terminal():
            self._teardown_terminal()
            self._close_fd()
            return False
        self._started = True
        try:
            with self._lock:
                self._write("\033[?1000h\033[?1006h")
                self._write(f"\033[1;{self._region_bottom}r")
                self._write(f"\033[{self._region_bottom};1H")
                self._paint_footer()
        except Exception:
            self._started = False
            self._teardown_terminal()
            self._close_fd()
            return False
        self._ticker = threading.Thread(target=self._tick, name="eval-tui", daemon=True)
        self._ticker.start()
        self._reader = threading.Thread(target=self._read_loop, name="eval-tui-input", daemon=True)
        self._reader.start()
        self._started = True
        return True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        for thread in (self._ticker, self._reader):
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=0.6)
        self._ticker = self._reader = None
        with self._lock:
            if self._started:
                self._clear_footer()
                self._write("\033[r")
                self._write("\033[?1000l\033[?1006l")
            self._teardown_terminal()
        self._close_fd()

    def _close_fd(self) -> None:
        if self._fd >= 0:
            try:
                os.close(self._fd)
            except OSError:
                pass
        self._fd = -1

    def _setup_terminal(self) -> bool:
        try:
            self._old_termios = termios.tcgetattr(self._fd)
            attrs = termios.tcgetattr(self._fd)
            # Input arrives byte by byte and is not echoed.  ISIG stays on so
            # Ctrl-C still interrupts the agent instead of being read here.
            attrs[3] = attrs[3] & ~(termios.ICANON | termios.ECHO)
            attrs[6][termios.VMIN] = 1
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(self._fd, termios.TCSANOW, attrs)
            return True
        except Exception:
            self._old_termios = None
            return False

    def _teardown_terminal(self) -> None:
        if self._old_termios is not None and self._fd >= 0:
            try:
                termios.tcsetattr(self._fd, termios.TCSANOW, self._old_termios)
            except Exception:
                pass
        self._old_termios = None

    def _write(self, text: str) -> None:
        if self._fd < 0 or not text or self._broken:
            return
        try:
            os.write(self._fd, text.encode("utf-8", "replace"))
        except OSError:
            # The terminal went away (window closed, session ended): stay quiet
            # rather than breaking the eval.
            self._broken = True

    # ------------------------------------------------------------------ threads

    def _tick(self) -> None:
        while not self._stop.wait(0.1):
            try:
                with self._lock:
                    if self._fd < 0 or self._broken:
                        return
                    self._paint_footer()
            except Exception:
                return

    def _read_loop(self) -> None:
        buffer = b""
        while not self._stop.is_set():
            if self._fd < 0:
                return
            try:
                ready, _, _ = select.select([self._fd], [], [], 0.2)
                if not ready:
                    continue
                data = os.read(self._fd, 1024)
            except OSError:
                return
            if not data:
                return
            buffer += data
            try:
                buffer = self._parse_input(buffer)
            except Exception:
                buffer = b""

    def _parse_input(self, buffer: bytes) -> bytes:
        while buffer:
            mouse = _MOUSE_RE.match(buffer)
            if mouse:
                button, _col, row, release = (
                    int(mouse.group(1)), int(mouse.group(2)), int(mouse.group(3)), mouse.group(4),
                )
                if release == b"M" and button == 0:
                    self._click(row)
                buffer = buffer[mouse.end():]
                continue
            if buffer.startswith(b"\x1b[A"):
                self._move_focus(-1)
                buffer = buffer[3:]
                continue
            if buffer.startswith(b"\x1b[B"):
                self._move_focus(1)
                buffer = buffer[3:]
                continue
            if buffer.startswith(b"\x1b[5~") or buffer.startswith(b"\x1b[6~"):
                buffer = buffer[4:]
                continue
            if buffer == b"\x1b":
                return buffer  # maybe a longer sequence is still on the way
            ch = buffer[:1]
            buffer = buffer[1:]
            with self._lock:
                if ch in (b"\r", b"\n", b" "):
                    self._toggle_focus()
                elif ch in (b"t", b"T"):
                    self._toggle_kind("tool")
                elif ch in (b"r", b"R"):
                    self._toggle_kind("reasoning")
                elif ch in (b"x", b"X"):
                    self._toggle_last()
                elif ch in (b"a", b"A"):
                    self._expand_all(True)
                elif ch in (b"c", b"C"):
                    self._expand_all(False)
        return buffer

    # ------------------------------------------------------------------ state

    def set_phase(self, phase: str) -> None:
        with self._lock:
            self._phase = phase
            self._phase_started = time.monotonic()
            self._paint_footer()

    def set_steps(self, steps: int) -> None:
        with self._lock:
            self._steps = max(self._steps, int(steps or 0))
            self._paint_footer()

    def set_stats(self, stats: dict[str, Any]) -> None:
        """Latest backend telemetry; consumed by the next block header."""
        with self._lock:
            self._stats = dict(stats or {})

    def _stats_suffix(self) -> str:
        """Compact per-step telemetry from the backend's own counters."""
        stats, self._stats = self._stats, {}
        if not stats:
            return ""
        speed = stats.get("tokens_per_second")
        out_tokens = stats.get("output_tokens")
        if speed is None and out_tokens is None:
            return ""
        bits = []
        if out_tokens:
            bits.append(f"{out_tokens} out tok")
        if speed is not None:
            bits.append(f"{float(speed):.0f} tok/s")
        return " · " + " ".join(bits)

    # ------------------------------------------------------------------ events

    def note(self, text: str) -> None:
        self._emit(Block("note", _one_line(text, 200)))

    def reasoning(self, text: str, step: int = 0) -> None:
        body = text or ""
        header = f"thinking · {_compact_size(len(body))} chars"
        if step:
            header += f" · step {step}"
        with self._lock:
            header += self._stats_suffix()
            self._emit(
                Block("reasoning", header,
                      _bounded_lines(body, REASONING_CHARS, self._width - 4, MAX_BLOCK_LINES),
                      style="think")
            )

    def tool_started(self, name: str, args: dict[str, Any]) -> None:
        block = Block("tool", _tool_header(name, args, "…"), style="run")
        self._emit(block)
        self._pending = block

    def tool_finished(self, name: str, args: dict[str, Any], ok: bool,
                      duration: float, output: str, blocked: bool = False) -> None:
        status = "blocked" if blocked else ("ok" if ok else "failed")
        if not blocked:
            status += f" {duration:.2f}s"
        header = _tool_header(name, args, status)
        body = _tool_body(name, args, output, self._width - 4)
        style = "fail" if (blocked or not ok) else "ok"
        with self._lock:
            block = self._pending or Block("tool", header, body, style=style)
            self._pending = None
            if block in self._blocks:
                block.header = header
                block.body = body
                block.style = style
                self._repaint()
            else:
                self._emit(Block("tool", header, body, style=style))
            self._count_tool(ok, name, blocked)
            self._paint_footer()

    def tool_failed(self, name: str, args: dict[str, Any], error: str) -> None:
        with self._lock:
            block = self._pending
            if block is not None and block in self._blocks:
                block.header = _tool_header(name, args, f"failed · {_one_line(error, 120)}")
                block.style = "fail"
                self._pending = None
                self._repaint()
            else:
                self._emit(Block("tool", _tool_header(name, args, f"failed · {_one_line(error, 120)}"),
                                 style="fail"))
            self._count_tool(False, name)
            self._paint_footer()

    def turn(self, index: int, total: int, role: str, content: str) -> None:
        header = f"turn {index}/{total} · {role}"
        self._emit(Block("turn", header,
                         _bounded_lines(content, MESSAGE_CHARS, self._width - 4, 12),
                         style="dim"))

    def command_started(self, command: str) -> None:
        block = Block("command", f"$ {command}", style="run")
        self._emit(block)
        self._pending = block

    def command_finished(self, command: str, ok: bool, duration: float, output: str) -> None:
        header = f"$ {command} · {'ok' if ok else 'failed'} {duration:.1f}s"
        body = _bounded_lines(output, OUTPUT_CHARS, self._width - 4, MAX_BLOCK_LINES)
        with self._lock:
            block = self._pending
            self._pending = None
            if block is not None and block in self._blocks:
                block.header = header
                block.body = body
                block.style = "ok" if ok else "fail"
                self._repaint()
            else:
                self._emit(Block("command", header, body, style="ok" if ok else "fail"))
            self._paint_footer()

    def output(self, title: str, text: str, style: str = "ok", expanded: bool = True) -> None:
        self._emit(Block("output", title,
                         _bounded_lines(text, OUTPUT_CHARS, self._width - 4, 40),
                         expanded=expanded, style=style))

    def _count_tool(self, ok: bool, name: str, blocked: bool = False) -> None:
        if ok and not blocked:
            self._tools_ok += 1
        else:
            self._tools_failed += 1
        if name:
            self._last_tool = name

    # ------------------------------------------------------------------ rendering

    @staticmethod
    def _block_count(block: Block) -> int:
        return 1 + (len(block.body) if block.expanded else 0)

    def _block_lines(self, block: Block) -> list[tuple[str, str]]:
        if block.kind == "note":
            return [(_clip(block.header, self._width - 1), block.style or "dim")]
        marker = "▾" if block.expanded else "▸"
        focused = 0 <= self._focus < len(self._blocks) and self._blocks[self._focus] is block
        style = "focus" if focused else block.style
        lines = [(_clip(f"{marker} {block.header}", self._width - 1), style)]
        if block.expanded:
            for row in block.body:
                lines.append((_clip("  " + row, self._width - 1), "dim"))
        return lines

    def _total_lines(self) -> int:
        return sum(self._block_count(block) for block in self._blocks)

    def _tail_lines(self) -> list[tuple[str, str]]:
        need = min(self._total_lines(), self._region_bottom)
        rows: list[tuple[str, str]] = []
        for block in reversed(self._blocks):
            lines = self._block_lines(block)
            if len(rows) + len(lines) <= need:
                rows = lines + rows
                if len(rows) >= need:
                    break
            else:
                rows = lines[: need - len(rows)] + rows
                break
        return rows

    def _emit(self, block: Block) -> None:
        with self._lock:
            if not self._started or self._fd < 0 or self._broken:
                return
            self._blocks.append(block)
            if len(self._blocks) > MAX_BLOCKS:
                del self._blocks[: len(self._blocks) - MAX_BLOCKS]
            self._append(self._block_lines(block))
            self._paint_footer()

    def _append(self, lines: list[tuple[str, str]]) -> None:
        if not lines:
            return
        # Anchor to the bottom of the scroll region first: content always
        # continues from there, whatever else wrote to the terminal since.
        self._write(f"\033[{self._region_bottom};1H" if self._any_lines else "")
        prefix = "\r\n" if self._any_lines else ""
        payload = "\r\n".join(_styled(text, style) for text, style in lines)
        self._write(payload)
        self._any_lines = True

    def _repaint(self) -> None:
        if not self._started or self._fd < 0 or self._broken:
            return
        rows = self._tail_lines()
        previous = min(self._drawn_lines(), self._region_bottom)
        top = max(1, self._region_bottom - max(previous, len(rows)) + 1)
        parts = [f"\033[{row};1H\033[2K" for row in range(top, self._region_bottom + 1)]
        first = self._region_bottom - len(rows) + 1
        parts.extend(
            f"\033[{first + offset};1H{_styled(text, style)}"
            for offset, (text, style) in enumerate(rows)
        )
        parts.append(f"\033[{self._region_bottom};1H")
        self._write("".join(parts))

    def _drawn_lines(self) -> int:
        return min(self._total_lines(), self._region_bottom) if self._any_lines else 0

    def _paint_footer(self) -> None:
        if not self._started or self._fd < 0 or self._broken:
            return
        self._refresh_geometry()
        status = self._status_line()
        hint = _paint(HELP_HINT, "2")
        payload = [
            "\0337",
            f"\033[{self._height - 1};1H\033[2K{_clip_styled(hint, self._width - 1)}",
            f"\033[{self._height};1H\033[2K{_clip_styled(status, self._width - 1)}",
            "\0338",
        ]
        self._write("".join(payload))

    def _clear_footer(self) -> None:
        parts = []
        for row in (self._height - 1, self._height):
            parts.append(f"\033[{row};1H\033[2K")
        self._write("".join(parts))

    def _refresh_geometry(self) -> None:
        if self._fd < 0:
            return
        try:
            size = os.get_terminal_size(self._fd)
        except OSError:
            return
        lines, columns = size.lines, size.columns
        if lines == self._height and columns == self._width:
            return
        region = lines - FOOTER_ROWS
        if region < MIN_REGION_ROWS:
            return
        self._height, self._width = lines, columns
        self._region_bottom = region
        self._write(f"\033[1;{region}r")
        self._write(f"\033[{region};1H")
        self._repaint()

    def _status_line(self) -> str:
        mark = _paint("✓", "32") if self._finished else _paint(
            SPINNER[int(time.monotonic() * 10) % len(SPINNER)], "36"
        )
        bits = [mark]
        head = " ".join(
            part for part in (
                self._suite,
                f"{self._index}/{self._total}" if self._total else "",
                self._case_id,
            )
            if part
        )
        if head:
            bits.append(head)
        if self._profile:
            bits.append(self._profile)
        bits.append(_paint(self._phase, "36"))
        total = _clock(time.monotonic() - self._started_at)
        phase = _clock(time.monotonic() - self._phase_started)
        bits.append(total if phase == total else f"{phase} / {total}")
        steps = f"step {self._steps}" if not self._max_steps else f"step {self._steps}/{self._max_steps}"
        bits.append(steps)
        if self._tools_ok or self._tools_failed:
            tools = _paint(f"{self._tools_ok} ok", "32")
            if self._tools_failed:
                tools += " " + _paint(f"{self._tools_failed} failed", "31")
            bits.append(tools)
        if self._last_tool:
            bits.append(f"last {self._last_tool}")
        return " · ".join(bits)

    # ------------------------------------------------------------------ interaction

    def _row_of(self, line_index: int) -> int:
        return self._region_bottom - self._total_lines() + line_index

    def _click(self, row: int) -> None:
        with self._lock:
            if not self._blocks or self._fd < 0:
                return
            index = 0
            for block in self._blocks:
                if self._row_of(index) == row:
                    self._toggle_block(block)
                    return
                index += self._block_count(block)

    def _toggle_block(self, block: Block) -> None:
        if not block.body:
            return
        block.expanded = not block.expanded
        self._focus = self._blocks.index(block) if block in self._blocks else -1
        self._repaint()
        self._paint_footer()

    def _toggle_kind(self, kind: str) -> None:
        for block in reversed(self._blocks):
            if block.kind == kind and block.body:
                self._toggle_block(block)
                return

    def _toggle_last(self) -> None:
        for block in reversed(self._blocks):
            if block.body:
                self._toggle_block(block)
                return

    def _expand_all(self, expanded: bool) -> None:
        for block in self._blocks:
            if block.body:
                block.expanded = expanded
        self._repaint()
        self._paint_footer()

    def _move_focus(self, delta: int) -> None:
        if not self._blocks:
            return
        self._focus = max(0, min(len(self._blocks) - 1, self._focus + delta))
        self._repaint()
        self._paint_footer()

    def _toggle_focus(self) -> None:
        if 0 <= self._focus < len(self._blocks):
            self._toggle_block(self._blocks[self._focus])

    # ------------------------------------------------------------------ finish

    def finish(self) -> None:
        with self._lock:
            self._finished = True
            self._paint_footer()


__all__ = ["Block", "TerminalUI", "is_active", "live_enabled", "note", "quiet_stdout", "set_sink"]