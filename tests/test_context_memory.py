"""Regression tests for memory retrieval, compaction preservation, budgets and state sync.

Run with plain ``pytest tests/test_context_memory.py -v``. No model server needed.
"""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from context_agent.agent import IntelligentAgent                      # noqa: E402
from context_agent.config import Config                                # noqa: E402
from context_agent.context.message import public_message               # noqa: E402
from context_agent.context.strategies.repair import RepairStrategy     # noqa: E402
from context_agent.context.summarizer import ContextSummarizer         # noqa: E402
from context_agent.context.token_counter import TokenCounter           # noqa: E402
from context_agent.llm.errors import LLMError                          # noqa: E402
from context_agent.llm.reply import LLMReply                           # noqa: E402


def tool_call(name: str, call_id: str = "", **args) -> dict:
    call = {"function": {"name": name, "arguments": args}}
    if call_id:
        call["id"] = call_id
    return call


def reply(text: str = "", *, finish_reason: str = "stop", calls: list | None = None) -> LLMReply:
    return LLMReply(
        {"role": "assistant", "content": text, "tool_calls": calls or []},
        prompt_tokens=200,
        output_tokens=50,
        finish_reason=finish_reason,
    )


class ScriptedLLM:
    """Queues chat replies and records all prompts seen (for agent + summarizer)."""

    supports_streaming = False

    def __init__(self, *replies: LLMReply):
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.summarizer_calls: list[dict] = []

    def chat(self, messages, tools=None, **kwargs):
        record = {"messages": copy.deepcopy(messages), "tools": tools, "kwargs": dict(kwargs)}
        is_sum = bool(messages and messages[0].get("role") == "system"
                      and "working memory of an AI agent" in (messages[0].get("content") or ""))
        if is_sum:
            self.summarizer_calls.append(record)
        else:
            self.calls.append(record)
        if not self.replies:
            raise LLMError("scripted replies exhausted")
        return self.replies.pop(0)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def make_agent(tmp_path, llm: ScriptedLLM, **cfg) -> IntelligentAgent:
    return IntelligentAgent(
        Config(home=str(tmp_path / "home"), verbose=False, show_tools=False, show_context=False, **cfg),
        llm=llm,
    )


# ------------------------------------------------ search_history & read_history
def test_search_and_read_history_retrieve_compacted_turns_and_spills(tmp_path, workspace):
    llm = ScriptedLLM(
        # Compaction reply during maintain()
        reply(
            "## Episodic facts (new events only)\n"
            "- [T1 | 2023/05/01] User started planning a trip to Kyoto.\n\n"
            "## Active working memory\n"
            "### Objective\nHelp user with Python packaging.\n"
            "### Constraints & preferences\nNone.\n"
            "### Progress & verified state\nDiscussed wheels.\n"
            "### Key findings & decisions\nUse pyproject.toml.\n"
            "### Open items & next step\nNone.\n"
            "### Dead ends\nNone."
        ),
        # Step 1: search_history for forgotten multi-word fact
        reply("", finish_reason="tool_calls", calls=[
            tool_call("search_history", "c1", query="coffee creamer Target")
        ]),
        # Step 2: read_history at T1
        reply("", finish_reason="tool_calls", calls=[
            tool_call("read_history", "c2", start_turn=1, limit=2)
        ]),
        # Step 3: final answer
        reply("You redeemed the $5 coffee creamer coupon at Target on 2023/05/01."),
    )
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    # Seed T1 (will be compacted) + a large tool spill + newer topic turns to force compaction
    agent.ctx.add({"role": "user", "content": "Session Date: 2023/05/01\nI redeemed a $5 coupon on coffee creamer at Target yesterday."})
    agent.ctx.add({"role": "assistant", "content": "Got it, Target coupon noted!"})
    agent.ctx.add({"role": "assistant", "content": "", "tool_calls": [tool_call("bash", "b1", command="echo spill")]})
    spill_body = "EARLY_SPILL_CANARY_8842 " + ("log line\n" * 400)
    spill_path = agent.tools.context.save_spill("bash", spill_body)
    agent.ctx.add({"role": "tool", "tool_name": "bash", "content": f"Full copy: {agent.tools.context.short_path(spill_path)}",
                   "_meta": {"tool": "bash", "tool_call_id": "b1", "spill": agent.tools.context.short_path(spill_path)}})
    for i in range(12):
        agent.ctx.add({"role": "user", "content": f"New topic turn {i}: " + ("word " * 180)})
        agent.ctx.add({"role": "assistant", "content": f"Reply {i}: " + ("ok " * 120)})
    agent.ctx.force_compact = True
    agent.ctx.maintain()

    # Verify T1 was folded out of live history
    assert all("coffee creamer" not in (m.get("content") or "") for m in agent.ctx.history)

    # Also test spill search directly via MemoryTools
    spill_search = agent.tools.run("search_history", {"query": "EARLY_SPILL_CANARY_8842"}, 4000)
    assert spill_search.ok and "EARLY_SPILL_CANARY_8842" in spill_search.text

    # Run user question: model uses search_history -> read_history -> answer
    out = agent.process_query("Where did I redeem my coffee creamer coupon?")
    assert "Target" in out
    tool_msgs = [m["content"] for m in agent.ctx.history if m.get("role") == "tool"]
    assert any("T1" in txt and "coffee creamer" in txt for txt in tool_msgs)
    assert any("2023/05/01" in txt and "Target" in txt for txt in tool_msgs)


def test_read_history_paginates_oversized_turn_without_losing_middle(tmp_path, workspace):
    llm = ScriptedLLM()
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    middle = "MIDDLE_TURN_CANARY_5519"
    huge = ("A " * 1500) + middle + (" Z" * 1500)
    agent.ctx.add({"role": "user", "content": huge})

    page1 = agent.tools.run("read_history", {"start_turn": 1, "limit": 1, "offset_chars": 0}, 4000)
    assert page1.ok and "offset_chars=" in page1.text
    # Extract next offset_chars from header and read page 2
    import re
    m = re.search(r"offset_chars=(\d+)", page1.text)
    assert m is not None
    page2 = agent.tools.run("read_history", {"start_turn": 1, "limit": 1, "offset_chars": int(m.group(1))}, 4000)
    assert middle in page1.text or middle in page2.text


# ---------------------------------------------------- free bookkeeping allowance
def test_free_bookkeeping_does_not_burn_step_budget(tmp_path, workspace):
    llm = ScriptedLLM(
        reply("", finish_reason="tool_calls", calls=[tool_call("save_note", "k1", key="canary", content="C-101")]),
        reply("", finish_reason="tool_calls", calls=[tool_call("update_plan", "k2", plan="1. Search\n2. Write")]),
        reply("", finish_reason="tool_calls", calls=[tool_call("search_history", "k3", query="canary")]),
        reply("", finish_reason="tool_calls", calls=[tool_call("read_history", "k4", start_turn=1, limit=2)]),
        # Real work step 1 of max_steps_per_turn=2:
        reply("", finish_reason="tool_calls", calls=[tool_call("write_file", "w1", path="out.txt", content="C-101\n")]),
        # Real work step 2 of max_steps_per_turn=2:
        reply("Wrote out.txt with C-101."),
    )
    agent = make_agent(tmp_path, llm, max_steps_per_turn=2, num_ctx=16384)
    out = agent.process_query("Save a note, check history, and write out.txt.")
    assert "Stopped early" not in out
    assert out == "Wrote out.txt with C-101."
    assert (tmp_path / "out.txt").read_text() == "C-101\n"


def test_free_bookkeeping_is_capped_and_loop_guarded(tmp_path, workspace):
    # More than _MAX_FREE_BOOKKEEPING (6) distinct save_note calls eventually consume real steps and wrap up
    scripted = [
        reply("", finish_reason="tool_calls", calls=[tool_call("save_note", f"id{i}", key=f"k{i}", content=f"v{i}")])
        for i in range(10)
    ] + [reply("Wrapped up cleanly.")]
    llm = ScriptedLLM(*scripted)
    agent = make_agent(tmp_path, llm, max_steps_per_turn=2, num_ctx=16384)
    out = agent.process_query("Keep saving notes.")
    assert "step limit reached" in out


# ------------------------------------------- summarizer no middle-chop & length
def test_render_items_splits_long_messages_without_dropping_middle(tmp_path):
    cfg = Config(home=str(tmp_path / "home"), num_ctx=16384)
    seen_chunks: list[str] = []

    class CaptureLLM:
        supports_streaming = False

        def chat(self, messages, tools=None, **kwargs):
            seen_chunks.append(messages[-1]["content"])
            return reply(
                "## Episodic facts (new events only)\n- [T1] Canary kept.\n\n"
                "## Active working memory\n### Objective\nTest.\n"
                "### Key findings & decisions\nFOUND_CANARY.\n"
                "### Open items & next step\nDone.\n### Dead ends\nNone."
            )

    summ = ContextSummarizer(cfg, CaptureLLM(), lambda *a, **k: None)
    middle_canary = "UNIQUE_MIDDLE_SESSION_FACT_9971"
    big_user = "Session Date: 2023/04/15\n" + ("filler line\n" * 600) + middle_canary + "\n" + ("tail filler\n" * 600)
    history = [{"role": "user", "content": big_user, "_meta": {"seq": 1}}]
    active, episodic = summ.fold_state(history, "", use_llm=True)
    assert any(middle_canary in c for c in seen_chunks), "middle canary was dropped before LLM summarization!"
    assert "Session Date: 2023/04/15" in seen_chunks[-1]
    assert active and episodic


def test_summarizer_recovers_when_output_hits_length_truncation(tmp_path):
    cfg = Config(home=str(tmp_path / "home"), num_ctx=32768)

    class TruncateThenFixLLM:
        supports_streaming = False

        def __init__(self):
            self.calls = []

        def chat(self, messages, tools=None, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return reply(
                    "## Episodic facts (new events only)\n- [T1] Started work.\n\n"
                    "## Active working memory\n### Objective\n" + ("verbose text " * 20) + "cut mid",
                    finish_reason="length",
                )
            return reply(
                "## Episodic facts (new events only)\n- [T1] Exact value 42 preserved.\n\n"
                "## Active working memory\n### Objective\nClean complete summary.\n"
                "### Open items & next step\nVerify.\n### Dead ends\nNone.",
                finish_reason="stop",
            )

    llm = TruncateThenFixLLM()
    summ = ContextSummarizer(cfg, llm, lambda *a, **k: None)
    res = summ.summarize_step("", "USER[T1]: Exact value is 42.")
    assert res is not None
    active, episodic = res
    assert len(llm.calls) == 2
    assert "Clean complete summary." in active
    assert "42" in episodic


# ----------------------------------------- episodic & notes overflow persistence
def test_episodic_and_notes_overflow_archive_to_disk_and_stay_searchable(tmp_path, workspace):
    llm = ScriptedLLM()
    agent = make_agent(tmp_path, llm, num_ctx=16384, max_episodic_chars=300, max_notes_chars=120, max_note_chars=80)

    for i in range(5):
        agent.state.add_episodic(
            f"T{i*2+1}-T{i*2+2}",
            f"Fact batch {i}: secret_token_{i} recorded.",
            date=f"2023/05/0{i+1}",
            overflow_sink=agent.store.append_episodic,
        )
    # Oldest episodic batches overflowed to disk, newest fit in prompt
    assert len(agent.state.episodic) < 5
    archived = agent.store.read_episodic()
    assert any("secret_token_0" in e["text"] for e in archived)

    # Save notes beyond max_notes_chars -> archives instead of failing with ToolError
    r1 = agent.tools.run("save_note", {"key": "early", "content": "EARLY_NOTE_VAL_77 " + "x" * 40}, 4000)
    r2 = agent.tools.run("save_note", {"key": "later", "content": "LATER_NOTE_VAL_88 " + "y" * 40}, 4000)
    assert r1.ok and r2.ok
    found = agent.tools.run("search_history", {"query": "EARLY_NOTE_VAL_77"}, 4000)
    assert found.ok and "EARLY_NOTE_VAL_77" in found.text


# ----------------------------------------- budget floor, file sync & stage order
def test_16k_history_budget_does_not_collapse_to_400_and_syncs_file_tracker(tmp_path, workspace):
    (tmp_path / "app.py").write_text("line1\nline2\nline3\n")
    llm = ScriptedLLM(
        reply(
            "## Episodic facts (new events only)\n- [T1-T3] Read and edited app.py.\n\n"
            "## Active working memory\n### Objective\nFix bug.\n"
            "### Open items & next step\nTest.\n### Dead ends\nNone."
        )
    )
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    # Populate stable memory so overhead is realistic (~2000 tokens)
    agent.state.summary = "Active goal " * 100
    agent.state.notes["spec"] = "Keep CANARY-123 " * 30

    overhead = agent.counter.text(agent.ctx.system_text()) + agent.counter.text(agent.ctx.view.volatile_text())
    hb = agent.ctx.budget.history_budget(overhead)
    assert hb > 1000, f"16k history budget collapsed too low: {hb}"

    # Read app.py and record an edit so rec.reads is non-empty and rec.edits > 0
    agent.ctx.add({"role": "user", "content": "Inspect app.py"})
    res_read = agent.tools.run("read_file", {"path": "app.py"}, 4000)
    agent.ctx.add({"role": "assistant", "content": "", "tool_calls": [tool_call("read_file", "r1", path="app.py")]})
    agent.ctx.add_tool_result("read_file", {"path": "app.py"}, res_read, call_id="r1")
    assert agent.files.get("app.py").reads == [[1, 3]]

    # Newer units that push past keep budget so the read_file unit gets compacted
    for i in range(6):
        agent.ctx.add({"role": "user", "content": f"Turn {i}: " + ("stuff " * 250)})
        agent.ctx.add({"role": "assistant", "content": f"Ack {i}: " + ("ok " * 120)})
    agent.ctx.force_compact = True
    agent.ctx.maintain()

    # Compacted read_file must clear FileTracker.reads and warn in render()
    assert agent.files.get("app.py").reads == []
    assert "no verified copy in context" in agent.files.render()


def test_maintain_masks_bulky_tool_output_before_folding_and_preserves_full_args(tmp_path, workspace):
    llm = ScriptedLLM(
        reply(
            "## Episodic facts (new events only)\n- [T1-T3] Wrote script.py.\n\n"
            "## Active working memory\n### Objective\nVerify.\n### Open items & next step\nNone.\n### Dead ends\nNone."
        )
    )
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    # Add an old unit with huge write_file arg (> clear_arg_chars=600) and huge bash tool output (> clear_min_chars=500)
    big_code = "def f():\n    return 'ARG_CANARY_404'\n" + ("# pad\n" * 200)
    agent.ctx.add({"role": "user", "content": "Write and test script.py"})
    agent.ctx.add({"role": "assistant", "content": "", "tool_calls": [
        tool_call("write_file", "w1", path="script.py", content=big_code)
    ]})
    big_out = "TOOL_BODY_LINE " * 800  # ~12k chars -> ~3500 tokens, below trigger alone until padded
    agent.ctx.add({"role": "tool", "tool_name": "bash", "content": big_out,
                   "_meta": {"tool": "bash", "args": "pytest", "tool_call_id": "w1"}})

    # Add enough recent units (outside keep_recent_units=3) so total exceeds 16k trigger,
    # while masking big_out drops tokens cleanly below clear_target -> mask runs, no fold needed yet!
    for i in range(5):
        agent.ctx.add({"role": "user", "content": f"Recent user {i}: " + ("x " * 400)})
        agent.ctx.add({"role": "assistant", "content": f"Recent assistant {i}: " + ("y " * 200)})

    agent.ctx.maintain()
    last_pass = agent.ctx.telemetry.passes[-1]
    kinds = [a["kind"] for a in last_pass.actions]
    assert "mask" in kinds
    assert "compress" not in kinds  # selective mask brought it under clear_target without erasing turns!
    # Verify full_args was preserved in _meta while public_message strips it
    shrunk_msg = agent.ctx.history[1]
    assert "full_args" in (shrunk_msg.get("_meta") or {})
    assert "full_args" not in (public_message(shrunk_msg).get("_meta") or {})
    # And summarizer render_items sees ARG_CANARY_404 from full_args
    rendered = ContextSummarizer.render_items([shrunk_msg])
    assert any("ARG_CANARY_404" in text for _, _, text in rendered)


def test_emergency_spills_before_truncating_and_repair_matches_tool_call_ids(tmp_path, workspace):
    llm = ScriptedLLM()
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    # Single massive message > 16k prompt_limit triggers emergency truncation
    giant = "EMERGENCY_CANARY_3311 " + ("data block\n" * 3000)
    agent.ctx.add({"role": "user", "content": giant})
    agent.ctx.maintain()
    msg_text = agent.ctx.history[0]["content"]
    assert "spill/" in msg_text
    assert any("spill/" in s["path"] for s in agent.state.saved)

    # RepairStrategy pairs out-of-order tool results by tool_call_id
    rep = RepairStrategy(lambda *a, **k: None)
    broken = [
        {"role": "assistant", "content": "", "tool_calls": [
            tool_call("read_file", "call_A", path="a.py"),
            tool_call("read_file", "call_B", path="b.py"),
        ]},
        {"role": "tool", "tool_name": "read_file", "content": "B body", "_meta": {"tool_call_id": "call_B"}},
        {"role": "tool", "tool_name": "read_file", "content": "A body", "_meta": {"tool_call_id": "call_A"}},
    ]
    fixed = rep.apply(broken)
    assert fixed is not None
    assert fixed[1]["content"] == "A body" and fixed[2]["content"] == "B body"


def test_token_counter_calibrates_downward_cautiously_and_session_handles_u2028(tmp_path, workspace):
    tc = TokenCounter()
    tc.scale = 1.6
    # Cache hit (too small ratio < 0.70) must be ignored
    tc.calibrate(2000, 400)
    assert tc.scale == 1.6
    # Real consistent overestimate (0.85 ratio) nudges downward gently toward 1.0
    tc.calibrate(2000, 1700)
    assert 1.0 <= tc.scale < 1.6

    llm = ScriptedLLM()
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    agent.ctx.add({"role": "user", "content": "Line one\u2028Line two with key FACT_U2028\u2029End"})
    assert agent.store.transcript_count() == 1
    hits = agent.store.search_transcript("FACT_U2028")
    assert len(hits) == 1 and hits[0]["seq"] == 1


# ----------------------------------------------- longmemeval workspace sandbox
def test_longmemeval_runner_isolates_cwd_per_instance(tmp_path, monkeypatch):
    from tests.longmemeval import agent_runner

    orig_cwd = os.getcwd()
    seen_cwds: list[str] = []

    class SandboxFakeLLM:
        supports_streaming = False

        def chat(self, messages, tools=None, **kwargs):
            seen_cwds.append(os.getcwd())
            return reply("42")

    monkeypatch.setattr(agent_runner, "IntelligentAgent", lambda cfg: IntelligentAgent(cfg, llm=SandboxFakeLLM()))
    inst = {
        "question_id": "qid_sandbox",
        "question_type": "single-session-user",
        "question": "What number?",
        "question_date": "2023/05/01",
        "answer": "42",
        "haystack_session_ids": ["s1"],
        "haystack_dates": ["2023/05/01"],
        "haystack_sessions": [[{"role": "user", "content": "My number is 42.", "has_answer": True}]],
        "answer_session_ids": ["s1"],
    }
    rec = agent_runner.run_instance(inst, out_dir=str(tmp_path / "lme_out"), mode="session", config_kwargs={"num_ctx": 16384})
    assert os.getcwd() == orig_cwd
    expected_ws = str((tmp_path / "lme_out" / "agent_homes" / "qid_sandbox" / "workspace").resolve())
    assert seen_cwds and Path(seen_cwds[0]).resolve() == Path(expected_ws)
    assert rec["answer"] == "42"
    assert "episodic" in rec and "archived_turns" in rec
    assert (tmp_path / "lme_out" / "qid_sandbox" / "transcript.jsonl").is_file()

    # Relative out_dir must NOT nest out_dir inside workspace/ and must still archive files
    monkeypatch.chdir(tmp_path)
    rel_rec = agent_runner.run_instance(inst, out_dir="rel_out", mode="session", config_kwargs={"num_ctx": 16384})
    assert os.getcwd() == str(tmp_path)
    assert rel_rec["answer"] == "42"
    rel_ws = tmp_path / "rel_out" / "agent_homes" / "qid_sandbox" / "workspace"
    assert not (rel_ws / "rel_out").exists()
    assert (tmp_path / "rel_out" / "qid_sandbox" / "transcript.jsonl").is_file()


# ----------------------------------------- v2 upgrades: index, trim, emergency, retrieval
def test_archive_index_rolls_up_100_turns_and_trim_preserves_bullets(tmp_path, workspace):
    llm = ScriptedLLM()
    agent = make_agent(tmp_path, llm, num_ctx=16384, max_episodic_chars=500)
    for i in range(1, 105):
        agent.state.add_episodic(
            f"T{i}",
            f"- Session {i}: User worked on topic_{i} metric_{i * 10}",
            date=f"2023/05/{(i % 28) + 1:02d}",
            overflow_sink=agent.store.append_episodic,
        )
    rendered = agent.state.render_stable()
    assert "ARCHIVED TURN INDEX" in rendered
    assert "| T1" in rendered
    assert "T104" in rendered or "RECENT EPISODIC MEMORY" in rendered

    from context_agent.context.summarizer import _trim_summary_sections

    bloated = (
        "## Objective\nBuild general agent\n\n"
        "## Constraints & preferences\n- Keep latency low\n\n"
        "## Key findings & decisions\n- Picked SQLite\n- Added WAL mode\n\n"
        "## Progress & verified state\n" + "\n".join(f"- Step {k} finished cleanly" for k in range(35))
        + "\n\n## Dead ends\n- Old failed attempt\n"
    )
    trimmed = _trim_summary_sections(bloated, max_chars=420)
    assert len(trimmed) <= 420
    assert "chars omitted" not in trimmed
    assert "Build general agent" in trimmed
    assert "Keep latency low" in trimmed


def test_emergency_distills_with_llm_resolves_workspace_spill_and_preserves_user_full(tmp_path, workspace):
    llm = ScriptedLLM(
        reply(
            "## Episodic facts (new events only)\n"
            "- [T1 | 2023/06/01] User wants monthly budget report; MIDDLE_EMERGENCY_FACT_7721 confirmed.\n\n"
            "## Active working memory\n### Objective\nPrepare budget report.\n"
            "### Key findings & decisions\n- MIDDLE_EMERGENCY_FACT_7721 kept.\n"
            "### Open items & next step\nVerify totals.\n### Dead ends\nNone."
        )
    )
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    giant = (
        "Session Date: 2023/06/01\nUser: Please help track expenses.\n"
        + ("padding detail\n" * 1600)
        + "User: Important detail MIDDLE_EMERGENCY_FACT_7721 saved at Target.\n"
        + ("trailing detail\n" * 1600)
    )
    agent.ctx.add({"role": "user", "content": giant})
    agent.ctx.maintain()

    # Distilled immediately into working state + readable via both spill/ and /workspace/spill/
    assert "MIDDLE_EMERGENCY_FACT_7721" in agent.state.summary
    assert any("MIDDLE_EMERGENCY_FACT_7721" in e.get("text", "") for e in agent.state.episodic)
    spill_rel = agent.ctx.history[0]["_meta"]["spill"]
    res = agent.tools.run("read_file", {"path": f"/workspace/{spill_rel}", "offset": 1, "limit": 10}, 4000)
    assert res.ok and "Please help track expenses" in res.text

    # Future render_items() on the emergency-condensed user message reads _meta["full"]
    items = ContextSummarizer.render_items([agent.ctx.history[0]], segment_chars=4000)
    assert any("MIDDLE_EMERGENCY_FACT_7721" in text for _, _, text in items)


def test_search_and_read_history_precision_regex_self_echo_and_query_focus(tmp_path, workspace):
    llm = ScriptedLLM(
        reply("You spent $5 on coffee creamer at Target, and there is no mention of Porsche."),
    )
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    # T1: $5 coupon + recipe distractor + long turn where Target is in the middle
    t1_text = (
        "### Session 1\nSession Date: 2023/05/29\n"
        "Assistant: Here is a recipe step with deep flavor.\n"
        + ("filler line\n" * 250)
        + "User: I redeemed a $5 coupon on coffee creamer at Target last Sunday.\n"
        + ("extra chat\n" * 250)
    )
    agent.ctx.add({"role": "user", "content": t1_text})
    agent.ctx.add({"role": "user", "content": "### Session 2\nSession Date: 2023/05/30\nUser: My Ferrari project is going well."})

    # Currency '$5' matches T1; 'album|EP' does NOT falsely match 'recipe' or 'step'
    res_coupon = agent.tools.run("search_history", {"query": "coffee creamer coupon $5"}, 4000)
    assert res_coupon.ok and "[T1" in res_coupon.text
    res_ep = agent.tools.run("search_history", {"query": "album|EP"}, 4000)
    assert res_ep.ok and "No matches" in res_ep.text

    # read_history accepts 'T1' and query= jumps straight to middle instead of offset 0
    focused = agent.tools.run("read_history", {"start_turn": "T1", "query": "coffee creamer Target"}, 4000)
    assert focused.ok and "Target" in focused.text and "coffee creamer" in focused.text

    # Active-turn self-echo exclusion during process_query()
    agent.tools.memory.set_turn_start_seq(agent.store.transcript_count() + 1)
    agent.ctx.add({"role": "user", "content": "Which came first, Ferrari or Porsche 991 Turbo S?"})
    miss = agent.tools.run("search_history", {"query": "Porsche 991 Turbo S"}, 4000)
    assert "No matches" in miss.text
    agent.tools.memory.set_turn_start_seq(None)


def test_mid_turn_compaction_protects_active_retrieval_results(tmp_path, workspace):
    llm = ScriptedLLM(
        reply(
            "## Episodic facts (new events only)\n- [T1-T2 | 2023/01/01] Old background turn.\n\n"
            "## Active working memory\n### Objective\nAnswer active question.\n"
            "### Open items & next step\nNone.\n### Dead ends\nNone."
        )
    )
    agent = make_agent(tmp_path, llm, num_ctx=16384)
    # T1+T2: old history turns (~5500 tokens) + active turn (~2000 tokens) > 16k trigger (~6528)
    agent.ctx.add({"role": "user", "content": "Old topic: " + ("alpha " * 2400)})
    agent.ctx.add({"role": "assistant", "content": "Old reply: " + ("beta " * 1400)})
    # Simulate active turn starting at T3 with retrieved read_history results T4..T7
    agent.ctx.active_turn_start_seq = 3
    agent.ctx.add({"role": "user", "content": "Current Date: 2023/12/10\nCompare event A vs event B"})
    agent.ctx.add({"role": "assistant", "content": "", "tool_calls": [tool_call("read_history", "r1", start_turn=1)]})
    agent.ctx.add({"role": "tool", "tool_name": "read_history", "content": "ACTIVE_EVIDENCE_A " + ("detail " * 450),
                   "_meta": {"tool": "read_history", "tool_call_id": "r1"}})
    agent.ctx.add({"role": "assistant", "content": "", "tool_calls": [tool_call("read_history", "r2", start_turn=2)]})
    agent.ctx.add({"role": "tool", "tool_name": "read_history", "content": "ACTIVE_EVIDENCE_B " + ("detail " * 450),
                   "_meta": {"tool": "read_history", "tool_call_id": "r2"}})

    agent.ctx.maintain()
    live_text = "\n".join(m.get("content") or "" for m in agent.ctx.history)
    # Old turns folded cleanly, active turn retrieval results remained intact!
    assert "alpha alpha" not in live_text
    assert "ACTIVE_EVIDENCE_A" in live_text and "ACTIVE_EVIDENCE_B" in live_text

    # Second scenario: active turn alone crosses trigger (e.g. multiple read_history pages)
    # -> still protected until nearing prompt_limit!
    agent.ctx.add({"role": "assistant", "content": "", "tool_calls": [tool_call("read_history", "r3", start_turn=2)]})
    agent.ctx.add({"role": "tool", "tool_name": "read_history", "content": "ACTIVE_EVIDENCE_C " + ("extra " * 1800),
                   "_meta": {"tool": "read_history", "tool_call_id": "r3"}})
    agent.ctx.maintain()
    live_text2 = "\n".join(m.get("content") or "" for m in agent.ctx.history)
    assert "ACTIVE_EVIDENCE_A" in live_text2 and "ACTIVE_EVIDENCE_C" in live_text2
    agent.ctx.active_turn_start_seq = None
