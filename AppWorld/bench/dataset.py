"""Select AppWorld task ids with metadata and stratified sampling."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import List, Optional, Sequence

from appworld import load_task_ids
from appworld.task import Task

DATASETS = ("train", "dev", "test_normal", "test_challenge")


@dataclass
class Case:
    task_id: str
    dataset: str
    difficulty: Optional[int] = None
    num_apps: Optional[int] = None
    num_apis: Optional[int] = None

    @property
    def id(self) -> str:
        return f"{self.dataset}/{self.task_id}"

    @property
    def scenario(self) -> str:
        return self.task_id.split("_")[0]


def load_cases(datasets: str | Sequence[str] = "dev") -> List[Case]:
    names = [datasets] if isinstance(datasets, str) else list(datasets)
    cases: List[Case] = []
    for dataset in names:
        if dataset not in DATASETS:
            raise ValueError(f"unsupported dataset: {dataset}")
        for task_id in load_task_ids(dataset):
            metadata = (Task.load(task_id, load_ground_truth=True).ground_truth.metadata or {})
            cases.append(Case(
                task_id=str(task_id),
                dataset=dataset,
                difficulty=metadata.get("difficulty"),
                num_apps=metadata.get("num_apps"),
                num_apis=metadata.get("num_apis"),
            ))
    return cases


def select_cases(
    cases: Sequence[Case],
    *,
    limit: Optional[int] = None,
    ids: Optional[Sequence[str]] = None,
    seed: int = 1234,
    per_scenario: bool = False,
) -> List[Case]:
    selected = list(cases)
    if ids:
        wanted = {x.strip() for x in ids}
        selected = [c for c in selected
                    if c.task_id in wanted or c.id in wanted or c.scenario in wanted]
    if per_scenario:
        rng = random.Random(seed)
        by_scenario: dict[str, List[Case]] = {}
        for case in selected:
            by_scenario.setdefault(case.scenario, []).append(case)
        picked: List[Case] = []
        for scenario in sorted(by_scenario):
            group = list(by_scenario[scenario])
            rng.shuffle(group)
            picked.append(group[0])
        selected = picked
    if limit:
        selected = selected[:limit]
    return selected


def select_stratified(cases: Sequence[Case], n: int, seed: int = 1234) -> List[Case]:
    """Proportional sample over (dataset, difficulty), round-robin by scenario.

    Never a sequential [:N] slice. Each stratum contributes in proportion to its
    size, and within a stratum cases are drawn one per scenario per round so the
    sample spans scenarios rather than exhausting a single one.
    """
    if n > len(cases):
        raise ValueError(f"cannot sample {n} from {len(cases)} cases")
    rng = random.Random(seed)
    groups: dict[tuple[str, object], List[Case]] = {}
    for case in cases:
        groups.setdefault((case.dataset, case.difficulty), []).append(case)

    total = len(cases)
    floors = {key: int(math.floor(n * len(group) / total)) for key, group in groups.items()}
    remainder = n - sum(floors.values())
    order = sorted(groups, key=lambda key: (-(n * len(groups[key]) / total - floors[key]), key))
    for key in order[:remainder]:
        floors[key] += 1

    picked: List[Case] = []
    for key, quota in sorted(floors.items()):
        if quota <= 0:
            continue
        by_scenario: dict[str, List[Case]] = {}
        for case in groups[key]:
            by_scenario.setdefault(case.scenario, []).append(case)
        scenarios = sorted(by_scenario)
        rng.shuffle(scenarios)
        for group in by_scenario.values():
            rng.shuffle(group)
        while quota > 0:
            progressed = False
            for scenario in scenarios:
                if quota == 0:
                    break
                if by_scenario[scenario]:
                    picked.append(by_scenario[scenario].pop())
                    quota -= 1
                    progressed = True
            if not progressed:
                break
    rng.shuffle(picked)
    return picked[:n]
