"""RULER-style context-budget stress adapter for the local ``context_agent`` SUT.

Capability: High utilisation context budget stress (80-95% of num_ctx).
Generators follow NVIDIA/RULER task templates/configs (cloned in ../RULER);
scoring uses RULER's string_match_all metric.
"""
from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent.parent
RULER_DIR = BENCH_DIR / "RULER"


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
WORDS_FILE = RULER_DIR / "scripts" / "data" / "synthetic" / "json" / "english_words.json"

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "RULER_DIR", "DATA_DIR", "RESULTS_DIR", "WORDS_FILE"]
