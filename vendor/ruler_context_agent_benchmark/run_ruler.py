#!/usr/bin/env python3
"""Run the RULER-style context-budget stress benchmark (args forwarded).

SUT: provider=nvidia, model=qwen/qwen4-35b-a3b,
endpoint=https://integrate.api.nvidia.com/v1/chat/completions
Gate matrix: tasks x fractions {0.80, 0.875, 0.95} x 2 seeds at num_ctx=32768.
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
    "--model", "qwen/qwen4-35b-a3b",
    "--base-url", "https://integrate.api.nvidia.com/v1/chat/completions",
    "--api-key-env", "NVIDIA_API_KEY",
    "--num-ctx", "32768",
    "--num-predict", "8192",
    "--temperature", "0.0",
    "--timeout", "300",
    "--rpm", "8",
    "--max-steps", "8",
    "--prompt", "ruler",
    "--out", str(BENCH_DIR / "results"),
]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = [str(PY), "-m", "rbench.cli", *SUT_ARGS, *argv]
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=str(BENCH_DIR))


if __name__ == "__main__":
    raise SystemExit(main())
