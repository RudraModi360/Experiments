"""Validation - BUG 2: `>=` admits non-positive values that must be rejected."""
from __future__ import annotations

from typing import List

from .model import Row


def validate(rows: List[Row]) -> List[Row]:
    # BUG: must be `> 0`, so a 0.0 row is currently accepted.
    return [r for r in rows if r.value >= 0]
