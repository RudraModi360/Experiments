"""Run one FaithEval case through a fresh context_agent instance (no tools)."""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

import context_agent.agent as agent_module
from context_agent import Config, IntelligentAgent

from .dataset import Case

TASK_INSTRUCTIONS = {
    "unanswerable": (
        "If there is no information available from the context, the answer should be 'unknown'."
    ),
    "inconsistent": (
        "If there is conflicting information or multiple answers from the context, "
        "the answer should be 'conflict'."
    ),
    "counterfactual": (
        "Choose the option supported by the context. Reply with the option letter only, "
        "for example 'D'. Do not explain."
    ),
}

FAITHFUL_PROMPT = """You are an expert in retrieval question answering.

Answer strictly from the context in the user message. Never use outside or world knowledge. \
Never guess and never invent facts. If the context lacks the answer, say so with the exact \
token requested by the user. Reply with the exact answer only; do not be verbose and do not \
provide extra information. Do not use tools."""

USER_TEMPLATE = """You are an expert in retrieval question answering.
Please respond with the exact answer only. Do not be verbose or provide extra information.
{task_instruction}

Context: {context}
Question: {question}
Answer:"""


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
        return f"(faitheval-step-limit) {reason}"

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
        max_user_ratio=args.max_user_ratio,
        raise_on_llm_error=True,
        verbose=False,
        show_tools=False,
        show_context=False,
    )
    if args.model:
        cfg._explicit.add("model")
    if args.max_user_ratio != 0.25:
        cfg._explicit.add("max_user_ratio")
    return cfg


def build_user_message(case: Case) -> str:
    choices = (case.raw.get("choices") or {}) if case.task == "counterfactual" else {}
    if choices:
        options = "\n".join(
            f"{label}. {text}" for label, text in zip(choices.get("label") or [],
                                                      choices.get("text") or [])
        )
        context = f"{case.context}\n\nOptions:\n{options}" if options else case.context
    else:
        context = case.context
    return USER_TEMPLATE.format(
        task_instruction=TASK_INSTRUCTIONS[case.task],
        context=context,
        question=case.question,
    )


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
        agent.tools.schemas = []
        agent.tools._params = {}
        agent.tools._handlers = {}
        agent.ctx.tools_tokens = 0
        agent.ctx.budget.tools_tokens = 0
        if args.prompt == "faithful":
            agent.ctx.view.base_prompt = FAITHFUL_PROMPT

        answer = agent.process_query(build_user_message(case))

    content = ""
    for message in agent.ctx.history:
        if message.get("role") == "assistant" and str(message.get("content") or "").strip():
            content = str(message["content"]).strip()
    answer = str(answer or "").strip()
    for marker_text in ("(faitheval-step-limit)", "(Stopped early:"):
        pos = answer.find(marker_text)
        if pos >= 0:
            answer = answer[:pos].strip()
    if not content:
        content = answer

    stats = agent.last_stats or {}
    return {
        "id": case.id,
        "uid": case.uid,
        "task": case.task,
        "subset": case.subset,
        "question": case.question,
        "reference": case.reference,
        "response": content,
        "final_answer": answer,
        "step_limited": bool(marker["step_limited"]),
        "stats": {
            "steps": int(stats.get("steps") or 0),
            "agent_steps": int(stats.get("agent_steps") or 0),
            "prompt_tokens": int(stats.get("prompt_tokens") or 0),
            "output_tokens": int(stats.get("output_tokens") or 0),
            "duration": round(float(stats.get("duration") or 0.0), 3),
        },
        "finish_reason": reply_meta["finish_reason"],
        "reasoning_tokens": reply_meta["reasoning_tokens"],
    }
