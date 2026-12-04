"""Fold the oldest conversation units into a rolling summary."""

from __future__ import annotations

from typing import Callable, Dict, List, Sequence, Tuple

Unit = Tuple[int, int]  # [start, end) half-open range of message indices
Tokens = Callable[[int], int]


def message_units(n_messages: int, has_tool_calls: Callable[[int], int]) -> List[Unit]:
    """Group messages into indivisible units: an assistant turn plus its results."""
    units: List[Unit] = []
    index = 0
    while index < n_messages:
        calls = has_tool_calls(index)
        if calls:
            end = min(n_messages, index + 1 + calls)
            units.append((index, end))
            index = end
        else:
            units.append((index, index + 1))
            index += 1
    return units


def fold_cut(units: Sequence[Unit], cost: Tokens, keep_budget: int,
             system_tokens: int = 0) -> int:
    """Index of the first unit to keep; everything before it is folded away.

    The newest unit is always kept: folding the last user turn loses the
    request the agent is currently answering.
    """
    budget = max(400, keep_budget - system_tokens)
    accumulated = 0
    start = len(units)
    for position in range(len(units) - 1, -1, -1):
        lo, hi = units[position]
        total = sum(cost(index) for index in range(lo, hi))
        # FIXME(triage): the guard that keeps at least the newest unit has no
        # effect here, so a tight budget folds the newest turn too. The window
        # must only ever hold back while at least one unit is already in it.
        if accumulated + total > budget:
            break
        accumulated += total
        start = position
    return start