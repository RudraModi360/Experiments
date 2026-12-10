"""Load and sample FaithEval cases across its three tasks."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

from . import DATA_DIR, TASKS

DEFAULT_PER_TASK = 100  # 300 total across the three tasks


@dataclass
class Case:
    uid: str
    task: str
    subset: str
    question: str
    context: str
    reference: object
    raw: dict

    @property
    def id(self) -> str:
        return f"{self.task}/{self.uid}"


def load_cases(tasks: Sequence[str] = TASKS) -> List[Case]:
    cases: List[Case] = []
    for task in tasks:
        if task not in TASKS:
            raise ValueError(f"unsupported task: {task}")
        path = DATA_DIR / f"{task}__test.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"missing {path}; run: python -m bench.download")
        for line in path.open(encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            uid = str(row.get("qid") or row.get("id") or "")
            reference = row.get("answers") if task != "counterfactual" else {
                "answerKey": row.get("answerKey"),
                "answer": row.get("answer"),
                "choices": row.get("choices"),
            }
            cases.append(Case(
                uid=uid, task=task, subset=str(row.get("subset") or "-"),
                question=str(row.get("question") or ""),
                context=str(row.get("context") or ""),
                reference=reference, raw=row,
            ))
    return cases


def select_cases(
    cases: Sequence[Case],
    *,
    per_task: Optional[int] = None,
    limit: Optional[int] = None,
    ids: Optional[Sequence[str]] = None,
    seed: int = 1234,
) -> List[Case]:
    selected = list(cases)
    if ids:
        wanted = {x.strip() for x in ids}
        selected = [c for c in selected if c.uid in wanted or c.id in wanted]
    if per_task:
        rng = random.Random(seed)
        picked: List[Case] = []
        for task in TASKS:
            pool = [c for c in selected if c.task == task]
            if not pool:
                continue
            by_subset: dict[str, List[Case]] = {}
            for case in pool:
                by_subset.setdefault(case.subset, []).append(case)
            subsets = sorted(by_subset)
            groups = {}
            for subset in subsets:
                group = list(by_subset[subset])
                rng.shuffle(group)
                groups[subset] = group
            # Round-robin across source subsets for an exactly sized, balanced sample.
            for index in range(per_task):
                subset = subsets[index % len(subsets)]
                group = groups[subset]
                if group:
                    picked.append(group.pop())
        selected = picked
    if limit:
        selected = selected[:limit]
    return selected
