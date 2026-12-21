"""OCR capability adapter for the local ``context_agent`` SUT (vision round).

Natural-mode evaluation: the case image is copied into a fresh agent home and
the prompt points at it; the agent must use its real ``view_image`` tool.
Scoring: OCRBench normalized exact/substring, DocVQA ANLS, ChartQA relaxed 5%.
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
SLICE_DIR = DATA_DIR / "slice30"

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "REPO_DIR", "DATA_DIR", "SLICE_DIR"]
