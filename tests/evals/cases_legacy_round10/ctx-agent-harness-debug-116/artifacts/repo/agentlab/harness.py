"""Glue: the three internals wired into one turn."""

from __future__ import annotations

from typing import Any, Dict, List

from .compaction import fold_cut, message_units
from .context_budget import Budget, needs_maintenance


def run_turn(view_tokens: int, budget: Budget, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One agent turn: maintain the context if needed, then report what it did."""
    if not needs_maintenance(view_tokens, budget):
        return {"maintained": False, "fold_cut": len(history), "kept_units": 0}

    total = len(history)

    def _tool_calls(index: int) -> int:
        message = history[index] if 0 <= index < total else {}
        return len(message.get("tool_calls") or [])

    def _cost(index: int) -> int:
        message = history[index] if 0 <= index < total else {}
        return len(str(message.get("content") or "")) + 6

    units = message_units(total, _tool_calls)
    cut = fold_cut(units, _cost, budget.keep, system_tokens=0)
    return {"maintained": True, "fold_cut": cut, "kept_units": len(units) - cut}