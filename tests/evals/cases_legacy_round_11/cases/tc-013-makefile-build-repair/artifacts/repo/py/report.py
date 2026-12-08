#!/usr/bin/env python3
"""Python wrapper that runs the compiled C binary bin/faststats."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    binary = root / "bin" / "faststats"
    sample = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "data" / "samples.txt"
    if not binary.is_file():
        print(f"Binary not found: {binary}", file=sys.stderr)
        return 1
    proc = subprocess.run([str(binary), str(sample)], capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        return proc.returncode
    print(proc.stdout.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
