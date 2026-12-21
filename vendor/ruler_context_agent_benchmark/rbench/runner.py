"""Run one RULER-style case through a fresh context_agent at high utilisation.

The agent keeps its full default tool surface (including spill-file recovery
tools): at 80-95% of num_ctx its own ingestion/budget machinery (spill,
clear, compact) is part of what is being stressed.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Optional

from context_agent import Config, IntelligentAgent

from .dataset import Case

RULER_PROMPT = (
    "You are a helpful assistant. Answer the question based only on the text "
    "provided in the user message, following any instruction there about the "
    "form of the answer. Do not use tools unless the provided text is not fully "
    "visible in the conversation (for example it was saved to a file because it "
    "was too long) — in that case retrieve the full text first, then answer."
)


class RateLimiter:
    def __init__(self, rpm: float) -> None:
        self.min_interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self.last = 0.0

    def acquire(self) -> None:
        if not self.min_interval:
            return
        wait = self.min_interval - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()


def resolve_api_key(env_name: Optional[str]) -> Optional[str]:
    if not env_name:
        return None
    value = (os.environ.get(env_name) or "").strip()
    if not value:
        raise RuntimeError(f"--api-key-env {env_name} is empty")
    return value


def make_config(args: Any, home: Path) -> Config:
    cfg = Config(
        home=str(home),
        provider=args.provider,
        model=args.model,
        base_url=args.base_url,
        api_key=resolve_api_key(args.api_key_env),
        num_ctx=args.num_ctx,
        num_predict=args.num_predict,
        temperature=args.temperature,
        request_timeout=args.timeout,
        max_steps_per_turn=args.max_steps,
        raise_on_llm_error=True,
        verbose=False,
        show_tools=False,
        show_context=False,
    )
    if args.model:
        cfg._explicit.add("model")
    return cfg


def run_case(case: Case, args: Any, home: Path) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    agent = IntelligentAgent(make_config(args, home))
    totals = {"chat_calls": 0, "prompt_tokens_total": 0, "output_tokens_total": 0,
              "max_prompt_tokens": 0}
    reply_meta: dict[str, Any] = {"finish_reason": None, "reasoning_tokens": None}
    original_chat = agent._chat

    def _recording_chat(*a: Any, **kw: Any):
        limiter = getattr(args, "_limiter", None)
        if limiter is not None:
            limiter.acquire()
        reply = original_chat(*a, **kw)
        pt = int(getattr(reply, "prompt_tokens", 0) or 0)
        totals["chat_calls"] += 1
        totals["prompt_tokens_total"] += pt
        totals["output_tokens_total"] += int(getattr(reply, "output_tokens", 0) or 0)
        totals["max_prompt_tokens"] = max(totals["max_prompt_tokens"], pt)
        reply_meta["finish_reason"] = getattr(reply, "finish_reason", None)
        reply_meta["reasoning_tokens"] = getattr(reply, "reasoning_tokens", None)
        return reply

    agent._chat = _recording_chat
    if args.prompt == "ruler":
        agent.ctx.view.base_prompt = RULER_PROMPT

    started = time.monotonic()
    answer = str(agent.process_query(case.prompt) or "")
    duration = time.monotonic() - started

    spill_files = [str(p) for p in home.glob("sessions/*/spill/*")]
    stats = agent.last_stats or {}
    return {
        "id": case.id,
        "task": case.task,
        "fraction": case.fraction,
        "num_ctx": case.num_ctx,
        "est_prompt_tokens": case.est_tokens,
        "est_utilization": round(case.est_tokens / case.num_ctx, 4) if case.num_ctx else None,
        "api_max_prompt_tokens": totals["max_prompt_tokens"],
        "api_max_utilization": round(totals["max_prompt_tokens"] / case.num_ctx, 4) if case.num_ctx else None,
        "gold": case.gold,
        "meta": case.meta,
        "prediction": answer,
        "spill_files": spill_files,
        "n_spill_files": len(spill_files),
        "stats": {
            **totals,
            "duration": round(duration, 3),
            "steps": int(stats.get("steps") or 0),
            "agent_steps": int(stats.get("agent_steps") or 0),
            "turn_outcome": (stats.get("turn_outcome") or {}).get("status"),
        },
        "finish_reason": reply_meta["finish_reason"],
        "reasoning_tokens_last": reply_meta["reasoning_tokens"],
    }
