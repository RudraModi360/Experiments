"""Download JSONSchemaBench splits as JSONL via Hugging Face's rows API.

Avoids parquet/pyarrow: only ``requests`` is needed.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import requests

API = "https://datasets-server.huggingface.co/rows"
DATASET = "epfl-dlab/JSONSchemaBench"


def download(config: str, split: str, out_dir: Path, page: int = 100) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{config}__{split}.jsonl"
    rows: list[dict] = []
    total: int | None = None
    offset = 0
    while total is None or offset < total:
        response = requests.get(
            API,
            params={"dataset": DATASET, "config": config, "split": split,
                    "offset": offset, "length": page},
            timeout=60,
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
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bench.download")
    parser.add_argument("--configs", default="Github_trivial,Github_easy,Glaiveai2K")
    parser.add_argument("--split", default="test")
    parser.add_argument("--page", type=int, default=100)
    args = parser.parse_args()
    from . import DATA_DIR
    for config in [c.strip() for c in args.configs.split(",") if c.strip()]:
        target = download(config, args.split, DATA_DIR, args.page)
        print(f"{config}/{args.split}: {sum(1 for _ in target.open())} rows -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
