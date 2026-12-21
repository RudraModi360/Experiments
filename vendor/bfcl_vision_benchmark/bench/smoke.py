"""Diverse 5-case smoke (fixed ids, same mix as the 2026-12-19 smoke-vision-v1 run)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import REPO_DIR
from .dataset import load_cases
from .runner import run_case
from .score import score_case

SMOKE_IDS = [
    "multiple_120",
    "live_multiple_985-216-0",
    "irrelevance_96",
    "live_irrelevance_120-9-0",
    "live_irrelevance_268-57-3",
]


def run_smoke(args: Any) -> int:
    cases = {c.id: c for c in load_cases(
        ["multiple", "live_multiple", "irrelevance", "live_irrelevance"])}
    selected = [cases[i] for i in SMOKE_IDS if i in cases]
    out = Path(args.out) / "smoke-vision-v2"
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    correct = 0
    for case in selected:
        home = out / "sessions" / case.id.replace("/", "_")
        record = run_case(case, args, home)
        record["score"] = score_case(case, record["predicted_calls"])
        correct += 1 if record["score"]["valid"] else 0
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{case.id} [{case.category}] gold={case.gold} "
              f"pred={record['predicted_calls']} vision={record.get('vision_calls')} "
              f"-> {record['score']}", flush=True)
    print(f"smoke: {correct}/{len(selected)} correct -> {records_path}")
    return 0
