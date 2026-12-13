"""Load JSONSchemaBench schemas downloaded into ``data/``."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

from . import DATA_DIR

DEFAULT_CONFIGS = ("Github_trivial", "Github_easy", "Glaiveai2K")


def is_object_schema(schema: object) -> bool:
    """Treat ``properties`` without an explicit type as an object root."""
    return isinstance(schema, dict) and (
        schema.get("type") == "object" or "properties" in schema
    )


@dataclass
class Case:
    uid: str
    config: str
    split: str
    schema_text: str
    schema: object

    @property
    def id(self) -> str:
        return f"{self.config}/{self.split}/{self.uid}"

    @property
    def is_object(self) -> bool:
        return is_object_schema(self.schema)


def load_cases(configs: Sequence[str] = DEFAULT_CONFIGS, split: str = "test") -> List[Case]:
    cases: List[Case] = []
    for config in configs:
        path = DATA_DIR / f"{config}__{split}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"missing {path}; run: python -m bench.download --configs {config}")
        for line in path.open(encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            schema_text = row["json_schema"]
            cases.append(Case(
                uid=str(row.get("unique_id") or ""),
                config=config,
                split=split,
                schema_text=schema_text,
                schema=json.loads(schema_text),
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
        selected = [c for c in selected if c.uid in wanted or c.id in wanted]
    if stratified:
        by_config: dict[str, List[Case]] = {}
        for case in selected:
            by_config.setdefault(case.config, []).append(case)
        rng = random.Random(seed)
        picked: List[Case] = []
        for config in sorted(by_config):
            pool = list(by_config[config])
            rng.shuffle(pool)
            picked.extend(pool[:stratified])
        selected = picked
    if limit:
        selected = selected[:limit]
    return selected
