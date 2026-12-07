"""Tiny timestamped logger shared by the LongMemEval probe.

Every line is flushed so the user can watch a long instance being ingested and
spot an error while it happens, instead of only seeing "1/21 running".
"""

from __future__ import annotations

import sys
import time
from typing import Any

QUIET = False

GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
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
