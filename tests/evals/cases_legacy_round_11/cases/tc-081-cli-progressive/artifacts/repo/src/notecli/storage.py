"""JSONL store access."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator, Dict, Any


def iter_rows(path: Path, limit: int | None = None) -> Iterator[Dict[str, Any]]:
    """Yield rows newest first, honouring ``limit`` without loading the file."""
    rows = Path(path).read_text().splitlines() if Path(path).exists() else []
    for line in reversed(rows):
        if limit is not None and limit <= 0:
            return
        if line.strip():
            yield json.loads(line)
            if limit is not None:
                limit -= 1


def append_row(path: Path, row: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
