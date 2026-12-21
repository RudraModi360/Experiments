"""Run one BFCL case through a fresh context_agent instance (stubbed functions)."""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

import context_agent.agent as agent_module
from context_agent import Config, IntelligentAgent

from .dataset import Case
from .tools import build_tools

DISCIPLINE_PROMPT = (
    "You are a function-calling agent. If exactly one provided function can fulfill "
    "the user's request, call that function once with arguments taken exactly from "
    "the request. Fill every required argument; use exact names and values. If no "
    "provided function can fulfill the request, do not call any function — answer "
    "the user directly in text. Never invent function names or extra arguments. "
    # v2 (bfcl_context_agent_benchmark diagnosis of qwen4-18-v1, 4 wrong_value +
    # 1 hallucination): value conventions are part of "exact values".
    "Copy every argument value verbatim from the request: preserve exact casing, "
    "punctuation, spacing and word/flag order; do not normalize, capitalize, or "
    "rephrase values. Rates given as percentages are fractions: 7% -> 0.07, "
    "5% -> 0.05. Every argument value must come from the request itself — never "
    "supply values from your own knowledge; if a required value is not in the "
    "request, do not call any function. "
    # v3 (bfcl_context_agent_benchmark diagnosis of qwen4-100-v2, 88/100):
    # 4 adjacent-topic hallucinations, component overreach, dropped fields.
    "Call only if the function's described purpose directly fulfills the request; "
    "a function on an adjacent topic that would return a different kind of "
    "information does not fulfill it — answer in text instead. A parameter naming "
    "a component (city, district, ...) takes only that component, as the exact "
    "substring of the request: add no state, qualifier words, or units to it, and "
    "never append explanations to an argument value. Map every stated setting and "
    "criterion into a parameter, including fields nested inside object arguments. "
    "Express values in the format the parameter's domain implies (e.g. Python "
    "expressions use ** for powers)."
)


class RateLimiter:
    """Minimum-spacing limiter shared across all cases in one run."""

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


@contextmanager
def _probe_patches():
    original_nudge = agent_module._announces_next_step
    original_wrap = IntelligentAgent._wrap_up
    marker = {"step_limited": False}
    agent_module._announces_next_step = lambda text: False

    def _no_wrap_up(self, reason: str) -> str:
        marker["step_limited"] = True
        return f"(bfcl-step-limit) {reason}"

    IntelligentAgent._wrap_up = _no_wrap_up
    try:
        yield marker
    finally:
        agent_module._announces_next_step = original_nudge
        IntelligentAgent._wrap_up = original_wrap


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


def run_case(case: Case, args: Any, home: Path, llm: Any = None) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    cfg = make_config(args, home)
    with _probe_patches() as marker:
        agent = IntelligentAgent(cfg, llm=llm)

        reply_meta: dict[str, Any] = {"finish_reason": None, "reasoning_tokens": None}
        original_chat = agent._chat

        def _recording_chat(*a: Any, **kw: Any):
            limiter = getattr(args, "_limiter", None)
            if limiter is not None:
                limiter.acquire()
            reply = original_chat(*a, **kw)
            reply_meta["finish_reason"] = getattr(reply, "finish_reason", None)
            reply_meta["reasoning_tokens"] = getattr(reply, "reasoning_tokens", None)
            return reply

        agent._chat = _recording_chat

        vision_enabled = bool(getattr(args, "vision", False))
        schemas, params, handlers, name_map = build_tools(case, vision=vision_enabled)
        agent.tools.schemas = schemas
        agent.tools._params = params
        agent.tools._handlers = handlers
        tools_tokens = int(agent.counter.text(json.dumps(schemas, ensure_ascii=False)) * 1.1)
        agent.ctx.tools_tokens = tools_tokens
        agent.ctx.budget.tools_tokens = tools_tokens

        if args.prompt == "discipline":
            agent.ctx.view.base_prompt = DISCIPLINE_PROMPT

        answer = agent.process_query(case.question)

    predicted_calls: list[dict] = []
    vision_calls: list[dict] = []
    texts: list[str] = []
    available_originals = set(name_map.values())
    for message in agent.ctx.history:
        if message.get("role") != "assistant":
            continue
        for call in (message.get("tool_calls") or []):
            fn = call.get("function") or {}
            emitted = str(fn.get("name") or "")
            if emitted == "view_image":
                vision_calls.append({"name": emitted, "arguments": fn.get("arguments") or {}})
                continue
            predicted_calls.append({
                "name": emitted,
                "original_name": name_map.get(emitted, emitted),
                "arguments": fn.get("arguments") or {},
            })
        content = str(message.get("content") or "").strip()
        if content and not message.get("tool_calls"):
            texts.append(content)

    known = sum(1 for c in predicted_calls if c["original_name"] in available_originals)
    unknown = [c["original_name"] for c in predicted_calls
               if c["original_name"] not in available_originals]
    stats = agent.last_stats or {}
    return {
        "id": case.id,
        "category": case.category,
        "question": case.question,
        "gold": case.gold,
        "available_functions": [str(d.get("name")) for d in case.functions],
        "predicted_calls": predicted_calls,
        "first_text": texts[0] if texts else "",
        "final_answer": "" if predicted_calls else str(answer or ""),
        "step_limited": bool(marker["step_limited"]),
        "unknown_tools": unknown,
        "tool_stats": {
            "calls": len(predicted_calls),
            "ok": known,
            "failed": 0,
            "blocked": len(unknown),
            "vision": len(vision_calls),
        },
        "vision_enabled": bool(getattr(args, "vision", False)),
        "vision_tools": ["view_image"] if getattr(args, "vision", False) else [],
        "vision_calls": vision_calls,
        "registered_tools": [s["function"]["name"] for s in schemas],
        "stats": {
            "steps": int(stats.get("steps") or 0),
            "agent_steps": int(stats.get("agent_steps") or 0),
            "prompt_tokens": int(stats.get("prompt_tokens") or 0),
            "output_tokens": int(stats.get("output_tokens") or 0),
            "duration": round(float(stats.get("duration") or 0.0), 3),
        },
        "prompt_variant": args.prompt,
        "finish_reason": reply_meta["finish_reason"],
        "reasoning_tokens": reply_meta["reasoning_tokens"],
    }
