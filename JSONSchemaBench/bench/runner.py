"""Run one JSONSchemaBench schema through a fresh context_agent instance."""
from __future__ import annotations

import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

import context_agent.agent as agent_module
from context_agent import Config, IntelligentAgent

from .dataset import Case
from .tools import TOOL_NAME, build_tool

TOOL_PROMPT = (
    "Call the provided tool exactly once. The tool's parameter schema is the target: "
    "produce a JSON value that satisfies every constraint in it. Include every required "
    "property, use exact types/enums/patterns/limits, and add no properties the schema "
    "forbids. Emit the tool call directly, with no prose."
)
SCHEMA_DISCIPLINE_PROMPT = """You are a JSON instance generator.

Obey the schema in the user message exactly: required properties, exact types, \
enums, patterns, numeric bounds and additionalProperties. Do not invent extra \
fields. When a tool is provided, call only that tool and put the instance in its \
arguments, with no prose. When no tool is provided, reply with only the JSON value. \
Never mention unrelated tools or files."""

TEXT_PROMPT = """Produce ONE JSON value that validates against this JSON Schema:
<SCHEMA>
{schema}
</SCHEMA>

Rules: output ONLY the JSON value, no explanation and no markdown fences. Include every required property, respect types/enums/patterns/limits, and add no forbidden properties.

JSON value:"""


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
        return f"(jsonschema-step-limit) {reason}"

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


def parse_json_response(text: str) -> Any:
    """Best-effort extraction of one JSON value from a model reply."""
    value = str(text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        value = "\n".join(lines[1:-1]).strip() if len(lines) >= 3 else value
    try:
        return json.loads(value), ""
    except ValueError as first_error:
        match = re.search(r"[{[\[]|\"|-?\d|\b(?:true|false|null)\b", value)
        if not match:
            raise ValueError("no JSON value found in response") from first_error
        try:
            return json.JSONDecoder().raw_decode(value[match.start():])[0], "extracted_from_prose"
        except ValueError as exc:
            raise ValueError(f"invalid JSON: {exc}") from exc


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

        wrapped = False
        if args.mode == "tool":
            schemas, params, handlers, wrapped = build_tool(case)
            agent.tools.schemas = schemas
            agent.tools._params = params
            agent.tools._handlers = handlers
            tools_tokens = int(
                agent.counter.text(json.dumps(schemas, ensure_ascii=False)) * 1.1
            )
            agent.ctx.tools_tokens = tools_tokens
            agent.ctx.budget.tools_tokens = tools_tokens
            user_message = TOOL_PROMPT
        else:
            agent.tools.schemas = []
            agent.tools._params = {}
            agent.tools._handlers = {}
            agent.ctx.tools_tokens = 0
            agent.ctx.budget.tools_tokens = 0
            user_message = TEXT_PROMPT.format(schema=case.schema_text)

        if args.prompt == "discipline":
            agent.ctx.view.base_prompt = SCHEMA_DISCIPLINE_PROMPT

        answer = agent.process_query(user_message)

    calls: list[dict] = []
    texts: list[str] = []
    for message in agent.ctx.history:
        if message.get("role") != "assistant":
            continue
        for call in (message.get("tool_calls") or []):
            fn = call.get("function") or {}
            calls.append({"name": str(fn.get("name") or ""),
                          "arguments": fn.get("arguments") or {}})
        content = str(message.get("content") or "").strip()
        if content and not message.get("tool_calls"):
            texts.append(content)

    parse_note = ""
    raw_instance: Any = None
    if args.mode == "tool":
        if calls:
            raw_instance = calls[0]["arguments"]
            if wrapped and isinstance(raw_instance, dict):
                raw_instance = raw_instance.get("value")
        else:
            try:
                raw_instance, parse_note = parse_json_response(answer)
            except ValueError:
                parse_note = "no_tool_call_and_unparsable_text"
    else:
        try:
            raw_instance, parse_note = parse_json_response(answer)
        except ValueError:
            parse_note = "unparsable_text"

    stats = agent.last_stats or {}
    return {
        "id": case.id,
        "uid": case.uid,
        "config": case.config,
        "split": case.split,
        "schema": case.schema,
        "mode": args.mode,
        "wrapped": wrapped,
        "tool_calls": calls,
        "response_text": texts[0] if texts else "",
        "raw_instance": raw_instance,
        "parse_note": parse_note,
        "step_limited": bool(marker["step_limited"]),
        "unknown_tools": [c["name"] for c in calls if c["name"] != TOOL_NAME],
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
