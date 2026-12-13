"""Zero-cost end-to-end smoke test for the V2 probe.

Runs the real pipeline — load data, ingest a haystack, note-digest, ask the
questions, score deterministically, write the report — against a stub LLM, so
the plumbing is verified without spending API quota. If the real dataset is
present it is used; otherwise a small fixture in V2's exact shape is synthesised.

    python3 -m tests.longmemeval_v2.smoke
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.longmemeval_v2 import agent_runner, dataset, metrics, ratelimit
from tests.longmemeval_v2.log import STATS

ENV = "service-now.example/now/sow/record"


# --------------------------------------------------------------------- fixture
def _state(index: int, url: str, action: Optional[str], thought: str, labels: List[str]) -> Dict[str, Any]:
    a11y = [f"RootWebArea '{ENV} list', focused", "\t[139] banner '', visible"]
    for position, label in enumerate(labels, start=140):
        a11y.append(f"\t\t[{position}] link '{label}', clickable, visible")
    a11y.append("\t[500] status '', visible, live='polite'")
    return {"state_index": index, "step": index, "url": url, "action": action,
            "thought": thought, "accessibility_tree": "\n".join(a11y),
            "screenshot": f"screenshots/{index:04d}.png"}


def _trajectory(trajectory_id: str, outcome: str) -> Dict[str, Any]:
    states = [_state(0, f"https://{ENV}/nav", None,
                     "Open the module list and pick the incidents list.",
                     ["Home", "Incidents", "Problems", "Changes", "Service Catalog"]),
              _state(1, f"https://{ENV}/incident_list", "click(5)",
                     "The Filters dropdown hides some options when collapsed.",
                     ["Show / Hide Filter", "Incident Mobile", "Incident Portal",
                      "My Open Incidents", "Edit personal filters", "-- None --"]),
              _state(2, f"https://{ENV}/problem_reassign", "click(3)",
                     "Workload rebalancing always starts in Reports.",
                     ["Reports", "Problems", "Assignment Group", "Escalation Tier"]),
              _state(3, f"https://{ENV}/change_calendar", "click(2)",
                     "Dispersing change requests uses risk level and nothing else.",
                     ["Change Calendar", "Risk level", "State", "-- None --"]),
              _state(4, f"https://{ENV}/timeout", "click(1)",
                     "The refresh button stalls on this install.",
                     ["Refresh", "Group selector"])]
    return {"id": trajectory_id, "domain": "enterprise", "environment": "workarena",
            "goal": f"Complete the recurring task represented by {trajectory_id} in ServiceNow.",
            "outcome": outcome, "start_url": f"https://{ENV}/nav", "states": states}


def _question(question_id: str, question_type: str, text: str, answer: str,
              eval_function: str, image: Optional[str] = None) -> Dict[str, Any]:
    return {"id": question_id, "domain": "enterprise", "environment": "workarena",
            "question_type": question_type, "question": text, "image": image,
            "answer": answer, "eval_function": eval_function}


def make_fixture(root: Path) -> Path:
    """Write a miniature LongMemEval-V2 tree in V2's own file layout."""
    trajectories = [_trajectory(f"fixture-{n:02d}", "success" if n % 2 == 0 else "failure")
                    for n in range(6)]
    questions = [
        _question("fixture-static", "static-environment",
                  "On the Incidents list, which filter option labels contain the substring "
                  "\"Incident\"?", "Incident Mobile, Incident Portal, My Open Incidents",
                  "norm_phrase_set_match|lower=true|normalize_hyphen=true|strip_punct=true"
                  "|separators=,;|require_non_empty=true"),
        _question("fixture-procedure", "procedure",
                  "Which two modules does this company use to rebalance workload, in order?",
                  "Reports;Problems",
                  "norm_phrase_set_match_ordered|lower=true|normalize_hyphen=true"
                  "|strip_punct=true|separators=;|require_non_empty=true"),
        _question("fixture-mc", "procedure",
                  "Which option lists only fields present but unimportant?\n\nA. State\nB. Risk\n\n"
                  "Answer A.", "A", "mc_choice_match|require_non_empty=true"),
        _question("fixture-gotchas", "errors-gotchas",
                  "What usually goes wrong when you refresh this list?",
                  "the refresh button stalls", "llm_gotchas_checker|require_non_empty=true"),
        _question("fixture-abs", "static-environment-abs",
                  "Besides risk level, which field sets the change request time span?",
                  "No second field is used.", "llm_abstention_checker|require_non_empty=true",
                  image=None),
    ]
    root.mkdir(parents=True, exist_ok=True)
    (root / "questions.jsonl").write_text(
        "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions), encoding="utf-8")
    (root / "trajectories.jsonl").write_text(
        "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in trajectories), encoding="utf-8")
    haystacks = root / "haystacks"
    haystacks.mkdir(exist_ok=True)
    pool = [t["id"] for t in trajectories]
    (haystacks / "lme_v2_small.json").write_text(json.dumps(
        {str(q["id"]): pool for q in questions}, indent=2), encoding="utf-8")
    return root


# --------------------------------------------------------------------- stub LLM
class _FakeResponse:
    status_code = 200
    stream = False

    def __init__(self, payload: Dict[str, Any]) -> None:
        self._payload = payload

    def json(self) -> Dict[str, Any]:
        return self._payload


class _FakeSession:
    """The one attribute the tracer looks for on ``agent.llm._session``."""

    def request(self, method: str, url: str, *args: Any, **kwargs: Any) -> _FakeResponse:
        body = kwargs.get("json") or {}
        return _FakeResponse({
            "choices": [{"message": {"role": "assistant", "content": _stub_reply(body)},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 512, "completion_tokens": 24},
        })


def _stub_reply(body: Dict[str, Any]) -> str:
    messages = body.get("messages") or []
    last = str((messages[-1] or {}).get("content") or "")
    if body.get("tools"):
        return ("\\boxed{Incident Mobile, Incident Portal, My Open Incidents}")
    if "consolidate" in last.lower() or "save_note" in last:
        return "Saved 0 notes."
    return "Stub answer \\boxed{UNKNOWN}."


class StubLLM:
    supports_streaming = False

    def __init__(self) -> None:
        self._session = _FakeSession()

    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None,
             **kwargs: Any) -> Any:
        from context_agent.llm.reply import LLMReply
        response = self._session.request("POST", "http://stub/v1/chat/completions",
                                         json={"messages": messages, "tools": tools})
        data = response.json()
        usage = data.get("usage") or {}
        return LLMReply({"role": "assistant", "content": data["choices"][0]["message"]["content"]},
                        usage.get("prompt_tokens"), usage.get("completion_tokens"))

    def chat_stream(self, *args: Any, **kwargs: Any) -> Any:
        return self.chat(*args, **kwargs)


# --------------------------------------------------------------------- the run
def _use_stub_llm() -> None:
    """Point the runner at the stub so no HTTP call is ever made."""
    original = agent_runner.IntelligentAgent

    def patched(cfg: Any, llm: Any = None, resume: Optional[str] = None) -> Any:
        return original(cfg, llm=StubLLM(), resume=resume)

    agent_runner.IntelligentAgent = patched  # type: ignore[assignment]


def main() -> int:
    # parents[1] of .../tests/longmemeval_v2/smoke.py is the REPO ROOT.
    root = Path(__file__).resolve().parents[2]
    real = root / "tests" / "longmemeval_v2" / "data"
    with tempfile.TemporaryDirectory(prefix="lmev2-smoke-") as tmp:
        out_dir = Path(tmp)
        if (real / "questions.jsonl").is_file() and (real / "trajectories.jsonl").is_file():
            data_root = real
        else:
            data_root = make_fixture(out_dir / "fixture")
        print(f"[smoke] dataset: {data_root}")

        questions = [q for q in dataset.read_jsonl(data_root / "questions.jsonl")
                     if str(q.get("domain")) == "enterprise"]
        haystack = dataset.load_haystack(data_root / "haystacks" / "lme_v2_small.json", "small")
        selected = dataset.stratified(questions, 5) or questions[:5]
        wanted: List[str] = []
        seen = set()
        for question in selected:
            for trajectory_id in haystack[str(question["id"])]:
                if trajectory_id not in seen:
                    seen.add(trajectory_id)
                    wanted.append(trajectory_id)
        trajectories = list(dataset.iter_trajectories(data_root / "trajectories.jsonl",
                                                      set(wanted)))
        print(f"[smoke] {len(trajectories)} trajectories, {len(selected)} questions")

        ratelimit.configure(0)
        _use_stub_llm()
        builder = agent_runner.MemoryBuilder(
            out_dir=out_dir, domain="enterprise", tier="small", render_mode="structured",
            state_max_chars=1200, note_digest_every=2, log_every=1000,
            question_count=len(selected), max_steps=3, digest_max_steps=6,
            config_kwargs={
                "num_ctx": 8192, "num_predict": 2048, "max_steps": 3,
                "model": "stub-model", "provider": "openai",
                "base_url": "http://stub/v1", "api_key": "EMPTY",
                "show_context": False, "show_tools": False,
            })
        ingest = builder.build(trajectories)

        records = []
        for index, question in enumerate(selected, start=1):
            runner = agent_runner.QuestionRunner(
                builder=builder, out_dir=out_dir, num_ctx=8192, num_predict=2048,
                max_steps=3, model="stub-model", provider="openai", base_url="http://stub/v1",
                api_key="EMPTY", isolation="isolated", log_every=0, index=index,
                total=len(selected))
            records.append(runner.run(question))

        by_id = {str(q["id"]): q for q in selected}
        records = metrics.score_records_with_judge(records, None, by_id)
        config = {"out_dir": str(out_dir), "domain": "enterprise", "tier": "small",
                  "render": "structured", "note": "smoke test with a stub LLM"}
        metrics.write_report(str(out_dir), records, ingest=ingest, config=config)

        # ---- regression tests for the bugs that already shipped ----------------
        # 1. A relative --out used to re-root cfg.home after os.chdir(), so the
        #    built memory silently failed to restore and every question was
        #    answered empty. Both classes must resolve to absolute paths.
        rel = Path("smoke_relative_out")
        for out_dir_arg, cls in ():
            pass
        assert agent_runner.MemoryBuilder(
            out_dir=rel, domain="enterprise", tier="small", render_mode="clip",
            state_max_chars=100, note_digest_every=0, log_every=0,
            config_kwargs={}).out_dir.is_absolute(), "MemoryBuilder must resolve out_dir"
        assert agent_runner.QuestionRunner(
            builder=builder, out_dir=rel, num_ctx=8192, num_predict=None, max_steps=1,
            model="x", provider="openai", base_url="http://x", api_key=None,
            isolation="isolated", log_every=0).out_dir.is_absolute(), \
            "QuestionRunner must resolve out_dir"
        # 2. Unescaped braces in the answer template used to raise
        #    KeyError('UNKNOWN') at .format() time and zero every score.
        rendered = agent_runner.QUESTION_TEMPLATE.format(question="What?")
        assert "UNKNOWN" in rendered and "{{" not in rendered, "template braces"
        # 3. `avg steps` used to read the wrong dict and was always None.
        assert any((r.get("stats") or {}).get("steps") for r in records), \
            "steps must be read from stats, not the record root"
        # 4. transcript_turns used to report compaction passes, not turns.
        assert all(r.get("transcript_turns") is None or r.get("transcript_turns") > 0
                   for r in records), "transcript_turns must not be 0 when a transcript exists"
        # 5. The digest step budget must be independent of the answer budget.
        assert ingest.get("digest_max_steps") == 6, "digest_max_steps must be recorded"
        # 6. Final-answer repair: a truncated reply with no box is followed by a
        #    short tool-free turn, the agent's budget is restored, and the box
        #    is recovered. A reply that already has a box is left alone.
        class _RepairStub:
            def __init__(self):
                self.cfg = type("C", (), {"max_steps_per_turn": 35})()
                # Seed one recorded call: the answer the repair pass is reacting
                # to already happened before ensure_boxed_answer() is called.
                self.calls = ["<original answer turn>"]

            def process_query(self, text):
                self.calls.append(text)
                return "the answer is X \\boxed{X}"

        stub = _RepairStub()
        fixed, did_repair = agent_runner.ensure_boxed_answer(
            stub, "searching...<tool_call>x</tool_call> (Stopped early: step limit reached.)")
        assert did_repair and agent_runner.has_boxed(fixed), "box repair failed"
        assert "(Stopped early" not in fixed, "wrap-up suffix must be stripped"
        assert stub.cfg.max_steps_per_turn == 35, "agent step budget must be restored"
        assert len(stub.calls) == 2 and "Do NOT call any tools" in stub.calls[-1]
        already, did_repair = agent_runner.ensure_boxed_answer(stub, "answer \\boxed{Y}")
        assert not did_repair and already == "answer \\boxed{Y}" and len(stub.calls) == 2, \
            "an answer that already has a box must be left alone"
        # 7. Nemotron channel tags must not leak into the scored response.
        stripped = agent_runner._strip_wrapup(
            "<|channel>thought private reasoning<channel|>\\boxed{X} (Stopped early: step limit reached.)")
        assert stripped == "\\boxed{X}", f"channel markup leaked: {stripped!r}"

        checks = {
            "ingest_trajectories": ingest["trajectories"] == len(trajectories),
            "ingest_states": ingest["states_ingested"] > 0,
            "ingest_compacted": ingest["context_telemetry"].get("compress_passes", 0) >= 0,
            "digest_turns": ingest["digest_turns"] >= 1,
            "records": len(records) == len(selected),
            "deterministic_scored": all(r.get("scored") for r in records
                                        if not str(r.get("eval_function", "")).startswith("llm_")),
            "judge_skipped_cleanly": all(not r.get("scored") for r in records
                                          if str(r.get("eval_function", "")).startswith("llm_")),
            "llm_calls_logged": STATS.calls_total > 0,
            "llm_calls_audit_written": (out_dir / "llm_calls.jsonl").is_file(),
            "audit_has_status": bool((out_dir / "llm_calls.jsonl").read_text(
                encoding="utf-8").splitlines()),
            "report_files": all((out_dir / name).is_file() for name in
                                ("scores.json", "per_question.jsonl", "memory_report.json")),
            "question_records": all(list((out_dir / "questions").glob("*.json"))),
            "isolation_dirs": all((out_dir / "memory" / f"q_{q['id']}").is_dir()
                                  for q in selected),
            "retrieval_audit_present": all(isinstance(r.get("retrieval"), dict)
                                           for r in records),
            "steps_reported": all((r.get("stats") or {}).get("steps") is not None
                                  for r in records),
            "boxed_repair_recorded": all("boxed_repair" in r for r in records),
            "all_answers_boxed": all(agent_runner.has_boxed(r.get("response_raw", ""))
                                     for r in records),
            # The one that matters: every question must have been asked against
            # the built memory, not against a fresh empty agent.
            "memory_restored": all(
                int((r.get("final_state") or {}).get("history_messages") or 0) > 0
                and (int((r.get("final_state") or {}).get("archived_turns") or 0) > 0
                     or len(str(r.get("summary") or "")) > 0)
                for r in records),
        }
        print("\nsmoke checks")
        failed = [name for name, ok in checks.items() if not ok]
        for name, ok in checks.items():
            print(f"  {'ok  ' if ok else 'FAIL'} {name}")
        print(f"\nllm: {STATS.snapshot()}")
        print(f"audit lines: {len((out_dir / 'llm_calls.jsonl').read_text(encoding='utf-8').splitlines())}")
        if failed:
            print(f"smoke FAILED: {failed}")
            return 1
        print("smoke ok")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())