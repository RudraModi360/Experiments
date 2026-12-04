"""Replay a LongMemEval instance through the real `IntelligentAgent`.

The point is to exercise the production context pipeline: every injected turn is
followed by ``ctx.maintain()``, so compaction, masking and emergency truncation
fire at exactly the thresholds the live agent uses. The question is only asked
after the whole history; the agent never sees it during ingestion.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional

from context_agent.agent import IntelligentAgent
from context_agent.config import Config

from .dataset import build_question, build_replay, evidence_turns, is_abstention, question_type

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
                api_key: Optional[str] = None, num_predict: Optional[int] = None) -> Config:
    kwargs: Dict[str, Any] = {
        "num_ctx": num_ctx,
        "home": home,
        "verbose": False,
        "show_tools": False,
        "show_context": False,
        "max_steps_per_turn": 3,  # a QA answer should not need a tool loop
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


def run_instance(instance: dict, *, out_dir: str, mode: str = "replay",
                 config_kwargs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ingest one instance and answer its question. Returns a JSON-ready record."""
    qid = str(instance["question_id"])
    config_kwargs = dict(config_kwargs or {})
    config_kwargs["home"] = str(Path(out_dir) / "agent_homes" / qid)
    Path(config_kwargs["home"]).mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    agent = IntelligentAgent(make_config(**config_kwargs))
    turns = build_replay(instance, mode=mode)
    for turn in turns:
        if mode == "live":
            # The agent replies to each user turn itself; its own replies stay
            # in context, which is a second (more expensive) stress mode.
            if turn["role"] == "user":
                agent.process_query(turn["content"])
        else:
            agent.ctx.add({"role": turn["role"], "content": turn["content"]})
            agent.ctx.maintain()

    answer = agent.process_query(build_question(instance))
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

    # Archive the raw evidence before the temp agent home disappears.
    case_dir = Path(out_dir) / qid
    case_dir.mkdir(parents=True, exist_ok=True)
    session_dir = Path(agent.store.dir)
    for name in ("transcript.jsonl", "context_events.jsonl"):
        source = session_dir / name
        if source.is_file():
            shutil.copy2(source, case_dir / name)

    (case_dir / "run.json").write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return record
