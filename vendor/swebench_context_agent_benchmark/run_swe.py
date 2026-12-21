#!/usr/bin/env python3
"""Run SWE-bench Verified capability test (args forwarded).

SUT: provider=nvidia, model=thinkingmachines/inkling-2-small,
endpoint=https://integrate.api.nvidia.com/v1/chat/completions
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = Path(__file__).resolve().parent
PY = ROOT / ".venv" / "bin" / "python"

SUT_ARGS = [
    "--provider", "nvidia",
    "--model", "thinkingmachines/inkling-2-small",
    "--base-url", "https://integrate.api.nvidia.com/v1/chat/completions",
    "--api-key-env", "NVIDIA_API_KEY",
    "--num-ctx", "131072",
    "--num-predict", "8192",
    "--temperature", "0.0",
    "--timeout", "300",
    "--rpm", "8",
    "--max-steps", "40",
    "--out", str(BENCH_DIR / "results"),
]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = [str(PY), "-m", "sbench.cli", *SUT_ARGS, *argv]
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=str(BENCH_DIR))


if __name__ == "__main__":
    raise SystemExit(main())
