"""Terminal-Bench vision-discipline adapter for the local ``context_agent`` SUT.

Harbor-native custom agent (see ``bench/agent.py``): the real context_agent
runs on the host and its file/bash tools are delegated into the task
container. ``context_agent/`` itself is never modified.
"""
from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
REPO_DIR = BENCH_DIR.parent


def _find_experiments() -> Path:
    for parent in BENCH_DIR.parents:
        if (parent / "context_agent").is_dir():
            return parent
    return BENCH_DIR.parents[3]


_EXPERIMENTS = _find_experiments()
if str(_EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(_EXPERIMENTS))

from context_agent.env import load_env_file  # noqa: E402

load_env_file(_EXPERIMENTS / ".env")

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "REPO_DIR"]
