"""Run logging, live progress and the LLM-call heartbeat.

A V2 ingest is thousands of LLM calls (compaction passes, note digests, the
answer turn) and takes tens of minutes, so "is it working or is it wedged?" has
to be answerable from the terminal alone. This module provides:

- ``log(stage, message)``  -- one flushed, timestamped line.
- ``RunStats``             -- the shared counters every LLM call updates.
- ``Heartbeat``            -- a daemon thread that prints a status line whenever
                              nothing has been logged for a while, including
                              calls made, calls still expected, and an ETA.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Dict, Optional

QUIET = False

GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
DIM = "\033[2m"
RESET = "\033[0m"


def status_mark(status: int) -> str:
    """Green for 2xx, red otherwise — so a failed HTTP call is visible at a glance."""
    color = GREEN if 200 <= status < 300 else RED
    return f"{color}{status}{RESET}"


def log(stage: str, message: Any) -> None:
    if QUIET:
        return
    print(f"[{time.strftime('%H:%M:%S')}] [{stage}] {message}", file=sys.stdout, flush=True)


def preview(text: Any, limit: int = 160) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[:limit] + "…"


def _hm(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}h{minutes:02d}m" if hours else (f"{minutes}m{secs:02d}s" if minutes else f"{secs}s")


class RunStats:
    """Every counter the console, the heartbeat and the final report read."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.calls_total = 0
        self.calls_by_kind: Dict[str, int] = {}
        self.retries = 0
        self.throttled_seconds = 0.0
        self.llm_seconds = 0.0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.unit = "(idle)"
        self.unit_index = 0
        self.unit_total = 0
        self.est_calls_total: Optional[int] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ updates
    def set_unit(self, label: str, index: int = 0, total: int = 0,
                 est_calls: Optional[int] = None) -> None:
        """Announce the unit of work now in flight (one trajectory, one digest...)."""
        with self._lock:
            self.unit = label
            self.unit_index = index
            self.unit_total = total
            if est_calls is not None:
                self.est_calls_total = est_calls

    def call(self, kind: str, seconds: float, status: int, prompt_tokens: int = 0,
             completion_tokens: int = 0, retried: bool = False) -> None:
        with self._lock:
            self.calls_total += 1
            self.calls_by_kind[kind] = self.calls_by_kind.get(kind, 0) + 1
            self.llm_seconds += seconds
            if 200 <= status < 300:
                self.prompt_tokens += prompt_tokens
                self.completion_tokens += completion_tokens
            if retried:
                self.retries += 1

    def throttle(self, seconds: float) -> None:
        with self._lock:
            self.throttled_seconds += seconds

    # ------------------------------------------------------------------ derived
    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def eta_seconds(self) -> Optional[float]:
        """Seconds of work left, from the observed call rate against the plan."""
        with self._lock:
            est, done = self.est_calls_total, self.calls_total
        if not est or done <= 0 or done >= est:
            return None
        rate = done / max(1e-6, self.elapsed)
        return (est - done) / max(1e-6, rate)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "elapsed_s": round(self.elapsed, 1),
                "calls_total": self.calls_total,
                "calls_by_kind": dict(self.calls_by_kind),
                "est_calls_total": self.est_calls_total,
                "llm_seconds": round(self.llm_seconds, 1),
                "throttled_seconds": round(self.throttled_seconds, 1),
                "retries": self.retries,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "calls_per_minute": round(self.calls_total / max(1e-6, self.elapsed / 60), 2),
            }

    # ------------------------------------------------------------------ printing
    def status_line(self) -> str:
        done = self.calls_total
        est = self.est_calls_total
        eta = self.eta_seconds()
        pacing = ""
        if est:
            pacing = f"/~{est} ({100.0 * done / max(1, est):.0f}%)"
        eta_text = f" | ETA {_hm(eta)}" if eta is not None else ""
        unit = f"{self.unit}"
        if self.unit_total:
            unit += f" [{self.unit_index}/{self.unit_total}]"
        return (f"calls={done}{pacing} | unit={unit} | "
                f"llm={_hm(self.llm_seconds)} idle={_hm(self.elapsed - self.llm_seconds)} | "
                f"throttled={_hm(self.throttled_seconds)} retries={self.retries}{eta_text}")

    def print_heartbeat(self) -> None:
        log("hb", self.status_line())


class Heartbeat:
    """Print ``RunStats.status_line()`` every ``interval`` seconds of quiet.

    Threaded rather than called inline, because a single compaction call can
    take minutes on a reasoning model and silence is indistinguishable from a
    hang without it.
    """

    def __init__(self, stats: RunStats, interval: float = 30.0) -> None:
        self.stats = stats
        self.interval = max(5.0, float(interval))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.stats.print_heartbeat()

    def start(self) -> "Heartbeat":
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="lmev2-heartbeat", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


# Process-global stats object, so the LLM tracer, the runner and the heartbeat
# all report the same numbers without threading it through the agent internals.
STATS = RunStats()