"""A process-wide request-rate limiter (requests per minute).

The hosted NVIDIA NIM gateway does not publish a hard ceiling, so the probe
enforces its own ceiling: ``--rpm 30`` spaces every outbound request at least
``60/rpm`` seconds apart. The limiter is a module singleton shared by the
agent's HTTP session *and* the judge, so the two together still respect it.
"""

from __future__ import annotations


import threading
import time
from typing import Optional


class RateLimiter:
    """Minimum-spacing limiter: at most ``rpm`` acquisitions per minute."""

    def __init__(self, rpm: float = 0.0) -> None:
        self.rpm = float(rpm or 0.0)
        self.min_interval = 60.0 / self.rpm if self.rpm > 0 else 0.0
        self._lock = threading.Lock()
        self._next_at = 0.0
        self.total_waited = 0.0
        self.acquisitions = 0

    @property
    def enabled(self) -> bool:
        return self.min_interval > 0

    def acquire(self) -> float:
        """Block until the next request is allowed; return seconds waited."""
        if not self.enabled:
            return 0.0
        waited = 0.0
        with self._lock:
            now = time.monotonic()
            if now < self._next_at:
                waited = self._next_at - now
                self._next_at += self.min_interval
            else:
                self._next_at = now + self.min_interval
            self.acquisitions += 1
            self.total_waited += waited
        if waited > 0:
            time.sleep(waited)
        return waited


# Shared by the SUT session wrapper and the judge.
LIMITER: Optional[RateLimiter] = None


def configure(rpm: float) -> RateLimiter:
    global LIMITER
    LIMITER = RateLimiter(rpm)
    return LIMITER


def acquire() -> float:
    return LIMITER.acquire() if LIMITER is not None else 0.0


def status() -> str:
    if LIMITER is None or not LIMITER.enabled:
        return "rpm=off"
    return (f"rpm={LIMITER.rpm:g} (min spacing {LIMITER.min_interval:.2f}s) "
            f"waited {LIMITER.total_waited:.0f}s over {LIMITER.acquisitions} calls")