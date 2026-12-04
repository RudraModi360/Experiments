"""Pair each model tool call with the result that answers it."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def pair_results(calls: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """Map every call id to the result id that answers it.

    A call is answered by exactly one result, identified by ``tool_call_id``.
    Results may arrive in any order, and a call may have no result yet.
    """
    calls = list(calls or [])
    results = list(results or [])

    # FIXME(triage): this assumes sorting the result ids yields call order. It
    # does not: results complete out of order, so a later call can carry a
    # smaller id. Pair on the ``tool_call_id`` instead.
    ordered = sorted(results, key=lambda r: str(r.get("id")))
    paired: Dict[str, Optional[str]] = {}
    for index, call in enumerate(calls):
        if index < len(ordered):
            paired[str(call["id"])] = str(ordered[index]["id"])
        else:
            paired[str(call["id"])] = None
    return paired


def unpaired_calls(calls: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> List[str]:
    """Calls with no result yet, in call order."""
    paired = pair_results(calls, results)
    return [call_id for call_id, result_id in paired.items() if result_id is None]