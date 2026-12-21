"""BFCL single-turn subset loading (multiple / live_multiple / irrelevance)."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

from . import DATA_DIR

CATEGORY_FILES = {
    "multiple": "BFCL_v4_multiple.json",
    "live_multiple": "BFCL_v4_live_multiple.json",
    "irrelevance": "BFCL_v4_irrelevance.json",
    "live_irrelevance": "BFCL_v4_live_irrelevance.json",
}
DEFAULT_CATEGORIES = ["multiple", "live_multiple", "irrelevance", "live_irrelevance"]
IRRELEVANCE_CATEGORIES = {"irrelevance", "live_irrelevance"}


@dataclass
class Case:
    id: str
    category: str
    question: str
    functions: List[dict] = field(default_factory=list)
    gold: list = field(default_factory=list)


def _question_text(raw) -> str:
    """BFCL rows carry question=[[{'role':..,'content':..}, ...], ...] (turns)."""
    if isinstance(raw, str):
        return raw
    turns = raw if isinstance(raw, list) else [raw]
    parts: List[str] = []
    for turn in turns:
        messages = turn if isinstance(turn, list) else [turn]
        for msg in messages:
            if isinstance(msg, dict):
                content = str(msg.get("content") or "").strip()
                if content:
                    parts.append(content)
            elif msg:
                parts.append(str(msg))
    return "\n".join(parts)


def _load_gold(category: str) -> dict:
    path = DATA_DIR / "possible_answer" / CATEGORY_FILES[category]
    if not path.exists():
        return {}
    gold = {}
    for line in path.open(encoding="utf-8"):
        if not line.strip():
            continue
        row = json.loads(line)
        gold[str(row.get("id"))] = row.get("ground_truth") or []
    return gold


def load_cases(categories: Sequence[str]) -> List[Case]:
    cases: List[Case] = []
    for category in categories:
        filename = CATEGORY_FILES[category]
        gold_map = _load_gold(category)
        for line in (DATA_DIR / filename).open(encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            gold = [] if category in IRRELEVANCE_CATEGORIES else gold_map.get(str(row.get("id")), [])
            cases.append(Case(
                id=str(row.get("id")),
                category=category,
                question=_question_text(row.get("question")),
                functions=row.get("function") or [],
                gold=gold,
            ))
    return cases


def select_cases(
    cases: Sequence[Case],
    *,
    limit: Optional[int] = None,
    stratified: Optional[int] = None,
    ids: Optional[Sequence[str]] = None,
    seed: int = 1234,
) -> List[Case]:
    selected = list(cases)
    if ids:
        wanted = {x.strip() for x in ids}
        selected = [c for c in selected if c.id in wanted]
    if stratified:
        by_category: dict[str, List[Case]] = {}
        for case in selected:
            by_category.setdefault(case.category, []).append(case)
        rng = random.Random(seed)
        picked: List[Case] = []
        for category in sorted(by_category):
            pool = list(by_category[category])
            rng.shuffle(pool)
            picked.extend(pool[:stratified])
        selected = picked
    if limit:
        selected = selected[:limit]
    return selected
