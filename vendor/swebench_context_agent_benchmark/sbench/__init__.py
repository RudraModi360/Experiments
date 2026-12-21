"""SWE-bench Verified adapter for context_agent capability testing.

Capability: output clearing & file tracker sync. The agent resolves real
GitHub issues in per-instance repo checkouts with its full tool surface;
post-run audit compares the agent's file tracker against the filesystem
and counts clearing/staleness handling in its context history, then
FAIL_TO_PASS tests verify the fix.
"""
from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent.parent


def _find_experiments() -> Path:
    for parent in BENCH_DIR.parents:
        if (parent / "context_agent").is_dir():
            return parent
    return BENCH_DIR.parents[1]


_EXPERIMENTS = _find_experiments()
if str(_EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(_EXPERIMENTS))

from context_agent.env import load_env_file  # noqa: E402

load_env_file(_EXPERIMENTS / ".env")

DATA_DIR = BENCH_DIR / "data"
RESULTS_DIR = BENCH_DIR / "results"
REPOS_DIR = DATA_DIR / "repos"

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "DATA_DIR", "RESULTS_DIR", "REPOS_DIR"]
