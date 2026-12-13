"""Zero-cost scripted smoke test with a fake AppWorld (no API, no state files)."""
from __future__ import annotations

import shutil
from pathlib import Path

from context_agent.llm.reply import LLMReply

from . import runner as runner_module
from .cli import build_parser
from .dataset import Case
from .runner import TOOL_NAME, run_case
from .score import is_error, summarize

CHECKS: list[tuple[str, bool]] = []


def check(name: str, condition: bool) -> None:
    CHECKS.append((name, bool(condition)))


class ScriptedLLM:
    supports_streaming = False

    def __init__(self, *replies: LLMReply):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append({"messages": messages, "tools": tools})
        if not self.replies:
            raise RuntimeError("scripted replies exhausted")
        return self.replies.pop(0)


def _reply(code: str) -> LLMReply:
    return LLMReply(
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": TOOL_NAME, "arguments": {"code": code}}}]},
        prompt_tokens=100, output_tokens=50, finish_reason="tool_calls",
    )


class FakeTask:
    instruction = "Show my spotify playlist library."
    supervisor = {"first_name": "Joyce", "last_name": "Weaver",
                  "email": "joyce@example.com", "phone_number": "3155673041"}
    app_descriptions = {"spotify": "Music app", "supervisor": "Personal information"}


class FakeEval:
    def __init__(self, data: dict):
        self.data = data

    def to_dict(self) -> dict:
        return self.data


class FakeWorld:
    def __init__(self, task_id: str, experiment_name: str = "default"):
        self.task_id = task_id
        self.task = FakeTask()
        self.calls = 0
        self.completed = False

    def execute(self, code: str) -> str:
        self.calls += 1
        if "complete_task" in code:
            self.completed = True
            return "Marked the active task complete."
        if self.calls == 1:
            return "Execution failed. Traceback:\n  Exception: Response status code is 422: bad id"
        return '{"ok": true}'

    def task_completed(self) -> bool:
        return self.completed

    def evaluate(self) -> FakeEval:
        return FakeEval({
            "success": self.completed, "difficulty": 1, "num_tests": 2,
            "passes": [{"requirement": "done"}] if self.completed else [],
            "failures": [] if self.completed else [{"requirement": "done"}],
        })

    def close(self) -> None:
        pass


def run_smoke() -> int:
    CHECKS.clear()
    original_world = runner_module.AppWorld
    runner_module.AppWorld = FakeWorld
    args = build_parser().parse_args([
        "--provider", "nvidia", "--model", "smoke-model", "--max-steps", "2",
        "--prompt", "appworld", "--num-ctx", "32768", "--num-predict", "512", "--quiet",
    ])
    home_root = Path("results/smoke-sessions")
    case = Case("fake_1", "dev")
    try:
        recovered = ScriptedLLM(_reply("apis.spotify.show_song(song_id='x')"),
                                _reply("apis.supervisor.complete_task()"))
        r1 = run_case(case, args, home_root / "recovered", llm=recovered)
        failed = ScriptedLLM(_reply("apis.spotify.show_song(song_id='x')"))
        r2 = run_case(case, args, home_root / "failed", llm=failed)

        check("recovered task success", r1["success"] is True)
        check("recovered task completed", r1["completed"] is True)
        check("recovered: two executions", len(r1["trace"]) == 2)
        check("recovered: one error step", r1["error_steps"] == 1)
        check("recovered: error detected in trace", r1["trace"][0]["error"] is True)
        check("failed task not successful", r2["success"] is False)
        check("failed task: one error step", r2["error_steps"] == 1)
        check("failed task not completed", r2["completed"] is False)

        repeated = ScriptedLLM(_reply("apis.spotify.show_song(song_id='x')"),
                               _reply("apis.spotify.show_song(song_id='x')"),
                               _reply("apis.supervisor.complete_task()"))
        args.max_steps = 5
        r3 = run_case(case, args, home_root / "repeated", llm=repeated)
        check("repeat: identical failing code blocked", r3["trace"][1].get("blocked_repeat") is True)
        check("repeat: blocked step not executed by world", "Blocked:" in r3["trace"][1]["output"])
        check("repeat: task still completes after change", r3["success"] is True)
        check("http logging: summary present", r1.get("llm_http", {}).get("calls") == 0)
        check("fallback: disabled by default", build_parser().parse_args([]).fallback_model is None)

        summary = summarize([r1, r2])
        check("summary: 2 tasks", summary["n_tasks"] == 2)
        check("summary: TGC 0.5", summary["tgc"] == 0.5)
        check("summary: error step rate 2/3", round(summary["error_step_rate"], 4) == 0.6667)
        check("summary: recovery 0.5", summary["recovery_rate"] == 0.5)

        check("error marker: 422", is_error("Response status code is 422"))
        check("error marker: clean output", not is_error('{"ok": true}'))
        check("tool name in schema", TOOL_NAME == "appworld_execute")
    finally:
        runner_module.AppWorld = original_world

    failed_checks = [name for name, ok in CHECKS if not ok]
    for name, ok in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"\n{len(CHECKS) - len(failed_checks)}/{len(CHECKS)} checks passed")
    shutil.rmtree(home_root, ignore_errors=True)
    return 1 if failed_checks else 0


if __name__ == "__main__":
    raise SystemExit(run_smoke())
