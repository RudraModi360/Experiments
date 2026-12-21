"""Run one OCR case through a fresh context_agent (natural view_image mode)."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from context_agent import Config, IntelligentAgent

from . import SLICE_DIR

PROMPT_TEMPLATE = (
    "Read the image at {image_path} using the view_image tool, then answer the "
    "question. For dense or small text, view at high detail or crop the relevant "
    "region. Question: {question}\n"
    "Answer concisely with only the requested text or value extracted from the "
    "image — no explanation."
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


def load_cases() -> list[dict]:
    return json.loads((SLICE_DIR / "cases.json").read_text(encoding="utf-8"))


def run_case(case: dict, args: Any, home: Path) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    src_image = SLICE_DIR / "images" / case["image"]["file"]
    local_image = home / case["image"]["file"]
    shutil.copyfile(src_image, local_image)

    cfg = make_config(args, home)
    agent = IntelligentAgent(cfg)

    limiter = getattr(args, "_limiter", None)
    original_chat = agent._chat
    reply_meta: dict[str, Any] = {"finish_reason": None, "reasoning_tokens": None}

    def _recording_chat(*a: Any, **kw: Any):
        if limiter is not None:
            limiter.acquire()
        reply = original_chat(*a, **kw)
        reply_meta["finish_reason"] = getattr(reply, "finish_reason", None)
        reply_meta["reasoning_tokens"] = getattr(reply, "reasoning_tokens", None)
        return reply

    agent._chat = _recording_chat

    prompt = PROMPT_TEMPLATE.format(
        image_path=str(local_image), question=str(case["question"]).strip())
    started = time.monotonic()
    answer = agent.process_query(prompt)
    duration = time.monotonic() - started

    view_image_calls: list[dict] = []
    for message in agent.ctx.history:
        if message.get("role") != "assistant":
            continue
        for call in (message.get("tool_calls") or []):
            fn = call.get("function") or {}
            if str(fn.get("name") or "") == "view_image":
                view_image_calls.append(fn.get("arguments") or {})

    stats = agent.last_stats or {}
    return {
        "id": case["id"],
        "source": case["source"],
        "category": case["category"],
        "question": case["question"],
        "answers": case["answers"],
        "image": case["image"],
        "predicted": str(answer or ""),
        "view_image_calls": view_image_calls,
        "vision_rejected": bool(getattr(agent, "_vision_rejected", False)),
        "agent_error": getattr(agent, "last_error", None),
        "finish_reason": reply_meta["finish_reason"],
        "reasoning_tokens": reply_meta["reasoning_tokens"],
        "duration_sec": round(duration, 1),
        "stats": {
            "steps": int(stats.get("agent_steps") or 0),
            "prompt_tokens": int(stats.get("prompt_tokens") or 0),
            "output_tokens": int(stats.get("output_tokens") or 0),
        },
    }
