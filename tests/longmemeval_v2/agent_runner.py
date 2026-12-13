"""Run the memory probe: ingest a haystack into one agent, then ask questions.

Structure, mirroring ``tests/longmemeval/agent_runner.py``:

1. **Ingest** — every trajectory of the question's haystack is rendered and fed
   through ``agent.ctx.add()`` + ``agent.ctx.maintain()``, so compaction, masking
   and emergency truncation fire at exactly the thresholds the live agent uses.
   Nothing about the question is visible during ingest.
2. **Digest** — every ``--note-digest-every`` trajectories the agent is asked to
   consolidate what it just read into ``save_note`` entries (V2's AgentRunbook-R
   pattern), which is what makes this a *memory* test rather than a window test.
3. **Ask** — the question is delivered through ``process_query`` with V2's answer
   contract (``\\boxed{}`` / ``\\boxed{UNKNOWN}``, never guess, search memory
   first), and the agent may use ``search_history`` / ``read_history``.

Two question-isolation modes:

- ``isolated`` (default) — the built session directory is copied per question, so
  question N cannot retrieve question N-1's answer. Costs one directory copy.
- ``shared`` — one agent answers all questions in sequence (cheapest; the agent
  also accumulates its own Q&A, which is realistic but leaks across questions).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from context_agent.agent import IntelligentAgent
from context_agent.config import Config

from . import llm_trace, render
from .dataset import category_of, is_abstention
from .log import STATS, RESET, YELLOW, log, preview

INFRA_MARKERS = ("Model error:", "Internal error (")

# --------------------------------------------------------------- answer repair
# A turn that ends mid-tool-call produces raw markup and no \boxed{}, so the
# scorer silently fails. One short, tool-free follow-up turn recovers the answer
# the agent had already found. This lives in the harness; the agent is untouched.
BOXED_RE = re.compile(r"\\boxed\{[^}]*\}")
FINAL_ANSWER_NUDGE = (
    "Your previous reply did not contain a final answer in \\boxed{}. "
    "Do NOT call any tools. Using ONLY what you already found and have in context, "
    "reply with a single line containing the answer inside \\boxed{}. "
    "If the question's premise is wrong, put that explanation inside \\boxed{}. "
    "If the answer is genuinely absent, put \\boxed{UNKNOWN}."
)


def _strip_wrapup(text: str) -> str:
    """Strip transport artefacts before scoring/judging.

    - the agent's ``(Stopped early: ...)`` suffix
    - ``<|channel>thought ... <channel|>`` wrappers emitted by Nemotron models.
      ``context_agent``'s ``strip_think`` does not recognise these tags, so the
      model's private reasoning would otherwise reach the judge and the scorer.
    """
    value = str(text or "")
    value = re.sub(r"<\|channel\|?>.*?(?:<channel\|>|<\|channel\|>|</\|channel\|>)",
                   "", value, flags=re.S | re.I)
    index = value.find("(Stopped early:")
    return value[:index].strip() if index >= 0 else value.strip()


def has_boxed(text: str) -> bool:
    return bool(BOXED_RE.search(str(text or "")))


def ensure_boxed_answer(agent: IntelligentAgent, answer: str, *,
                        max_steps: int = 3) -> Tuple[str, bool]:
    """Return ``(final_answer, repaired)``.

    ``repaired`` is True only when a follow-up turn actually supplied a box.
    The agent's step budget is temporarily lowered so the follow-up cannot
    wander back into another long tool loop, and always restored afterwards.
    """
    cleaned = _strip_wrapup(answer)
    if has_boxed(cleaned):
        return cleaned, False
    original = agent.cfg.max_steps_per_turn
    agent.cfg.max_steps_per_turn = max_steps
    try:
        reply = agent.process_query(FINAL_ANSWER_NUDGE)
    finally:
        agent.cfg.max_steps_per_turn = original
    reply = _strip_wrapup(reply)
    return (reply, True) if has_boxed(reply) else (cleaned, False)


# NOTE: this is a str.format() template, so every literal brace is doubled.
# A single-brace `\boxed{UNKNOWN}` raises KeyError('UNKNOWN') at .format() time.
QUESTION_TEMPLATE = (
    "You are an experienced colleague who has spent a long time working in this "
    "environment and has read the full history of how tasks are done here.\n"
    "Answer using ONLY your memory of this environment. Do not guess and do not "
    "invent details. Before answering, use `search_history` (and `read_history` "
    "if you need verbatim turns) to check your memory for the relevant page, "
    "control or procedure.\n"
    "Rules for your final reply:\n"
    "1. If the answer is in your memory, answer with it and nothing else.\n"
    "2. If the question's premise is wrong for THIS environment, do NOT answer "
    "\\boxed{{UNKNOWN}}: explicitly name the wrong assumption and put that "
    "explanation inside \\boxed{{}}.\n"
    "3. Use \\boxed{{UNKNOWN}} ONLY when the answer is genuinely absent from this "
    "environment.\n"
    "4. Your final reply MUST end with the answer inside a single \\boxed{{...}}.\n\n"
    "Question:\n{question}"
)
# Cry out at import time if anyone reintroduces the unescaped-brace bug.
assert "{{" not in QUESTION_TEMPLATE.format(question="X"), "unescaped braces in template"


def make_config(*, num_ctx: int, home: str, model: str, base_url: str, api_key: Optional[str],
                provider: str = "openai", num_predict: Optional[int] = None,
                max_steps: int = 8, show_context: bool = False,
                show_tools: bool = False, verbose: bool = False) -> Config:
    """A Config whose budgets scale from ``num_ctx`` exactly as the live agent's do."""
    kwargs: Dict[str, Any] = {
        "model": model,
        "provider": provider,
        "base_url": base_url,
        "num_ctx": num_ctx,
        "home": home,
        "temperature": 0.0,
        "max_steps_per_turn": max_steps,
        "verbose": verbose,
        "show_tools": show_tools,
        "show_context": show_context,
        "request_timeout": 300.0,
    }
    if api_key:
        kwargs["api_key"] = api_key
    if num_predict:
        # Config marks explicitly supplied derived fields and pins them.
        kwargs["num_predict"] = num_predict
    return Config(**kwargs)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


class MemoryBuilder:
    """Ingest one haystack into one agent and leave the session on disk."""

    def __init__(self, *, out_dir: Path, domain: str, tier: str, render_mode: str,
                 state_max_chars: int, note_digest_every: int, log_every: int,
                 config_kwargs: Dict[str, Any], question_count: int = 0,
                 max_steps: int = 8, digest_max_steps: Optional[int] = None) -> None:
        # Absolute, or every later `os.chdir(workspace)` silently re-roots
        # cfg.home and SessionStore can no longer find the built session.
        self.out_dir = Path(out_dir).resolve()
        self.domain = domain
        self.tier = tier
        self.render_mode = render_mode
        self.state_max_chars = state_max_chars
        self.note_digest_every = note_digest_every
        self.log_every = log_every
        self.config_kwargs = dict(config_kwargs)
        self.question_count = question_count
        self.max_steps = max_steps
        # A note-digest turn writes many save_note calls, so it needs a larger
        # step budget than an answer turn; they must not share one budget.
        self.digest_max_steps = digest_max_steps or max_steps
        self.home = self.out_dir / "memory" / domain
        self.audit = self.out_dir / "llm_calls.jsonl"

    # ------------------------------------------------------------------ public
    def build(self, trajectories: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Ingest every trajectory; return the ingest report for ``run.json``."""
        home_dir = self.home
        home_dir.mkdir(parents=True, exist_ok=True)
        self.config_kwargs["home"] = str(home_dir)
        # The ingest agent is also the digest agent: it carries the larger
        # digest budget. Answer turns get their own (smaller) budget.
        self.config_kwargs["max_steps"] = self.digest_max_steps
        agent = IntelligentAgent(make_config(**self.config_kwargs))
        session_dir = Path(agent.store.dir).resolve()
        tracer = llm_trace.install(agent, audit_path=str(self.audit), kind="ingest")
        limits = agent.ctx.limits()
        # Publish a real work estimate up front: every LLM call prints how many
        # are still expected and the heartbeat prints an ETA from it.
        est = render.estimate_compaction_calls(
            trajectories, mode=self.render_mode, max_chars=self.state_max_chars,
            num_ctx=agent.cfg.num_ctx, num_predict=int(agent.cfg.num_predict or 0),
            tools_tokens=agent.ctx.tools_tokens)
        digest_groups = (len(trajectories) // max(1, self.note_digest_every)
                         if self.note_digest_every else 0)
        # A floor, not a promise: compaction passes plus digest steps plus the
        # answer turns, with headroom because a digest turn compacts as it goes.
        est = int((est + digest_groups * 4 + self.question_count * self.max_steps) * 1.25)
        STATS.est_calls_total = est
        log("build", f"[{self.domain}] haystack={len(trajectories)} trajectories | "
                     f"window={agent.cfg.num_ctx} model={agent.cfg.model} | "
                     f"usable={limits.prompt_limit} trigger={limits.trigger} "
                     f"keep={limits.keep} render={self.render_mode} "
                     f"state_max_chars={self.state_max_chars} digest_every={self.note_digest_every} | "
                     f"est. >= {est} LLM calls (floor; see README)")

        started = time.monotonic()
        digest_group: List[Dict[str, Any]] = []
        digest_calls = 0
        self._degraded_digests: List[Dict[str, Any]] = []
        traj_report: List[Dict[str, Any]] = []
        total_states = 0
        total_chars = 0
        try:
            for index, trajectory in enumerate(trajectories, start=1):
                STATS.set_unit(f"ingest {trajectory.get('id')}", index, len(trajectories))
                messages = render.render_trajectory(
                    trajectory, index, len(trajectories),
                    mode=self.render_mode, max_chars=self.state_max_chars)
                chars = render.trajectory_characters(messages)
                total_states += len(messages)
                total_chars += chars
                traj_started = time.monotonic()
                for position, message in enumerate(messages, start=1):
                    agent.ctx.add({"role": message["role"], "content": message["content"]})
                    agent.ctx.maintain()
                    if self.log_every and position % self.log_every == 0:
                        totals = agent.ctx.telemetry.totals
                        log("ingest", f"[{self.domain} {index}/{len(trajectories)}] "
                                      f"state {position}/{len(messages)} of {trajectory.get('id')} | "
                                      f"compress={totals.get('compress_passes')} "
                                      f"mask={totals.get('mask_passes')} "
                                      f"emergency={totals.get('emergency_passes')} | "
                                      f"view={agent.ctx.view_tokens()} | {STATS.status_line()}")
                agent.ctx.maintain()
                digest_group.append(trajectory)
                traj_report.append({
                    "trajectory_id": trajectory.get("id"),
                    "goal": str(trajectory.get("goal") or "")[:200],
                    "outcome": trajectory.get("outcome"),
                    "states": len(messages),
                    "characters": chars,
                    "seconds": round(time.monotonic() - traj_started, 2),
                })
                if self.note_digest_every and (
                        len(digest_group) >= self.note_digest_every
                        or (index == len(trajectories) and digest_group)):
                    digest_calls += self._digest(agent, digest_group, index)
                    digest_group = []
                log("ingest", f"[{self.domain} {index}/{len(trajectories)}] "
                              f"{trajectory.get('id')} done | states={len(messages)} "
                              f"chars={chars} | {STATS.status_line()}")
        finally:
            tracer.close()

        duration = time.monotonic() - started
        totals = dict(agent.ctx.telemetry.totals or {})
        totals.pop("last", None)
        report = {
            "domain": self.domain,
            "tier": self.tier,
            "trajectories": len(trajectories),
            "states_ingested": total_states,
            "characters_ingested": total_chars,
            "render_mode": self.render_mode,
            "state_max_chars": self.state_max_chars,
            "note_digest_every": self.note_digest_every,
            "digest_max_steps": self.digest_max_steps,
            "digest_turns": digest_calls,
            "degraded_digests": list(self._degraded_digests),
            "seconds": round(duration, 2),
            "session_dir": str(session_dir),
            "session_id": agent.store.sid,
            "context_telemetry": _jsonable(totals),
            "context_passes": [_jsonable(p.to_dict()) for p in agent.ctx.telemetry.passes],
            "final_state": {
                "history_messages": len(agent.ctx.history),
                "summary_chars": len(agent.state.summary or ""),
                "episodic_entries": len(agent.state.episodic or []),
                "archive_index_rows": len(agent.state.archive_index or []),
                "notes": len(agent.state.notes or {}),
                "notes_chars": agent.state.notes_chars(),
                "plan_chars": len(agent.state.plan or ""),
                "archived_turns": agent.state.archived_turns,
                "notes_with_trajectory_id": sum(
                    1 for key, value in (agent.state.notes or {}).items()
                    if re.search(r"\b[0-9a-f]{8}\b", str(key) + " " + str(value))),
            },
            "llm": STATS.snapshot(),
            "trajectories_detail": traj_report,
        }
        log("build", f"[{self.domain}] ingest complete | states={total_states} "
                     f"chars={total_chars} in {duration:.0f}s | "
                     f"notes={len(agent.state.notes)} summary={len(agent.state.summary)}c "
                     f"episodic={len(agent.state.episodic)} | {STATS.status_line()}")
        (self.out_dir / "memory_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return report

    def _digest(self, agent: IntelligentAgent, group: List[Dict[str, Any]], index: int) -> int:
        """Ask the agent to fold what it just read into durable notes."""
        if not group:
            return 0
        STATS.set_unit(f"digest {group[0].get('id')}..{group[-1].get('id')}", index, index)
        # Keep the inline evidence inside the user-message spill threshold, so
        # the prompt is not pushed to a file (which would force a read_file loop).
        lim = agent.ctx.limits()
        inline_budget = int(lim.prompt_limit * agent.cfg.max_user_ratio * 0.8) * 4
        before = len(agent.state.notes or {})
        instruction = render.digest_instruction(group, inline_budget=inline_budget)
        log("digest", f"[{self.domain}] digesting {len(group)} trajectories "
                      f"({group[0].get('id')}..{group[-1].get('id')}) | "
                      f"inline evidence {len(instruction)}c | "
                      f"{before} notes so far")
        reply = agent.process_query(instruction)
        failed = any(reply.startswith(marker) for marker in INFRA_MARKERS)
        capped = "Stopped early:" in reply[-400:] or "step limit reached" in reply[-400:]
        log("digest", f"[{self.domain}] digest reply: {preview(reply, 200)}"
                      + (f" {YELLOW}[infra failure]{RESET}" if failed else "")
                      + (f" {YELLOW}[step limit hit - raise --max-steps]{RESET}" if capped else ""))
        after = len(agent.state.notes or {})
        got_ids = sum(1 for key, value in (agent.state.notes or {}).items()
                      if re.search(r"\b[0-9a-f]{8}\b", str(key) + " " + str(value)))
        if failed or capped or after <= before:
            self._degraded_digests.append({
                "group": [str(t.get("id")) for t in group], "infra": failed,
                "step_limited": capped, "notes_before": before, "notes_after": after,
                "notes_with_id": got_ids})
        return 1


class QuestionRunner:
    """Ask one question against a session whose memory is already built."""

    def __init__(self, *, builder: MemoryBuilder, out_dir: Path, num_ctx: int,
                 model: str, base_url: str, api_key: Optional[str], provider: str,
                 num_predict: Optional[int], max_steps: int, isolation: str,
                 log_every: int, index: int = 0, total: int = 0,
                 box_repair: bool = True) -> None:
        self.builder = builder
        self.box_repair = box_repair
        # Absolute: `run()` chdirs into the workspace before building the agent,
        # and a relative home would then resolve against the workspace.
        self.out_dir = Path(out_dir).resolve()
        self.num_ctx = num_ctx
        self.model = model
        self.base_url = base_url
        self.api_key = api_key
        self.provider = provider
        self.num_predict = num_predict
        self.max_steps = max_steps
        self.isolation = isolation
        self.log_every = log_every
        self.index = index
        self.total = total

    # ------------------------------------------------------------------ session
    def _prepare_home(self, qid: str) -> Tuple[str, Optional[str]]:
        """Return ``(home, resume_sid)`` for this question's agent.

        ``isolated`` copies the built session (transcript, spills, snapshot) so
        this question's turns cannot be retrieved by a later one; ``shared``
        reuses the built session in place. The copy must land in
        ``<home>/sessions/<sid>`` because that is where ``SessionStore`` looks,
        and it is verified before the agent is built — a failed restore would
        otherwise silently answer every question from an empty memory.
        """
        built = self.builder.home / "sessions"
        if self.isolation != "isolated" or not built.is_dir():
            return str(self.builder.home), None
        sid = self._latest_session_id(built)
        home = self.out_dir / "memory" / f"q_{qid}"
        target = home / "sessions"
        if home.exists():
            shutil.rmtree(home, ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(built, target)
        if sid is None or not (target / sid / "state.json").is_file():
            raise RuntimeError(
                f"memory restore failed for {qid}: no state.json under {target / (sid or '?')}; "
                "the question would be answered with an empty memory")
        return str(home), sid

    @staticmethod
    def _latest_session_id(sessions_dir: Path) -> Optional[str]:
        names = sorted(p.name for p in sessions_dir.iterdir()
                       if p.is_dir() and (p / "state.json").is_file())
        return names[-1] if names else None

    # ------------------------------------------------------------------ public
    def run(self, question: Dict[str, Any]) -> Dict[str, Any]:
        qid = str(question.get("id"))
        category = category_of(question)
        text = str(question.get("question") or "")
        STATS.set_unit(f"answer {qid}", self.index, self.total)
        log("ask", f"[{self.index}/{self.total}] {qid} {category}"
                   + (" [abs]" if is_abstention(question) else "")
                   + f" | {preview(text, 120)}")
        record: Dict[str, Any] = {
            "question_id": qid,
            "domain": question.get("domain"),
            "category": category,
            "question_type": question.get("question_type"),
            "is_abstention": is_abstention(question),
            "eval_function": question.get("eval_function"),
            "question": text,
            "question_image": question.get("image"),
            "answer_gold": _jsonable(question.get("answer")),
            "environment": question.get("environment"),
        }
        started = time.monotonic()
        home, resume = self._prepare_home(qid)
        config_kwargs = dict(self.builder.config_kwargs)
        config_kwargs.update({
            "home": home, "num_ctx": self.num_ctx, "model": self.model,
            "base_url": self.base_url, "api_key": self.api_key,
            "provider": self.provider, "num_predict": self.num_predict,
            "max_steps": self.max_steps,
        })
        workspace = self.out_dir / "memory" / f"q_{qid}" / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        # A once-written guard: the copy must exist before we chdir, because
        # after chdir only an absolute home still points at the right directory.
        resolved_home = Path(home).resolve()
        if resume and not (resolved_home / "sessions" / resume / "state.json").is_file():
            raise RuntimeError(
                f"memory restore failed for {qid}: {resolved_home}/sessions/{resume}/state.json "
                "is missing; the question would be answered with an empty memory")
        agent: Optional[IntelligentAgent] = None
        tracer = None
        answer = ""
        infra = False
        repaired = False
        previous_cwd = os.getcwd()
        try:
            os.chdir(workspace)
            agent = IntelligentAgent(make_config(**config_kwargs), resume=resume)
            tracer = llm_trace.install(agent, audit_path=str(self.builder.audit),
                                       kind=f"answer:{qid}")
            answer = agent.process_query(QUESTION_TEMPLATE.format(question=text))
            infra = any(answer.startswith(marker) for marker in INFRA_MARKERS)
            if not infra and self.box_repair and not has_boxed(_strip_wrapup(answer)):
                log("ask", f"[{self.index}/{self.total}] {qid} no \\boxed{{}} in reply "
                           f"-> final-answer pass (3 steps, no tools)")
                answer, repaired = ensure_boxed_answer(agent, answer)
                if repaired:
                    log("ask", f"[{self.index}/{self.total}] {qid} box recovered "
                               f"via final-answer pass")
                else:
                    log("ask", f"[{self.index}/{self.total}] {qid} "
                               f"{YELLOW}still no box after repair pass{RESET}")
            elif not infra:
                answer = _strip_wrapup(answer)
        except Exception as exc:  # noqa: BLE001 - one bad question must not kill the run
            log("ask", f"[{self.index}/{self.total}] {qid} {YELLOW}raised "
                       f"{type(exc).__name__}: {exc}{RESET}")
            answer, infra = f"{type(exc).__name__}: {exc}", True
        finally:
            if tracer is not None:
                tracer.close()
            os.chdir(previous_cwd)

        duration = time.monotonic() - started
        if agent is not None:
            record.update(self._agent_state(agent))
            record["retrieval"] = retrieval_audit(agent, record.get("answer_gold"))
        record.update({
            "response_raw": answer,
            "boxed_repair": repaired,
            "infra": infra,
            "seconds": round(duration, 2),
            "session_dir": home,
            "llm": STATS.snapshot(),
        })
        log("ask", f"[{self.index}/{self.total}] {qid} done in {duration:.1f}s | "
                   f"steps={(agent.last_stats or {}).get('steps', 0) if agent else 0} | "
                   f"{preview(answer, 200)}")
        (self.out_dir / "questions").mkdir(parents=True, exist_ok=True)
        (self.out_dir / "questions" / f"{qid}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return record

    @staticmethod
    def _agent_state(agent: IntelligentAgent) -> Dict[str, Any]:
        """Harvest the agent's own memory artefacts and retrieval behaviour.

        Counted from the live (compacted) history rather than the transcript
        file, so the diagnostic costs nothing on a 15M-character ingest.
        """
        counts = tool_call_counts(agent)
        totals = dict(agent.ctx.telemetry.totals or {})
        totals.pop("last", None)
        return {
            "stats": agent.last_stats or {},
            "tool_stats": dict(agent.tool_stats),
            "tool_calls": counts,
            "context_telemetry": _jsonable(totals),
            "context_passes": [_jsonable(p.to_dict()) for p in agent.ctx.telemetry.passes],
            "final_state": {
                "history_messages": len(agent.ctx.history),
                "summary_chars": len(agent.state.summary or ""),
                "episodic_entries": len(agent.state.episodic or []),
                "archive_index_rows": len(agent.state.archive_index or []),
                "notes": len(agent.state.notes or {}),
                "notes_chars": agent.state.notes_chars(),
                "archived_turns": agent.state.archived_turns,
            },
            "summary": agent.state.summary,
            "episodic": _jsonable(agent.state.episodic),
            "notes": _jsonable(agent.state.notes),
            "archive_index": _jsonable(agent.state.archive_index),
            "transcript_turns": _safe(lambda: agent.store.transcript_count()),
        }


# --------------------------------------------------------------------- retrieval
_HISTORY_TOOLS = ("search_history", "read_history")


def _gold_tokens(answer: Any) -> set:
    return {t for t in re.findall(r"[A-Za-z0-9_]{3,}", str(answer or "").lower())}


def _tokens_of(text: str) -> set:
    return {t for t in re.findall(r"[A-Za-z0-9_]{3,}", str(text or "").lower())}


def retrieval_audit(agent: IntelligentAgent, gold_answer: Any,
                   keep_text_chars: int = 400_000) -> Dict[str, Any]:
    """What the agent actually pulled out of memory, and whether it contained
    the gold answer.

    This is the number the benchmark was missing: without it a 0.0 score cannot
    be attributed to ingest, retrieval or use. ``gold_hit`` is the fraction of
    the reference answer's tokens that appeared in anything the agent read back
    via ``search_history`` / ``read_history``.
    """
    texts: List[str] = []
    turns: List[int] = []
    for message in agent.ctx.history:
        if message.get("role") != "tool":
            continue
        name = str(message.get("tool_name") or "")
        if name not in _HISTORY_TOOLS:
            continue
        body = str(message.get("content") or "")
        texts.append(body)
        found = re.findall(r"\bT(\d+)\b", body[:2000])
        turns.extend(int(t) for t in found)
    joined = "\n".join(texts)
    gold = _gold_tokens(gold_answer)
    found_tokens = gold & _tokens_of(joined)
    return {
        "calls": len(texts),
        "chars": len(joined),
        "distinct_turns_read": len(set(turns)),
        "gold_tokens": len(gold),
        "gold_tokens_found": len(found_tokens),
        "gold_hit": (round(len(found_tokens) / len(gold), 3) if gold else None),
        "gold_missing": sorted(gold - found_tokens),
        "history_tool_text": joined[:keep_text_chars],
    }


def tool_call_counts(agent: IntelligentAgent) -> Dict[str, int]:
    """Per-tool invocation counts over the messages currently in context."""
    counts: Dict[str, int] = {}
    for message in agent.ctx.history:
        for call in message.get("tool_calls") or []:
            name = str(((call or {}).get("function") or {}).get("name") or "")
            if name:
                counts[name] = counts.get(name, 0) + 1
    return counts


def _safe(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - diagnostics must never fail a scored run
        return None