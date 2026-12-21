"""BFCL vision tool-selection adapter for the local ``context_agent`` SUT.

Rebuilt 2026-12-20 from the sibling adapter in
``vendor/BFCL/berkeley-function-call-leaderboard/bench/`` (the original vision
harness sources were lost; only ``__pycache__`` remained). Adds optional
registration of the agent's real ``view_image`` vision tool so false
vision-trigger rates can be measured on BFCL multiple/irrelevance cases.
Deterministic AST-style scoring against ``possible_answer`` ground truth.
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

DATA_DIR = REPO_DIR / "data"

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "REPO_DIR", "DATA_DIR"]
