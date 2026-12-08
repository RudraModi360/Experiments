"""Row model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass
class Row:
    key: str
    value: float
    region: str


def parse(lines: List[str]) -> List[Row]:
    rows = []
    for line in lines:
        parts = line.split(",")
        if len(parts) != 3:
            continue
        rows.append(Row(parts[0], float(parts[1]), parts[2]))
    return rows
