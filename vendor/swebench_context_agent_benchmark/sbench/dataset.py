"""Load princeton-nlp/SWE-bench_Verified via HF datasets-server rows API."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

import requests

from . import DATA_DIR

API_URL = "https://datasets-server.huggingface.co/rows"
DATASET = "princeton-nlp/SWE-bench_Verified"
CACHE = DATA_DIR / "swebench_verified.json"


@dataclass
class Case:
    id: str
    repo: str
    base_commit: str
    problem_statement: str
    hints_text: str = ""
    gold_patch: str = ""
    test_patch: str = ""
    fail_to_pass: List[str] = field(default_factory=list)
    pass_to_pass: List[str] = field(default_factory=list)
    difficulty: str = ""


def fetch_rows(cache: Path = CACHE, force: bool = False) -> List[dict]:
    if cache.exists() and not force:
        return json.loads(cache.read_text(encoding="utf-8"))
    rows: List[dict] = []
    for offset in range(0, 500, 100):
        r = requests.get(API_URL, params={"dataset": DATASET, "config": "default",
                                           "split": "test", "offset": offset, "length": 100},
                         timeout=120)
        r.raise_for_status()
        rows.extend(x["row"] for x in r.json().get("rows", []))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


def _parse_list(v) -> List[str]:
    if isinstance(v, list):
        return [str(x) for x in v]
    if isinstance(v, str) and v.strip():
        try:
            parsed = json.loads(v)
            return [str(x) for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def load_cases(repo: Optional[str] = None) -> List[Case]:
    cases = []
    for row in fetch_rows():
        if repo and row.get("repo") != repo:
            continue
        cases.append(Case(
            id=str(row.get("instance_id")),
            repo=str(row.get("repo")),
            base_commit=str(row.get("base_commit")),
            problem_statement=str(row.get("problem_statement") or ""),
            hints_text=str(row.get("hints_text") or ""),
            gold_patch=str(row.get("patch") or ""),
            test_patch=str(row.get("test_patch") or ""),
            fail_to_pass=_parse_list(row.get("FAIL_TO_PASS")),
            pass_to_pass=_parse_list(row.get("PASS_TO_PASS")),
            difficulty=str(row.get("difficulty") or ""),
        ))
    return cases


def select_cases(cases: Sequence[Case], *, n: Optional[int] = None, seed: int = 1234,
                 ids: Optional[Sequence[str]] = None) -> List[Case]:
    selected = list(cases)
    if ids:
        wanted = set(ids)
        selected = [c for c in selected if c.id in wanted]
    if n is not None:
        rng = random.Random(seed)
        rng.shuffle(selected)
        selected = selected[:n]
    return selected
