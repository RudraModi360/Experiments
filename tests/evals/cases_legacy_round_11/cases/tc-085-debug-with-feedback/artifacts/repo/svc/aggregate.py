"""Aggregation - BUG 3: sorting before grouping destroys region order."""
from __future__ import annotations

from typing import Dict, List

from .model import Row


def by_region(rows: List[Row]) -> Dict[str, float]:
    totals: Dict[str, float] = {}
    ordered = sorted(rows, key=lambda r: r.value)  # BUG: sort must not happen
    for row in ordered:
        totals[row.region] = totals.get(row.region, 0.0) + row.value
    return totals
