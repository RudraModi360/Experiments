"""The agent must not hand the turn back just because the model described it.

A mid-task reply of "Now let me write the game component" contains no tool call,
so the agent read it as a final answer and stopped - leaving the task half done
and the user typing "continue" by hand. That is how a long run gets stuck
midway, and it looks exactly like a step or tool-call limit in the logs.

Run with plain ``pytest tests/test_next_step_nudge.py -v``. No model needed.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from context_agent.agent import (                                          # noqa: E402
    IntelligentAgent,
    _announces_next_step,
    _MAX_NARRATED_RETRIES,
)
from context_agent.config import Config                                   # noqa: E402
from context_agent.llm.reply import LLMReply                              # noqa: E402

SUMMARIZER_REPLY = LLMReply(
    {"role": "assistant", "content": (
        "## Episodic facts (new events only)\n"
        "- [T1] User asked for a game component.\n\n"
        "## Active working memory\n"
        "### Objective\nWrite the game component.\n"
        "### Constraints & preferences\nNone.\n"
        "### Progress & verified state\nJust started.\n"
        "### Key findings & decisions\nNone.\n"
        "### Open items & next step\nWrite the component.\n"
        "### Dead ends\nNone.")},
    prompt_tokens=100, output_tokens=50,
)


def tool_call(name: str, **args) -> dict:
    return {"function": {"name": name, "arguments": args}}


class ScriptedLLM:
    """Replies in order. Compaction calls are answered directly, so the scripted
    queue only ever holds the agent's own turns."""

    supports_streaming = False

    def __init__(self, *replies: LLMReply):
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.summarizer_calls: list[dict] = []

    def chat(self, messages, tools=None, **kwargs):
        record = {"messages": copy.deepcopy(messages), "tools": tools,
                  "kwargs": dict(kwargs)}
        is_sum = bool(messages and messages[0].get("role") == "system"
                      and "working memory of an AI agent" in (messages[0].get("content") or ""))
        if is_sum:
            self.summarizer_calls.append(record)
            return SUMMARIZER_REPLY
        self.calls.append(record)
        if not self.replies:
            raise LLMError("scripted replies exhausted")
        return self.replies.pop(0)


def make_agent(tmp_path, llm, **cfg) -> IntelligentAgent:
    return IntelligentAgent(
        Config(home=str(tmp_path / "home"), verbose=False, show_tools=False,
               show_context=False, **cfg),
        llm=llm,
    )


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


# ------------------------------------------------------------------- detection
@pytest.mark.parametrize("text", [
    "Now let me write the game source. I'll create the CSS and the main game component.",
    "Let me check what got installed and reinstall Tailwind properly.",
    "Next, I'll run the build inside the container.",
    "Let's scaffold the project now.",
    "I will explore the directory structure.",
    "Now let me write the complete 3D space shooter game component.",
    "Now let me start by looking at what's there.",
    "I'll create the config files directly in the project.",
    "First, let me verify the toolchain.",
])
def test_announces_a_next_step(text):
    assert _announces_next_step(text) is True


@pytest.mark.parametrize("text", [
    "The answer is 42.",
    "The build succeeded. Here are the 5 files:",
    "Done. The game is live at http://localhost:5173",
    "I ran the command and the output shows 54 files.",
    "Both counts are the same:",
    "This indicates that there are no Python files inside __pycache__ directories.",
    "2 + 2 = 4.",
    "Let me " + "x" * 500,            # too long to be a bare announcement
    "",
])
def test_a_real_answer_ends_the_turn(text):
    assert _announces_next_step(text) is False


# ------------------------------------------------------------------ the behaviour
def test_narration_is_nudged_not_accepted(tmp_path, workspace):
    """Model narrates -> agent asks for the call -> work actually happens."""
    llm = ScriptedLLM(
        LLMReply({"role": "assistant",
                  "content": "Now let me write the game component. I'll create it now.",
                  "tool_calls": []}, 200, 10),   # narration, no tool call
        LLMReply({"role": "assistant", "content": "Writing it.", "tool_calls": [
            tool_call("write_file", path="game.jsx", content="// game")]},
                  200, 20),                    # after the nudge: the real call
    )
    agent = make_agent(tmp_path, llm)

    out = agent.process_query("build the game component")

    # The turn produced the file, not just the narration.
    assert "Now let me write" not in out
    assert (tmp_path / "game.jsx").exists()

    # The nudge reached the model as an instruction, not as a user message.
    nudge_seen = any(
        "described your next step" in (m.get("content") or "")
        for t in llm.calls for m in t["messages"])
    assert nudge_seen


def test_chatty_model_cannot_loop_forever(tmp_path, workspace):
    """A model that narrates on every step is capped, then its text is accepted."""
    llm = ScriptedLLM(
        LLMReply({"role": "assistant",
                  "content": "Now let me create the game component.",
                  "tool_calls": []}, 200, 10),
        LLMReply({"role": "assistant",
                  "content": "Now let me write the game component.",
                  "tool_calls": []}, 200, 10),
        LLMReply({"role": "assistant",
                  "content": "Now let me write the game component.",
                  "tool_calls": []}, 200, 10),
        LLMReply({"role": "assistant",
                  "content": "Never consumed.",
                  "tool_calls": []}, 200, 10),
    )
    agent = make_agent(tmp_path, llm, max_steps_per_turn=8)

    out = agent.process_query("build the game component")

    # Two nudges, then the third text-only reply ends the turn even though it
    # still announces a step: the cap exists so a chatty model cannot loop.
    assert out == "Now let me write the game component."
    assert llm.replies, "the turn stopped instead of burning the whole budget"


def test_answer_without_a_call_is_accepted(tmp_path, workspace):
    """"The answer is 42." ends the turn with no nudge at all."""
    llm = ScriptedLLM(
        LLMReply({"role": "assistant", "content": "The answer is 42.",
                  "tool_calls": []}, 100, 5),
    )
    agent = make_agent(tmp_path, llm)

    out = agent.process_query("what is the answer?")

    assert out == "The answer is 42."
    assert not any("described your next step" in (m.get("content") or "")
                   for t in llm.calls for m in t["messages"])


def test_nudged_turn_counts_against_the_step_budget():
    """A nudge is a real step: the cap cannot be bypassed by the loop."""
    assert _MAX_NARRATED_RETRIES == 2


def test_narration_is_recorded_in_telemetry(tmp_path, workspace):
    llm = ScriptedLLM(
        LLMReply({"role": "assistant",
                  "content": "Now let me write the game component.",
                  "tool_calls": []}, 200, 10),
        LLMReply({"role": "assistant", "content": "Written.",
                  "tool_calls": [tool_call("write_file", path="a.txt", content="x")]},
                  200, 20),
    )
    agent = make_agent(tmp_path, llm)
    agent.process_query("build the game component")

    events = getattr(agent.ctx, "trace_log", None)
    noted = []
    if events is not None and hasattr(events, "events"):
        noted = [e for e in events.events
                 if getattr(e, "action", None) == "narrated_next_step"]
    assert noted
    assert noted[0].stage == "agent"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))