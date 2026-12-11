"""Download the three FaithEval test sets via Hugging Face's rows API."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import requests

from . import DATA_DIR, TASKS

API = "https://datasets-server.huggingface.co/rows"


def download(task: str, out_dir: Path, page: int = 100) -> Path:
    dataset = f"Salesforce/FaithEval-{task}-v1.0"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{task}__test.jsonl"
    rows: list[dict] = []
    total: int | None = None
    offset = 0
    while total is None or offset < total:
        response = requests.get(
            API, params={"dataset": dataset, "config": "default", "split": "test",
                         "offset": offset, "length": page}, timeout=60,
        )
        response.raise_for_status()
        payload = response.json()
        total = int(payload.get("num_rows_total") or 0)
        batch = payload.get("rows") or []
        if not batch:
            break
        rows.extend(entry["row"] for entry in batch)
        offset += len(batch)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            row = dict(row)
            row["task"] = task
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bench.download")
    parser.add_argument("--tasks", default=",".join(TASKS))
    parser.add_argument("--page", type=int, default=100)
    args = parser.parse_args()
    for task in [t.strip() for t in args.tasks.split(",") if t.strip()]:
        target = download(task, DATA_DIR, args.page)
        print(f"{task}: {sum(1 for _ in target.open())} rows -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
