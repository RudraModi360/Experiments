"""Load LongMemEval instances and turn them into replay turns.

The released `longmemeval_s_cleaned.json` is ~277 MB / 500 instances. Loading
every Python object at once is unnecessary for a pilot, so `iter_instances`
scans the top-level JSON array and decodes only the requested ids.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Union

IdSet = Optional[Union[Set[str], List[str], str]]


def iter_instances(path: Union[str, Path], wanted: IdSet = None) -> Iterator[dict]:
    """Yield instances from a LongMemEval JSON file, optionally filtered by id.

    Works with the pretty-printed array published on HuggingFace and tolerates a
    truncated tail (only complete objects are decoded).
    """
    text = Path(path).read_text(encoding="utf-8")
    need = None if wanted is None else set(wanted)
    start: Optional[int] = None
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if start is None:
            if char == "{":
                start, depth = index, 1
            continue
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                item = json.loads(text[start:index + 1])
                if need is None or item.get("question_id") in need:
                    yield item
                start = None


def load_instances(path: Union[str, Path], wanted: IdSet = None, limit: Optional[int] = None) -> List[dict]:
    rows: List[dict] = []
    for row in iter_instances(path, wanted):
        rows.append(row)
        if limit is not None and len(rows) >= limit:
            break
    return rows


def pilot_ids(path: Union[str, Path]) -> List[str]:
    """Ids from a JSON file like ``{"ids": [...]}`` (or a directory holding sample_ids.json)."""
    candidate = Path(path)
    if candidate.is_dir():
        candidate = candidate / "sample_ids.json"
    if not candidate.is_file():
        return []
    data = json.loads(candidate.read_text(encoding="utf-8"))
    return list(data.get("ids") or [])


def _session_header(index: int, date: str) -> str:
    """The same session framing `run_generation.py:251-252` gives the reader."""
    return f"### Session {index}\nSession Date: {date}\nSession Content:\n"


def build_replay(instance: dict, mode: str = "replay") -> List[Dict[str, str]]:
    """Build the turns to feed into the agent *before* the question is asked.

    ``replay``  every user and assistant turn verbatim (the faithful memory test;
                the runner injects them and calls ``ctx.maintain()`` after each)
    ``session`` one combined user message per session (cheap; compaction fires
                once per session instead of once per turn)
    ``oracle``  only the evidence sessions, both roles (compact-free control)
    ``live``    only the user turns; the agent answers each one itself, so the
                history it accumulates is partly its own output
    """
    if mode not in {"replay", "session", "oracle", "live"}:
        raise ValueError(f"unknown replay mode: {mode!r}")

    sessions = list(instance.get("haystack_sessions") or [])
    dates = list(instance.get("haystack_dates") or [])
    ids = list(instance.get("haystack_session_ids") or [])
    evidence = set(instance.get("answer_session_ids") or [])
    if mode == "oracle":
        kept = [(i, sid, sessions[i], dates[i] if i < len(dates) else "")
                for i, sid in enumerate(ids) if sid in evidence]
    else:
        kept = [(i, sid, sessions[i], dates[i] if i < len(dates) else "")
                for i, sid in enumerate(ids)]

    turns: List[Dict[str, str]] = []
    for number, (_index, _sid, session, date) in enumerate(kept, start=1):
        header = _session_header(number, date)
        if mode == "session":
            body = []
            for turn in session:
                role = "User" if turn.get("role") == "user" else "Assistant"
                body.append(f"{role}: {turn.get('content') or ''}")
            turns.append({"role": "user", "content": header + "\n".join(body)})
            continue
        for turn_number, turn in enumerate(session):
            role = str(turn.get("role") or "user")
            if mode == "live" and role != "user":
                continue
            content = str(turn.get("content") or "")
            if turn_number == 0:
                content = header + content
            turns.append({"role": role, "content": content})
    return turns


def build_question(instance: dict) -> str:
    """Ask exactly what LongMemEval asks, with its question date."""
    return (f"Current Date: {instance.get('question_date', '')}\n"
            f"Question: {instance.get('question', '')}")


def evidence_turns(instance: dict) -> List[Dict[str, object]]:
    """Turns explicitly marked ``has_answer`` — ground truth for fact survival."""
    rows = []
    evidence = set(instance.get("answer_session_ids") or [])
    for sid, session in zip(instance.get("haystack_session_ids") or [],
                            instance.get("haystack_sessions") or []):
        if sid not in evidence:
            continue
        for turn in session:
            if turn.get("has_answer"):
                rows.append({"session_id": sid, "role": turn.get("role"),
                             "content": str(turn.get("content") or "")})
    return rows


def question_type(instance: dict) -> str:
    return str(instance.get("question_type") or "unknown")


def is_abstention(instance: dict) -> bool:
    return str(instance.get("question_id") or "").endswith("_abs")
