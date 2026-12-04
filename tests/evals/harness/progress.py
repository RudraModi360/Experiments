"""Live per-case progress for eval runs.

``deepeval test run`` runs pytest with ``-s``: nothing is captured, so every
library that prints shares the terminal with the harness.  ``CaseProgress``
renders the case instead of printing it:

* an interactive terminal gets :mod:`tests.evals.harness.tui` - one collapsible
  block per reasoning step, tool call and tool result, verification command and
  serving fallback, with the case status and a live timer pinned to the bottom;
* everything else (CI, redirected output, xdist workers) gets the static
  ``[eval]`` start/finish lines, which land in the run log.

Disable the live UI with ``EVAL_TUI=0`` (or the older ``EVAL_LIVE_PROGRESS=0``).

The object is also the event sink for the case: the recorder, the agent, the
checker and the serving/judge loggers all report through it, and a failure in
one of those callbacks must never break a case.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Optional

from .tui import TerminalUI, set_sink


def _print_is_tty() -> bool:
    """Whether a plain ``print`` already reaches the terminal (no capture)."""
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def _mirror_to_tty(text: str) -> None:
    """Write a static line to the terminal when pytest captured stdout."""
    if _print_is_tty():
        return
    try:
        with open("/dev/tty", "w", encoding="utf-8") as handle:
            print(text, file=handle, flush=True)
    except OSError:  # no controlling terminal - the log is the only output
        pass


class CaseProgress:
    """Per-case status: a live terminal UI, or static ``[eval]`` lines."""

    def __init__(
        self,
        case: Any,
        index: int,
        total: int,
        *,
        suite: str = "single",
        stream: Optional[Any] = None,
    ) -> None:
        self.case = case
        self.index = int(index)
        self.total = int(total)
        self.suite = suite
        self.phase = "workspace"
        self.started = time.monotonic()
        self.steps = 0
        self.tools = 0
        self.tool_errors = 0
        self.last_tool = ""
        self._finished = False
        self._tui = TerminalUI(
            case_id=str(getattr(case, "id", "") or ""),
            index=self.index,
            total=self.total,
            suite=suite,
            profile=str(getattr(case, "profile", "") or ""),
            max_steps=int(getattr(getattr(case, "workspace", None), "max_steps", 0) or 0),
        )
        # An injected *stream* means the caller captured output for us; the
        # terminal is then theirs, so fall back to the static log lines.
        self._live = self._tui.start() if stream is None else False

    # ------------------------------------------------------------------ lifecycle

    def __enter__(self) -> "CaseProgress":
        if self._live:
            set_sink(self.note)
            return self
        self._static_line(
            f"[eval] {self._head()} "
            f"| profile={getattr(self.case, 'profile', '') or 'case'} | starting"
        )
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if not self._finished:
            self.finish(error=f"{exc_type.__name__}: {exc}" if exc_type is not None else None)
        return False

    def close(self) -> None:
        if self._live:
            set_sink(None)
            self._tui.close()

    # ------------------------------------------------------------------ phases

    def set_phase(self, phase: str) -> None:
        """Mark the current stage (workspace / agent / checks / judging / report)."""
        self.phase = phase
        if self._live:
            self._tui.set_phase(phase)

    # ------------------------------------------------------------------ agent events

    def on_step(self, steps: int) -> None:
        """Cumulative model-call count for the case (or the current turn)."""
        try:
            self.steps = max(self.steps, int(steps))
        except (TypeError, ValueError):
            return
        if self._live:
            self._tui.set_steps(self.steps)

    def on_stats(self, stats: dict[str, Any]) -> None:
        """Latest backend telemetry (tokens, throughput, time to first token)."""
        if self._live and stats:
            self._tui.set_stats(stats)

    def on_reasoning(self, text: str, step: int = 0) -> None:
        """The chain-of-thought the model produced for one step."""
        if self._live and text:
            self._tui.reasoning(str(text), step or self.steps)

    def on_tool_start(self, name: str, args: Any) -> None:
        """A tool call is about to run."""
        if self._live:
            self._tui.tool_started(str(name), args if isinstance(args, dict) else {"value": args})

    def on_tool_end(self, name: str, args: Any, ok: bool, duration: float, output: str) -> None:
        """A tool call finished; ``ok``/``output`` are the final, post-repair state."""
        self.tools += 1
        if not ok:
            self.tool_errors += 1
        self.last_tool = str(name)
        if self._live:
            self._tui.tool_finished(
                str(name), args if isinstance(args, dict) else {"value": args},
                bool(ok), float(duration or 0.0), str(output or ""),
            )

    def on_turn(self, index: int, total: int, role: str, content: str) -> None:
        """A conversation turn started or ended."""
        if self._live:
            self._tui.turn(int(index), int(total), str(role), str(content or ""))

    def on_command_start(self, command: str) -> None:
        """A workspace setup or verification command started."""
        if self._live:
            self._tui.command_started(str(command))

    def on_command_end(self, command: str, ok: bool, duration: float, output: str) -> None:
        if self._live:
            self._tui.command_finished(
                str(command), bool(ok), float(duration or 0.0), str(output or "")
            )

    # ------------------------------------------------------------------ logs

    def note(self, text: str) -> None:
        """One harness log line (serving fallback, judge chain switch, ...)."""
        if self._live:
            self._tui.note(str(text))
            if not _print_is_tty():
                # The UI is not captured by pytest, so keep the log trail too.
                print(text, flush=True)

    # ------------------------------------------------------------------ finish

    def finish(self, result: Any = None, error: Optional[str] = None) -> None:
        """Show the final block/line and stop rendering."""
        if self._finished:
            return
        self._finished = True
        line = self._final_line(result, error)
        if self._live:
            if result is not None:
                text = str(getattr(result, "final_output", "") or "")
                style = "fail" if error else ("ok" if text else "dim")
                title = "answer" if not error else f"failed · {error.splitlines()[0][:80]}"
                self._tui.output(title, text or "(no output)", style=style)
            elif error:
                self._tui.output("failed", str(error), style="fail")
            if not _print_is_tty():
                print(line, flush=True)
            self._tui.finish()
            self.close()
            return
        self._static_line(line)

    # ------------------------------------------------------------------ helpers

    def _head(self) -> str:
        suite = f"{self.suite} " if self.suite else ""
        return f"{suite}{self.index}/{self.total} {getattr(self.case, 'id', '')}"

    def _static_line(self, text: str) -> None:
        """Print a static line to the log and, when captured, the terminal."""
        print(text, flush=True)
        _mirror_to_tty(text)

    def _final_line(self, result: Any, error: Optional[str]) -> str:
        # Use wall time so the final line matches the live clock (workspace
        # setup, agent run, judging and report all count).
        duration = time.monotonic() - self.started
        if result is not None:
            steps = int(getattr(result, "steps", 0) or 0)
            calls = list(getattr(result, "tool_calls", []) or [])
            tools = len(calls)
            failed = sum(1 for call in calls if not getattr(call, "ok", True))
            model = str(getattr(result, "model", "") or "").strip()
        else:
            steps, tools, failed, model = self.steps, self.tools, self.tool_errors, ""
        bits = [self._head(), "ok" if not error else "FAIL", f"{duration:.1f}s"]
        if steps:
            bits.append(f"{steps} step" + ("" if steps == 1 else "s"))
        if tools:
            bits.append(f"{tools} tool" + ("" if tools == 1 else "s"))
        if failed:
            bits.append(f"{failed} failed")
        if result is not None:
            if getattr(result, "timed_out", False):
                bits.append("timeout")
            if getattr(result, "truncated", False):
                bits.append("truncated")
        if model:
            bits.append(model)
        return "[eval] " + " | ".join(bits)


__all__ = ["CaseProgress"]