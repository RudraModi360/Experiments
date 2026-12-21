"""RULER-format synthetic generators (niah_single_1, vt, cwe configs).

Templates and task parameters mirror the cloned NVIDIA/RULER repo
(scripts/data/synthetic/constants.py + synthetic.yaml). Length targeting
uses context_agent's own TokenCounter (chars/token heuristic), matching
the budget accounting the agent itself applies.
"""
from __future__ import annotations

import json
import random
import string
import zlib
from dataclasses import dataclass, field
from typing import List

from context_agent.context.token_counter import TokenCounter

from . import WORDS_FILE

NOISE = "The grass is green. The sky is blue. The sun is yellow. Here we go. There and back again."
ADJS = ("tiny", "bright", "silent", "golden", "rapid", "gentle", "ancient", "hidden", "amber", "crimson",
        "velvet", "rustic", "lucid", "mystic", "frozen", "burning", "hollow", "sacred", "wandering",
        "glowing", "scarlet", "verdant", "lunar", "solar", "frosty", "misty", "petite", "grand", "loyal",
        "wild", "calm", "brave", "swift", "merry", "noble", "humble", "vigorous", "serene", "vivid")
NOUNS = ("falcon", "willow", "harbor", "lantern", "meadow", "summit", "feather", "compass", "orchard",
         "raven", "boulder", "cascade", "ember", "fjord", "glacier", "helm", "inkwell", "juniper",
         "kestrel", "lagoon", "marble", "nectar", "onyx", "prairie", "quartz", "ridge", "saffron",
         "tundra", "umbra", "valley", "walnut", "yonder", "zephyr", "atlas", "birch", "cinder",
         "delta", "elm", "flint", "grove")

_WORD_POOL: List[str] | None = None


def word_pool() -> List[str]:
    global _WORD_POOL
    if _WORD_POOL is None:
        vals = json.loads(WORDS_FILE.read_text(encoding="utf-8"))
        words = list(vals.values()) if isinstance(vals, dict) else list(vals)
        _WORD_POOL = [w for w in words if isinstance(w, str) and w.isalpha() and len(w) >= 3 and w.islower()]
    return _WORD_POOL


@dataclass
class Case:
    id: str
    task: str
    fraction: float
    num_ctx: int
    prompt: str
    gold: List[str]
    est_tokens: int
    meta: dict = field(default_factory=dict)


def _fit_count(counter: TokenCounter, build, target: int, lo: int, per_unit: float) -> str:
    """Assemble with roughly `lo` haystack units, then correct size once."""
    text = build(lo)
    delta = int((target - counter.text(text)) / max(per_unit, 1.0))
    if delta:
        text = build(max(10, lo + delta))
    return text


def gen_niah(counter: TokenCounter, fraction: float, num_ctx: int, idx: int, seed: int) -> Case:
    rng = random.Random(seed)
    key = f"{rng.choice(ADJS)}-{rng.choice(NOUNS)}"
    value = str(rng.randint(1_000_000, 9_999_999))
    depth = [0.05, 0.5, 0.95][idx % 3]
    needle = f"One of the special magic numbers for {key} is: {value}."
    header = "A special magic number is hidden within the following text. Make sure to memorize it. I will quiz you about the number afterwards.\n"
    question = f"\nWhat are all the special magic numbers for {key} mentioned in the provided text?"
    per = max(counter.text(NOISE + "\n"), 1)
    target = int(num_ctx * fraction)

    def build(n: int) -> str:
        sents = [NOISE] * n
        sents.insert(min(n, int(depth * n)), needle)
        return header + "\n".join(sents) + question

    lo = max(10, int(target / per))
    prompt = _fit_count(counter, build, target, lo, per)
    return Case(id=f"niah-{fraction}-{idx}", task="niah", fraction=fraction, num_ctx=num_ctx,
                prompt=prompt, gold=[value], est_tokens=counter.text(prompt),
                meta={"key": key, "depth": depth})


def gen_vt(counter: TokenCounter, fraction: float, num_ctx: int, idx: int, seed: int) -> Case:
    rng = random.Random(seed)
    vars_ = []
    while len(vars_) < 5:
        v = "".join(rng.choices(string.ascii_uppercase, k=5))
        if v not in vars_:
            vars_.append(v)
    value = str(rng.randint(10000, 99999))
    chain = [f"VAR {vars_[0]} = {value}."] + [f"VAR {vars_[j + 1]} = VAR {vars_[j]}." for j in range(4)]
    header = "Memorize and track the chain(s) of variable assignment hidden in the following text.\n\n"
    question = f"\nQuestion: Find all variables that are assigned the value {value} in the text above."
    per = max(counter.text(NOISE + "\n"), 1)
    target = int(num_ctx * fraction)

    def build(n: int) -> str:
        lines = [NOISE] * n
        positions = sorted(rng.sample(range(n), len(chain))) if n >= len(chain) else list(range(len(chain)))
        for line, pos in zip(chain, positions):
            lines.insert(min(pos, len(lines)), line)
        return header + "\n".join(lines) + question

    lo = max(10, int(target / per))
    prompt = _fit_count(counter, build, target, lo, per)
    return Case(id=f"vt-{fraction}-{idx}", task="variable_tracking", fraction=fraction, num_ctx=num_ctx,
                prompt=prompt, gold=list(vars_), est_tokens=counter.text(prompt),
                meta={"value": value})


def _cwe_block(rng: random.Random, n_uncommon: int, freq_cw: int, freq_ucw: int, num_cw: int = 10):
    pool = word_pool()
    chosen = rng.sample(pool, num_cw + n_uncommon)
    common, uncommon = chosen[:num_cw], chosen[num_cw:]
    entries = common * freq_cw + uncommon * freq_ucw
    rng.shuffle(entries)
    context = " ".join(f"{i + 1}. {w}" for i, w in enumerate(entries))
    return context, common


def gen_cwe(counter: TokenCounter, fraction: float, num_ctx: int, idx: int, seed: int) -> Case:
    template = ("Below is a numbered list of words. In these words, some appear more often than others. "
                "Memorize the ones that appear most often.\n{context}\n"
                "Question: What are the 10 most common words in the above list?")
    few_rng = random.Random(seed + 777)
    few_ctx, few_ans = _cwe_block(few_rng, 30, 10, 3)
    fewshot = template.format(context=few_ctx) + " " + " ".join(
        f"{i + 1}. {w}" for i, w in enumerate(few_ans))
    target = int(num_ctx * fraction)

    def build(n_uncommon: int):
        ctx, common = _cwe_block(random.Random(seed), n_uncommon, 30, 3)
        return fewshot + "\n" + template.format(context=ctx), common

    n_uncommon = 200
    prompt, gold = build(n_uncommon)
    rate = 18.0  # tokens per uncommon word (3 entries); adapted from measurements
    for _ in range(5):
        measured = counter.text(prompt)
        err = target - measured
        if abs(err) < 300:
            break
        new_u = max(50, n_uncommon + int(err / rate))
        if new_u == n_uncommon:
            break
        new_prompt, new_gold = build(new_u)
        new_measured = counter.text(new_prompt)
        if new_u != n_uncommon:
            rate = abs(new_measured - measured) / abs(new_u - n_uncommon) or rate
        prompt, gold, n_uncommon = new_prompt, new_gold, new_u
    return Case(id=f"cwe-{fraction}-{idx}", task="common_words_extraction", fraction=fraction,
                num_ctx=num_ctx, prompt=prompt, gold=list(gold), est_tokens=counter.text(prompt),
                meta={"fewshot": True})


GENERATORS = {"niah": gen_niah, "variable_tracking": gen_vt, "common_words_extraction": gen_cwe}


def generate_cases(tasks: List[str], fractions: List[float], seeds_per_cell: int,
                   num_ctx: int, seed_base: int = 42) -> List[Case]:
    counter = TokenCounter()
    cases: List[Case] = []
    for task in tasks:
        gen = GENERATORS[task]
        for frac in fractions:
            for idx in range(seeds_per_cell):
                # crc32 (not hash()): PYTHONHASHSEED randomization would make
                # generation non-reproducible across processes.
                seed = seed_base + zlib.crc32(f"{task}|{frac}|{idx}".encode()) % 100000
                cases.append(gen(counter, frac, num_ctx, idx, seed))
    return cases
