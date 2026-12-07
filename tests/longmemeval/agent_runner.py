"""Replay a LongMemEval instance through the real `IntelligentAgent`.

The point is to exercise the production context pipeline: every injected turn is
followed by ``ctx.maintain()``, so compaction, masking and emergency truncation
fire at exactly the thresholds the live agent uses. The question is only asked
after the whole history; the agent never sees it during ingestion.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional

from context_agent.agent import IntelligentAgent
from context_agent.config import Config

from .dataset import build_question, build_replay, evidence_turns, is_abstention, question_type
from .log import RED, RESET, log, preview, status_mark

INFRA_MARKERS = ("Model error:", "Internal error (")


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value)


def make_config(*, num_ctx: int, home: str, model: Optional[str] = None,
                provider: Optional[str] = None, base_url: Optional[str] = None,
                api_key: Optional[str] = None, num_predict: Optional[int] = None,
                show_context: bool = False, show_tools: bool = False) -> Config:
    kwargs: Dict[str, Any] = {
        "num_ctx": num_ctx,
        "home": home,
        "verbose": False,
        "show_tools": bool(show_tools),
        "show_context": bool(show_context),
        "max_steps_per_turn": 6,  # enough room for answer synthesis alongside free history recall
    }
    if model:
        kwargs["model"] = model
    if provider:
        kwargs["provider"] = provider
    if base_url:
        kwargs["base_url"] = base_url
    if api_key:
        kwargs["api_key"] = api_key
    if num_predict:
        # Config marks explicitly supplied derived fields and pins them.
        kwargs["num_predict"] = num_predict
    return Config(**kwargs)


def _install_llm_http_logging(agent: Any, qid: str) -> None:
    """Log every HTTP call the agent's LLM adapter makes.

    The summarizer calls the model during every maintenance pass, so without
    this hook a long instance looks stalled while dozens of calls are in flight.
    ``requests.Session.post`` delegates to ``Session.request``, so wrapping the
    latter catches chat, stream and summarizer calls in one place.
    """
    session = getattr(getattr(agent, "llm", None), "_session", None)
    if session is None or not hasattr(session, "request"):
        return
    original = session.request
    counter = {"n": 0}

    def logged_request(method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        counter["n"] += 1
        number = counter["n"]
        started_call = time.monotonic()
        short_url = str(url).split("/v1/")[-1].split("?")[0]
        try:
            response = original(method, url, *args, **kwargs)
            status = int(getattr(response, "status_code", 0) or 0)
            elapsed = time.monotonic() - started_call
            log("LLM", f"{qid} #{number:03d} {status_mark(status)} "
                       f"{method} {short_url} {elapsed:.2f}s")
            return response
        except Exception as exc:
            elapsed = time.monotonic() - started_call
            log("LLM", f"{qid} #{number:03d} {RED}ERR {type(exc).__name__}{RESET} "
                       f"{method} {short_url} {elapsed:.2f}s: {preview(exc, 160)}")
            raise

    session.request = logged_request


def run_instance(instance: dict, *, out_dir: str, mode: str = "replay",
                 config_kwargs: Optional[Dict[str, Any]] = None,
                 log_every: int = 0) -> Dict[str, Any]:
    """Ingest one instance and answer its question. Returns a JSON-ready record."""
    qid = str(instance["question_id"])
    config_kwargs = dict(config_kwargs or {})
    n_sessions = len(instance.get("haystack_sessions") or [])
    n_dataset_turns = sum(len(session) for session in instance.get("haystack_sessions") or [])
    log("ingest", f"{qid} START mode={mode} window={config_kwargs.get('num_ctx')} "
                  f"sessions={n_sessions} dataset_turns={n_dataset_turns}")
    out_root = Path(out_dir).resolve()
    home_dir = out_root / "agent_homes" / qid
    workspace_dir = home_dir / "workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    config_kwargs["home"] = str(home_dir)

    started = time.monotonic()
    prev_cwd = os.getcwd()
    os.chdir(workspace_dir)
    session_dir: Optional[Path] = None
    try:
        agent = IntelligentAgent(make_config(**config_kwargs))
        session_dir = Path(agent.store.dir).resolve()
        _install_llm_http_logging(agent, qid)
        limits = agent.ctx.limits()
        log("config", f"{qid} window={agent.cfg.num_ctx} predict={agent.cfg.num_predict} "
                      f"tools={agent.ctx.tools_tokens} usable={limits.prompt_limit} "
                      f"trigger={limits.trigger} keep={limits.keep} "
                      f"summary_cap={agent.cfg.max_summary_chars} "
                      f"episodic_cap={getattr(agent.cfg, 'max_episodic_chars', 'n/a')}")
        turns = build_replay(instance, mode=mode)
        log("ingest", f"{qid} built {len(turns)} replay turns; feeding them in")
        for index, turn in enumerate(turns, start=1):
            if mode == "live":
                # The agent replies to each user turn itself; its own replies stay
                # in context, which is a second (more expensive) stress mode.
                if turn["role"] == "user":
                    reply = agent.process_query(turn["content"])
                    if any(reply.startswith(marker) for marker in INFRA_MARKERS):
                        log("ERROR", f"{qid} turn {index} model failure: {preview(reply, 240)}")
            else:
                agent.ctx.add({"role": turn["role"], "content": turn["content"]})
                agent.ctx.maintain()

            if log_every and index % log_every == 0:
                totals = agent.ctx.telemetry.totals
                log("ingest", f"{qid} {index}/{len(turns)} turns | "
                              f"compress={totals.get('compress_passes')} "
                              f"mask={totals.get('mask_passes')} "
                              f"emergency={totals.get('emergency_passes')} | "
                              f"view={agent.ctx.view_tokens()} | "
                              f"elapsed={time.monotonic() - started:.1f}s")

        question = build_question(instance)
        log("ask", f"{qid} asking: {preview(question, 140)}")
        answer = agent.process_query(question)
        if any(answer.startswith(marker) for marker in INFRA_MARKERS):
            log("ERROR", f"{qid} question call failed: {preview(answer, 300)}")
        else:
            log("answer", f"{qid} {preview(answer, 220)}")
        totals = agent.ctx.telemetry.totals
        log("done", f"{qid} compress={totals.get('compress_passes')} "
                    f"mask={totals.get('mask_passes')} emergency={totals.get('emergency_passes')} "
                    f"summary={len(agent.state.summary)}c "
                    f"episodic={len(getattr(agent.state, 'episodic', []) or [])} "
                    f"messages={len(agent.ctx.history)} duration={time.monotonic() - started:.1f}s")
    finally:
        os.chdir(prev_cwd)
    duration = round(time.monotonic() - started, 2)

    telemetry = agent.ctx.telemetry
    totals = dict(telemetry.totals or {})
    totals.pop("last", None)  # MaintainPass object; kept in the pass log instead
    limits = agent.ctx.limits()
    state = agent.state

    record: Dict[str, Any] = {
        "question_id": qid,
        "question_type": question_type(instance),
        "abstention": is_abstention(instance),
        "mode": mode,
        "window": agent.cfg.num_ctx,
        "replay_turns": len(turns),
        "answer": answer,
        "reference_answer": _jsonable(instance.get("answer")),
        "question": instance.get("question"),
        "question_date": instance.get("question_date"),
        "infra": any(answer.startswith(marker) for marker in INFRA_MARKERS),
        "duration_s": duration,
        "tokens": {
            "num_ctx": agent.cfg.num_ctx,
            "num_predict": agent.cfg.num_predict,
            "tools": agent.ctx.tools_tokens,
            "prompt_limit": limits.prompt_limit,
            "trigger": limits.trigger,
            "clear_target": limits.clear_target,
            "keep": limits.keep,
            "actual_prompt_tokens": agent.ctx.actual_prompt_tokens,
            "view_after": agent.ctx.view_tokens(),
        },
        "messages_in_context": len(agent.ctx.history),
        "context_telemetry": _jsonable(totals),
        "context_passes": [
            _jsonable(pass_.to_dict()) for pass_ in telemetry.passes
        ],
        "summary": state.summary,
        "episodic": _jsonable(state.episodic),
        "archive_index": _jsonable(getattr(state, "archive_index", [])),
        "archived_turns": state.archived_turns,
        "notes": _jsonable(state.notes),
        "saved": _jsonable(state.saved),
        "evidence_turns": len(evidence_turns(instance)),
        "history_sessions": len(instance.get("haystack_sessions") or []),
        "history_characters": sum(
            len(turn.get("content") or "")
            for session in instance.get("haystack_sessions") or []
            for turn in session
        ),
    }

    # Archive raw evidence (agent.store.dir is already resolved from out_root).
    case_dir = out_root / qid
    case_dir.mkdir(parents=True, exist_ok=True)
    store_dir = session_dir or Path(agent.store.dir).resolve()
    for name in ("transcript.jsonl", "episodic_archive.jsonl", "context_events.jsonl"):
        source = store_dir / name
        if source.is_file():
            shutil.copy2(source, case_dir / name)

    (case_dir / "run.json").write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return record
