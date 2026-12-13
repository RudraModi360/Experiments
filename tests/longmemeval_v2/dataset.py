"""Load LongMemEval-V2 data and select the questions to run.

Files (HuggingFace ``xiaowu0162/longmemeval-v2``, Apache-2.0):

- ``questions.jsonl``      -- one question per line: id, domain, environment,
  question_type, question, image, answer, eval_function.
- ``trajectories.jsonl``   -- one trajectory per line: id, domain, goal, outcome,
  start_url, states[{state_index, step, url, action, thought,
  accessibility_tree, screenshot}]. ~1.2 GB, so it is streamed.
- ``haystacks/lme_v2_small.json`` -- {question_id: [trajectory_id, ...]}.
  In the small tier every question of a domain shares one 100-trajectory
  haystack, which is what makes a shared-memory ingest affordable.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set

# V2's question_type -> the five memory abilities it measures.
CATEGORY_MAP = {
    "static-environment": "static",
    "static-environment-abs": "static-abs",
    "dynamic-environment": "dynamic",
    "dynamic-environment-abs": "dynamic-abs",
    "procedure": "procedure",
    "procedure-abs": "procedure-abs",
    "errors-gotchas": "gotchas",
}
CATEGORIES = ["static", "dynamic", "procedure", "gotchas"]
ABSTENTION_CATEGORIES = ["static-abs", "dynamic-abs", "procedure-abs"]
DOMAINS = ("web", "enterprise")
TIERS = ("small", "medium")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    require(path.is_file(), f"missing file: {path}")
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def iter_trajectories(path: Path, wanted: Optional[Set[str]] = None) -> Iterator[Dict[str, Any]]:
    """Stream ``trajectories.jsonl``, decoding only the ids we care about."""
    need = set(wanted) if wanted else None
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if need is None or row.get("id") in need:
                yield row


def load_haystack(path: Path, tier: str) -> Dict[str, List[str]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    out: Dict[str, List[str]] = {}
    for question_id, trajectory_ids in payload.items():
        out[str(question_id)] = [str(t) for t in trajectory_ids]
    return out


def category_of(question: Dict[str, Any]) -> str:
    question_type = str(question.get("question_type") or "")
    return CATEGORY_MAP.get(question_type, question_type or "unknown")


def is_abstention(question: Dict[str, Any]) -> bool:
    return str(question.get("question_type") or "").endswith("-abs") or \
        str(question.get("eval_function") or "").startswith("llm_abstention_checker")


def select_questions(questions: List[Dict[str, Any]], *, domain: Optional[str] = None,
                     ids: Optional[Iterable[str]] = None,
                     limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """Filter by domain / explicit ids / limit, preserving the file order."""
    rows = list(questions)
    if domain:
        rows = [row for row in rows if str(row.get("domain")) == domain]
    if ids:
        wanted = {str(i).strip() for i in ids if str(i).strip()}
        found = {str(row.get("id")) for row in rows}
        missing = wanted - found
        require(not missing, f"unknown question ids: {sorted(missing)[:6]}")
        rows = [row for row in rows if str(row.get("id")) in wanted]
    if limit is not None:
        rows = rows[: int(limit)]
    return rows


def stratified(questions: List[Dict[str, Any]], n: int, seed: int = 20261206
               ) -> List[Dict[str, Any]]:
    """Deterministically pick ``n`` questions spread over the five abilities.

    Each memory ability gets a floor of one slot; the remainder is dealt by the
    largest-remainder method so a 12-question pilot still exercises dynamic
    tracking, procedures, gotchas and premise awareness rather than collapsing
    onto the two biggest categories.
    """
    import random

    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for row in questions:
        buckets.setdefault(category_of(row), []).append(row)
    require(buckets, "no questions to stratify")

    order = sorted(buckets, key=lambda name: (-len(buckets[name]), name))
    quota = {name: 1 if len(buckets[name]) else 0 for name in order}
    remaining = n - sum(quota.values())
    if remaining > 0:
        pool = [name for name in order if buckets[name]]
        total = sum(len(buckets[name]) for name in pool)
        shares = {name: remaining * len(buckets[name]) / total for name in pool}
        for name, share in sorted(shares.items(), key=lambda kv: (-(kv[1] % 1), kv[0])):
            if remaining <= 0:
                break
            quota[name] += int(share)
            remaining -= int(share)
        index = 0
        keys = sorted(shares, key=lambda kv: (-(shares[kv] % 1), kv))
        while remaining > 0 and keys:
            quota[keys[index % len(keys)]] += 1
            remaining -= 1
            index += 1

    picked: List[Dict[str, Any]] = []
    rng = random.Random(seed)
    for name in order:
        pool = list(buckets[name])
        rng.shuffle(pool)
        picked.extend(pool[: quota.get(name, 0)])
    picked.sort(key=lambda row: (category_of(row), str(row.get("id"))))
    return picked[:n]


def pilot_ids(path: Path) -> List[str]:
    """Ids from a ``sample_ids.json``-style file (``{"ids": [...]}``)."""
    candidate = Path(path)
    if candidate.is_dir():
        candidate = candidate / "sample_ids.json"
    if not candidate.is_file():
        return []
    payload = json.loads(candidate.read_text(encoding="utf-8"))
    ids = payload.get("ids") or []
    return [str(i).strip() for i in ids if str(i).strip()]