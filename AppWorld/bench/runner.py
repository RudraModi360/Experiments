"""Run one AppWorld task with context_agent driving the stateful REPL."""
from __future__ import annotations

import os
import re
import signal
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

import context_agent.agent as agent_module
from appworld import AppWorld
from context_agent import Config, IntelligentAgent
from context_agent.tools.result import ToolResult

from .dataset import Case
from .prompt import APPWORLD_PROMPT, build_prompt
from .score import is_error

class RateLimiter:
    """Minimum-spacing limiter shared across all tasks in one run."""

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


class _TaskCompleted(BaseException):
    """Terminal signal: complete_task was called; stop the agent loop now.

    BaseException so process_query's broad ``except Exception`` cannot swallow
    it and turn a finished task into an internal-error reply.
    """


TOOL_NAME = "appworld_execute"
TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": "Execute one Python code block in the AppWorld REPL and return its output.",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "One Python code block to execute."},
            },
            "required": ["code"],
        },
    },
}


@contextmanager
def _probe_patches():
    original_wrap = IntelligentAgent._wrap_up
    marker = {"step_limited": False}

    def _no_wrap_up(self, reason: str) -> str:
        marker["step_limited"] = True
        return "(appworld-step-limit)"

    IntelligentAgent._wrap_up = _no_wrap_up
    try:
        yield marker
    finally:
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


def run_case(case: Case, args: Any, home: Path, llm: Any = None,
             trace_out: list[dict] | None = None) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    cfg = make_config(args, home)
    trace: list[dict] = trace_out if trace_out is not None else []
    completed = {"value": False}

    world = AppWorld(task_id=case.task_id, experiment_name=args.run_id)
    try:
        with _probe_patches() as marker:
            agent = IntelligentAgent(cfg, llm=llm)
            agent.tools.schemas = [TOOL_SCHEMA]
            agent.tools._params = {TOOL_NAME: TOOL_SCHEMA["function"]["parameters"]}
            agent.tools._handlers = {}

            failed_codes: dict[str, int] = {}
            tokens_by_app: dict[str, int] = {}

            def _execute(code: str) -> ToolResult:
                code_text = str(code)
                if completed["value"]:
                    return ToolResult(
                        "Task already completed. Stop here; no further code will be executed.",
                        ok=True, meta={"appworld_duplicate_completion": True},
                    )
                fingerprint = " ".join(code_text.split())
                if fingerprint in failed_codes:
                    output = (
                        f"Blocked: identical code already failed in step "
                        f"{failed_codes[fingerprint]} and no successful step has run since. "
                        "Change the code based on that error (arguments, login, or API name) "
                        "before calling again."
                    )
                    trace.append({
                        "step": len(trace) + 1,
                        "code": code_text[:4000],
                        "output": output[:4000],
                        "error": True,
                        "blocked_repeat": True,
                    })
                    return ToolResult(output, ok=False, meta={"appworld_repeat_blocked": True})
                try:
                    output = str(world.execute(code_text))
                except Exception:  # never crash the agent loop; show the trace
                    output = "Execution failed. Traceback:\n" + traceback.format_exc(limit=8)
                error = is_error(output)
                # Generic session memory: remember which app issued a token so a
                # later 401 can point at it. The agent must still reuse it itself.
                for app in re.findall(r"apis\.([A-Za-z0-9_]+)\.[A-Za-z0-9_]+\(", code_text):
                    if "access_token" in output:
                        tokens_by_app[app] = len(trace) + 1
                hint = ""
                if error and "401" in output:
                    app_match = re.search(r"apis\.([A-Za-z0-9_]+)\.", code_text)
                    app_name = app_match.group(1) if app_match else "app"
                    if app_name in tokens_by_app and "access_token" not in code_text:
                        hint = (
                            f"\n[session] You obtained a {app_name} access_token in step "
                            f"{tokens_by_app[app_name]}. Reuse that variable/token in this call "
                            "instead of calling without access_token."
                        )
                    elif ".login(" in code_text:
                        hint = (
                            "\n[session] Copy the password exactly into a variable from "
                            "show_account_passwords() output; never retype or drop special "
                            "characters, then retry login once with that exact value."
                        )
                trace.append({
                    "step": len(trace) + 1,
                    "code": code_text[:4000],
                    "output": (output + hint)[:4000],
                    "error": error,
                })
                if len(trace) == 1 and getattr(args, "_extend_alarm_on_first_step", False):
                    try:
                        signal.alarm(int(args.max_seconds))
                    except (ValueError, OSError, AttributeError):
                        pass
                if error:
                    failed_codes[fingerprint] = len(trace)
                else:
                    failed_codes.clear()
                try:
                    world_completed = bool(world.task_completed())
                except Exception:
                    world_completed = False
                if world_completed or "Marked the active task complete" in output:
                    completed["value"] = True
                    raise _TaskCompleted()
                return ToolResult(output + hint, ok=not error, meta={"appworld_error": error})

            agent.tools._handlers[TOOL_NAME] = _execute

            limiter = getattr(args, "_limiter", None)
            if limiter is not None:
                original_chat = agent._chat

                def _paced_chat(*a: Any, **kw: Any):
                    limiter.acquire()
                    return original_chat(*a, **kw)

                agent._chat = _paced_chat

            # Count HTTP outcomes (429/5xx blockers) without changing behaviour.
            http_sink: list[Any] = []
            session = getattr(agent.llm, "_session", None)
            if session is not None and hasattr(session, "request"):
                original_request = session.request

                def _logged_request(method: str, url: str, **kwargs: Any):
                    try:
                        response = original_request(method, url, **kwargs)
                        http_sink.append(int(getattr(response, "status_code", 0) or 0))
                        return response
                    except Exception as exc:
                        http_sink.append(type(exc).__name__)
                        raise

                session.request = _logged_request

            tools_tokens = int(agent.counter.text(json_dumps([TOOL_SCHEMA])) * 1.1)
            agent.ctx.tools_tokens = tools_tokens
            agent.ctx.budget.tools_tokens = tools_tokens
            if args.prompt == "appworld":
                agent.ctx.view.base_prompt = APPWORLD_PROMPT

            try:
                answer = agent.process_query(build_prompt(world.task))
            except _TaskCompleted:
                answer = "(completed via complete_task)"

        completed["value"] = bool(world.task_completed())
        evaluation = world.evaluate().to_dict()
        final_text = str(answer or "")
        for marker_text in ("(appworld-step-limit)", "(Stopped early:"):
            pos = final_text.find(marker_text)
            if pos >= 0:
                final_text = final_text[:pos].strip()
        stats = agent.last_stats or {}
        http_summary = {
            "calls": len(http_sink),
            "http_429": sum(1 for s in http_sink if s == 429),
            "http_5xx": sum(1 for s in http_sink if isinstance(s, int) and 500 <= s < 600),
            "http_4xx_other": sum(
                1 for s in http_sink if isinstance(s, int) and 400 <= s < 500 and s != 429
            ),
            "exceptions": sum(1 for s in http_sink if not isinstance(s, int)),
        }
        return {
            "id": case.id,
            "task_id": case.task_id,
            "dataset": case.dataset,
            "scenario": case.scenario,
            "instruction": world.task.instruction,
            "success": bool(evaluation.get("success")),
            "difficulty": evaluation.get("difficulty"),
            "num_tests": int(evaluation.get("num_tests") or 0),
            "num_passed": len(evaluation.get("passes") or []),
            "num_failed": len(evaluation.get("failures") or []),
            "completed": completed["value"],
            "step_limited": bool(marker["step_limited"]),
            "steps": int(stats.get("steps") or 0),
            "error_steps": sum(1 for item in trace if item["error"]),
            "llm_http": http_summary,
            "trace": trace,
            "final_answer": final_text[:2000],
            "stats": {
                "steps": int(stats.get("steps") or 0),
                "agent_steps": int(stats.get("agent_steps") or 0),
                "prompt_tokens": int(stats.get("prompt_tokens") or 0),
                "output_tokens": int(stats.get("output_tokens") or 0),
                "duration": round(float(stats.get("duration") or 0.0), 3),
            },
        }
    finally:
        world.close()


def json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False)
