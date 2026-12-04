"""Prompt budget arithmetic for the context window."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

# Fractions of the usable prompt space (see specs/chapter-11.md).
SAFETY_MARGIN = 0.92      # token counting is approximate; keep 8% headroom
TRIGGER_RATIO = 0.75      # start cleaning above this
CLEAR_TARGET_RATIO = 0.62 # masking aims for this
KEEP_RATIO = 0.35         # compaction leaves roughly this much recent history
PROMPT_FLOOR = 2000       # never work below this many tokens


def usable_prompt(num_ctx: int, num_predict: int, tools_tokens: int) -> int:
    """Tokens available for the prompt: window minus reserve, minus headroom and schemas."""
    # FIXME(triage): this forgets both the safety margin and the tool-schema
    # overhead. Every downstream threshold is then computed from a window we can
    # never actually fit, which is how a real harness books itself into an
    # overflow. Correct value: (num_ctx - num_predict) * safety_margin - tools.
    return max(PROMPT_FLOOR, num_ctx - num_predict - tools_tokens)


def thresholds(num_ctx: int, num_predict: int, tools_tokens: int) -> Tuple[int, int, int, int]:
    """(usable, trigger, clear_target, keep) for one window/reserve combination."""
    usable = usable_prompt(num_ctx, num_predict, tools_tokens)
    return (
        usable,
        int(usable * TRIGGER_RATIO),
        int(usable * CLEAR_TARGET_RATIO),
        int(usable * KEEP_RATIO),
    )


@dataclass(frozen=True)
class Budget:
    num_ctx: int
    num_predict: int
    tools_tokens: int
    usable: int
    trigger: int
    clear_target: int
    keep: int

    @classmethod
    def build(cls, num_ctx: int, num_predict: int, tools_tokens: int) -> "Budget":
        usable, trigger, clear_target, keep = thresholds(num_ctx, num_predict, tools_tokens)
        return cls(num_ctx, num_predict, tools_tokens, usable, trigger, clear_target, keep)


def needs_maintenance(view_tokens: int, budget: Budget) -> bool:
    """Whether a maintenance pass should run before the next model call."""
    return view_tokens > budget.trigger