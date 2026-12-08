"""Ingestion pipeline - BUG 1: the last row is dropped by an off-by-one."""
from __future__ import annotations

from typing import List, Sequence

from .model import Row, parse


def ingest(records: Sequence[str]) -> List[Row]:
    parsed = parse(records)
    # BUG: `- 1` drops the final record. Fix: iterate over every parsed row.
    return parsed[:-1] if parsed else []
