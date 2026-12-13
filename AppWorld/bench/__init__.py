"""AppWorld adapter for the local ``context_agent`` SUT."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_EXPERIMENTS = Path(__file__).resolve().parents[2]
if str(_EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(_EXPERIMENTS))

from context_agent.env import load_env_file  # noqa: E402

load_env_file(_EXPERIMENTS / ".env")

BENCH_DIR = Path(__file__).resolve().parent
REPO_DIR = BENCH_DIR.parent
os.environ.setdefault("APPWORLD_ROOT", str(REPO_DIR))

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "REPO_DIR"]
