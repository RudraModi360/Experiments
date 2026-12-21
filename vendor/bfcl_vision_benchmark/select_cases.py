#!/usr/bin/env python3
"""Emit the fixed 30-case selection (the 2026-12-19 vision30 ids).

The original stratified selection used seed 1234 with a per-category
shuffle whose exact RNG sequencing could not be reproduced during the
2026-12-20 rebuild (overlap 1-2/30). The authoritative frozen ids are the
``selected_ids`` in ``results/vision30-qwen4-v1/config.json``; run the
no-vision control with ``--ids`` from this script so both arms use
identical cases.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def selected_ids() -> list[str]:
    cfg = json.loads((HERE / "results" / "vision30-qwen4-v1" / "config.json")
                     .read_text(encoding="utf-8"))
    return list(cfg["selected_ids"])


if __name__ == "__main__":
    print(",".join(selected_ids()))
