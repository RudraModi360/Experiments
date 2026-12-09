"""JSONSchemaBench adapter for the local ``context_agent`` SUT.

Lives entirely in this checkout. The validator uses the small ``jsonschema``
package installed in the workspace venv.
"""
from __future__ import annotations

import sys
from pathlib import Path

_EXPERIMENTS = Path(__file__).resolve().parents[2]
if str(_EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(_EXPERIMENTS))

from context_agent.env import load_env_file  # noqa: E402

load_env_file(_EXPERIMENTS / ".env")

BENCH_DIR = Path(__file__).resolve().parent
REPO_DIR = BENCH_DIR.parent
DATA_DIR = REPO_DIR / "data"

__all__ = ["_EXPERIMENTS", "BENCH_DIR", "REPO_DIR", "DATA_DIR"]
