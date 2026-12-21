"""Run one SWE-bench case: agent edits workspace, audit, then FAIL_TO_PASS tests."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from context_agent import Config, IntelligentAgent

from . import _EXPERIMENTS
from .audit import audit_session
from .dataset import Case

TASK_TEMPLATE = (
    "Resolve the following GitHub issue in this repository. Edit the source "
    "code (do not edit tests) to fix the issue, then run the relevant existing "
    "tests to verify your fix.\n\nIssue:\n{problem}{hints}"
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


def _test_python(case: Case) -> str:
    """Per-repo test interpreter (old SWE-bench repos predate Python 3.10+)."""
    if case.repo == "psf/requests":
        from . import DATA_DIR
        venv = DATA_DIR / "venvs" / "requests-py39"
        py = venv / "bin" / "python"
        if not py.exists():
            subprocess.run(["uv", "venv", "--python", "3.9", str(venv)],
                           capture_output=True, text=True, timeout=600)
            subprocess.run(["uv", "pip", "install", "--python", str(py), "pytest==7.4.4"],
                           capture_output=True, text=True, timeout=600)
        if py.exists():
            return str(py)
    return str(_EXPERIMENTS / ".venv" / "bin" / "python")


def run_fail_to_pass(workspace: Path, case: Case, timeout: float) -> dict:
    """Apply test_patch, then run FAIL_TO_PASS nodes with the project venv."""
    patch_path = workspace / ".swebench_test.patch"
    patch_path.write_text(case.test_patch, encoding="utf-8")
    applied = subprocess.run(["git", "apply", str(patch_path)], cwd=str(workspace),
                             capture_output=True, text=True, timeout=120)
    if applied.returncode != 0:
        return {"applied": False, "passed": False,
                "detail": (applied.stderr or applied.stdout)[:500]}
    py = _test_python(case)
    started = time.monotonic()
    try:
        r = subprocess.run([py, "-m", "pytest", *case.fail_to_pass, "-q", "-p", "no:cacheprovider"],
                           cwd=str(workspace), capture_output=True, text=True, timeout=timeout)
        return {"applied": True, "passed": r.returncode == 0,
                "returncode": r.returncode,
                "duration": round(time.monotonic() - started, 1),
                "tail": ((r.stdout or "") + (r.stderr or ""))[-1200:]}
    except subprocess.TimeoutExpired:
        return {"applied": True, "passed": False, "timeout": True,
                "duration": round(time.monotonic() - started, 1)}


def run_case(case: Case, args: Any, home: Path, workspace: Path) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    agent = IntelligentAgent(make_config(args, home))
    totals = {"chat_calls": 0, "prompt_tokens": 0, "output_tokens": 0}
    original_chat = agent._chat

    def _recording_chat(*a: Any, **kw: Any):
        limiter = getattr(args, "_limiter", None)
        if limiter is not None:
            limiter.acquire()
        reply = original_chat(*a, **kw)
        totals["chat_calls"] += 1
        totals["prompt_tokens"] += int(getattr(reply, "prompt_tokens", 0) or 0)
        totals["output_tokens"] += int(getattr(reply, "output_tokens", 0) or 0)
        return reply

    agent._chat = _recording_chat

    hints = f"\n\nHints:\n{case.hints_text}" if case.hints_text.strip() else ""
    query = TASK_TEMPLATE.format(problem=case.problem_statement, hints=hints)
    cwd_before = os.getcwd()
    started = time.monotonic()
    try:
        os.chdir(workspace)
        answer = str(agent.process_query(query) or "")
    finally:
        os.chdir(cwd_before)
    duration = time.monotonic() - started

    # Capability audit BEFORE test_patch touches the workspace.
    audit = audit_session(home, workspace)

    diff = subprocess.run(["git", "diff", "--stat"], cwd=str(workspace),
                          capture_output=True, text=True, timeout=60)
    changed_files = [l.split(" | ")[0].strip() for l in (diff.stdout or "").splitlines() if " | " in l]

    outcome: dict[str, Any] = {"ran": False}
    if getattr(args, "run_tests", True):
        outcome = run_fail_to_pass(workspace, case, timeout=args.test_timeout)

    stats = agent.last_stats or {}
    return {
        "id": case.id,
        "repo": case.repo,
        "difficulty": case.difficulty,
        "base_commit": case.base_commit,
        "gold_patch_files": sorted({l[6:].strip() if l.startswith("+++ b/") else l[4:].strip()
                                    for l in case.gold_patch.splitlines() if l.startswith("+++ ")}),
        "changed_files": changed_files,
        "final_answer": answer[:2000],
        "audit": audit,
        "test_outcome": outcome,
        "resolved": bool(outcome.get("passed")),
        "stats": {**totals, "duration": round(duration, 1),
                  "steps": int(stats.get("steps") or 0),
                  "turn_outcome": (stats.get("turn_outcome") or {}).get("status")},
    }
