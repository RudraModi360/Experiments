"""Score the run: V2's ability breakdown plus this agent's own diagnostics.

Two layers:

- **Benchmark scores** — ``aggregate_metrics.json`` in V2's shape: accuracy per
  memory ability, and for each ability the split between answered-wrong and
  answered-``UNKNOWN``. That split is the state-awareness signal: an agent that
  knows the limits of its memory is not the same as one that guesses.
- **Agent diagnostics** — compaction passes, final summary/episodic/notes size,
  and how hard the agent reached for its memory (``search_history`` /
  ``read_history`` calls, notes written) while answering.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .dataset import ABSTENTION_CATEGORIES, CATEGORIES
from .evaluators import eval_name, needs_judge, score_deterministic
from .judge import LLMJudge


def _mean(values: Iterable[float]) -> Optional[float]:
    values = list(values)
    return round(sum(values) / len(values), 4) if values else None


def _breakdown(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(records)
    if n == 0:
        return {"count": 0, "pct_correct": None, "pct_answered_wrong": None,
                "pct_unknown": None}
    correct = [r for r in records if r.get("score_bool") and not r.get("is_unknown")]
    unknown = [r for r in records if r.get("is_unknown")]
    wrong = [r for r in records if not r.get("score_bool") and not r.get("is_unknown")]
    return {
        "count": n,
        "pct_correct": round(len(correct) / n, 4),
        "pct_answered_wrong": round(len(wrong) / n, 4),
        "pct_unknown": round(len(unknown) / n, 4),
        "n_correct": len(correct), "n_wrong": len(wrong), "n_unknown": len(unknown),
    }


def score_records(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """V2's ``aggregate_metrics`` over already-scored records.

    Unscored records (infra failure, empty answer, judge disabled or failed) are
    excluded from every average instead of being counted as wrong — a missing
    verdict must not read as a wrong answer.
    """
    scored = [r for r in records if r.get("scored") and r.get("score") is not None]
    unscored = [r for r in records if not (r.get("scored") and r.get("score") is not None)]
    non_abs = [r for r in scored if not r.get("is_abstention")]
    abst = [r for r in scored if r.get("is_abstention")]
    out: Dict[str, Any] = {
        "overall": {
            "overall_full_set": _mean([float(r.get("score") or 0.0) for r in scored]),
            "overall_non_abstention_only": _mean([float(r.get("score") or 0.0) for r in non_abs]),
            "overall_abstention_only": _mean([float(r.get("score") or 0.0) for r in abst]),
            "count_all_questions": len(scored),
            "count_non_abstention": len(non_abs),
            "count_abstention": len(abst),
            "count_unscored": len(unscored),
        },
        "non_abstention_by_category": {
            cat: _breakdown([r for r in non_abs if r.get("category") == cat])
            for cat in CATEGORIES
        },
        "abstention_by_category": {
            cat: _breakdown([r for r in abst if r.get("category") == cat])
            for cat in ABSTENTION_CATEGORIES
        },
    }
    # Combined view: a static-abs question is still a question about static state.
    for cat in CATEGORIES:
        paired = [r for r in records if r.get("category") in (cat, f"{cat}-abs")]
        out.setdefault("combined_abstention_by_category", {})[cat] = _breakdown(paired)
    out["ability_accuracy"] = {
        cat: out["non_abstention_by_category"][cat]["pct_correct"] for cat in CATEGORIES
    }
    return out


def score_records_with_judge(records: List[Dict[str, Any]], judge: Optional[LLMJudge],
                             questions: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Attach ``score``/``score_bool``/``parsed``/``is_unknown``/``judge_reason``.

    Returns the judge's reason string as well as its verdict: for abstention
    questions the reason is the diagnosis, and it is the only part the score
    cannot tell you.
    """
    for record in records:
        qid = str(record.get("question_id"))
        question = questions.get(qid, record)
        spec = str(record.get("eval_function") or "")
        response = str(record.get("response_raw") or "")
        if record.get("infra") or not response.strip():
            record.update({"score": None, "score_bool": None, "parsed": None,
                           "is_unknown": False, "scored": False,
                           "skip_reason": "infra_failure" if record.get("infra") else "empty_answer"})
            continue
        if not needs_judge(spec):
            correct, parsed = score_deterministic(spec, response, question.get("answer"))
            record.update({
                "score": 1.0 if correct else 0.0, "score_bool": bool(correct),
                "parsed": parsed, "is_unknown": str(parsed or "").strip().lower() == "unknown",
                "judge": False, "scored": True,
            })
            continue
        if judge is None:
            record.update({"score": None, "score_bool": None, "parsed": None,
                           "is_unknown": False, "scored": False,
                           "skip_reason": "judge_disabled"})
            continue
        label = judge.grade(question.get("question"), question.get("answer"), response,
                            eval_name(spec), qid=qid)
        record.update({
            "score": None if label is None else float(label),
            "score_bool": label, "parsed": None, "is_unknown": False,
            "judge": True, "scored": label is not None,
            "judge_reason": judge.last_reason,
            "skip_reason": None if label is not None else "judge_failed",
        })
    return records


# --------------------------------------------------------------------- diagnostics
def agent_diagnostics(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the agent's memory module did, independent of right/wrong.

    ``retrieval`` (gold-token hit rate) is the attribution metric: it separates
    "the fact was never retrieved" from "it was retrieved and mis-used".
    """

    def _steps(r: Dict[str, Any]) -> int:
        return int((r.get("stats") or {}).get("steps") or 0)

    per_question = []
    for record in records:
        state = record.get("final_state") or {}
        calls = record.get("tool_calls") or {}
        telemetry = record.get("context_telemetry") or {}
        stats = record.get("stats") or {}
        retrieval = record.get("retrieval") or {}
        per_question.append({
            "question_id": record.get("question_id"),
            "category": record.get("category"),
            "score": record.get("score"),
            "is_unknown": record.get("is_unknown"),
            "judged": record.get("judge"),
            "judge_reason": record.get("judge_reason"),
            "seconds": record.get("seconds"),
            "steps": stats.get("steps"),
            "truncated": "Stopped early" in str(record.get("response_raw"))[-400:],
            "boxed": "boxed" in str(record.get("response_raw")).lower(),
            "boxed_repair": record.get("boxed_repair", False),
            "history_messages": state.get("history_messages"),
            "summary_chars": state.get("summary_chars"),
            "episodic_entries": state.get("episodic_entries"),
            "archive_index_rows": state.get("archive_index_rows"),
            "notes": state.get("notes"),
            "notes_chars": state.get("notes_chars"),
            "archived_turns": state.get("archived_turns"),
            "search_history_calls": calls.get("search_history", 0),
            "read_history_calls": calls.get("read_history", 0),
            "save_note_calls": calls.get("save_note", 0),
            "list_files_calls": calls.get("list_files", 0),
            "read_file_calls": calls.get("read_file", 0),
            "retrieval_calls": retrieval.get("calls"),
            "retrieval_chars": retrieval.get("chars"),
            "retrieval_turns": retrieval.get("distinct_turns_read"),
            "gold_hit": retrieval.get("gold_hit"),
            "gold_missing": retrieval.get("gold_missing"),
            "compress_passes": telemetry.get("compress_passes", 0),
            "mask_passes": telemetry.get("mask_passes", 0),
            "emergency_passes": telemetry.get("emergency_passes", 0),
            "prompt_tokens": stats.get("prompt_tokens"),
            "output_tokens": stats.get("output_tokens"),
        })

    retrieval = defaultdict(list)
    hits = defaultdict(list)
    for record in records:
        calls = record.get("tool_calls") or {}
        audit = record.get("retrieval") or {}
        retrieval[record.get("category")].append(
            calls.get("search_history", 0) + calls.get("read_history", 0))
        if audit.get("gold_hit") is not None:
            hits[record.get("category")].append(audit["gold_hit"])

    return {
        "per_question": per_question,
        "avg_seconds": _mean([float(r.get("seconds") or 0) for r in records]),
        "avg_steps": _mean([_steps(r) for r in records]),
        "avg_summary_chars": _mean([len(str(r.get("summary") or "")) for r in records]),
        "avg_notes": _mean([int((r.get("final_state") or {}).get("notes") or 0) for r in records]),
        "avg_episodic_entries": _mean(
            [int((r.get("final_state") or {}).get("episodic_entries") or 0) for r in records]),
        "avg_archive_index_rows": _mean(
            [int((r.get("final_state") or {}).get("archive_index_rows") or 0) for r in records]),
        "avg_history_messages": _mean(
            [int((r.get("final_state") or {}).get("history_messages") or 0) for r in records]),
        "avg_prompt_tokens": _mean(
            [int((r.get("stats") or {}).get("prompt_tokens") or 0) for r in records]),
        # ---- retrieval attribution -------------------------------------------------
        "total_retrieval_calls": sum(sum(v) for v in retrieval.values()),
        "avg_retrieval_calls": _mean(
            [int((r.get("retrieval") or {}).get("calls") or 0) for r in records]),
        "avg_retrieval_chars": _mean(
            [int((r.get("retrieval") or {}).get("chars") or 0) for r in records]),
        "avg_retrieval_turns": _mean(
            [int((r.get("retrieval") or {}).get("distinct_turns_read") or 0) for r in records]),
        "avg_gold_hit": _mean([float((r.get("retrieval") or {}).get("gold_hit") or 0.0)
                               for r in records if (r.get("retrieval") or {}).get("gold_hit") is not None]),
        "gold_hit_by_category": {k: _mean(v) for k, v in hits.items()},
        "retrieval_calls_by_category": {k: _mean(v) for k, v in retrieval.items()},
        "questions_with_zero_retrieval": sum(
            1 for r in records
            if not ((r.get("tool_calls") or {}).get("search_history", 0)
                    or (r.get("tool_calls") or {}).get("read_history", 0))),
        "questions_hit_step_cap": sum(
            1 for r in records if "Stopped early" in str(r.get("response_raw"))[-400:]),
        "questions_without_boxed_answer": sum(
            1 for r in records if "boxed" not in str(r.get("response_raw")).lower()),
        "questions_repaired_to_boxed": sum(1 for r in records if r.get("boxed_repair")),
        "workspace_noise_calls": sum(
            (r.get("tool_calls") or {}).get("list_files", 0)
            + (r.get("tool_calls") or {}).get("read_file", 0) for r in records),
        "infra_failures": sum(1 for r in records if r.get("infra")),
        "scored": sum(1 for r in records if r.get("scored")),
    }


def write_report(out_dir: str, records: List[Dict[str, Any]], *, ingest: Dict[str, Any],
                 config: Dict[str, Any]) -> Dict[str, Any]:
    scores = score_records(records)
    report = {
        "config": config,
        "scores": scores,
        "ingest": {k: ingest.get(k) for k in (
            "domain", "tier", "trajectories", "states_ingested", "characters_ingested",
            "render_mode", "state_max_chars", "note_digest_every", "digest_max_steps",
            "digest_turns", "degraded_digests", "seconds", "final_state",
            "context_telemetry", "reused_without_report")},
        "agent": agent_diagnostics(records),
        "answered_unknown": [r.get("question_id") for r in records if r.get("is_unknown")],
        "infra_failures": [r.get("question_id") for r in records if r.get("infra")],
        "unscored": [r.get("question_id") for r in records if not r.get("scored")],
    }
    path = Path(out_dir)
    path.mkdir(parents=True, exist_ok=True)
    (path / "scores.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (path / "per_question.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    return report


def print_summary(report: Dict[str, Any]) -> None:
    scores = report["scores"]
    overall = scores["overall"]
    agent = report["agent"]
    ingest = report["ingest"]

    print("\nLongMemEval-V2 memory probe")
    print(f"  overall {overall['overall_full_set']} "
          f"(n={overall['count_all_questions']}, "
          f"non-abs {overall['overall_non_abstention_only']}, "
          f"abs {overall['overall_abstention_only']})")
    for cat, entry in scores["non_abstention_by_category"].items():
        if not entry["count"]:
            continue
        print(f"  {cat:10} correct={entry['pct_correct']} wrong={entry['pct_answered_wrong']} "
              f"unknown={entry['pct_unknown']} (n={entry['count']})")
    for cat, entry in scores["abstention_by_category"].items():
        if not entry["count"]:
            continue
        print(f"  {cat:12} correct={entry['pct_correct']} wrong={entry['pct_answered_wrong']} "
              f"unknown={entry['pct_unknown']} (n={entry['count']})")
    if overall.get("count_unscored"):
        print(f"  note: {overall['count_unscored']} question(s) unscored and excluded from "
              f"the averages")
    if report.get("unscored"):
        print(f"  unscored: {', '.join(str(q) for q in report['unscored'])}")
    if report.get("infra_failures"):
        print(f"  infra failures: {', '.join(str(q) for q in report['infra_failures'])}")

    print("  ---- ingest ----")
    print(f"  {ingest.get('trajectories')} trajectories / "
          f"{ingest.get('states_ingested')} states / "
          f"{ingest.get('characters_ingested')} chars in {ingest.get('seconds')}s | "
          f"render={ingest.get('render_mode')}/{ingest.get('state_max_chars')}c "
          f"digest_every={ingest.get('note_digest_every')}")
    final = ingest.get("final_state") or {}
    print(f"  durable memory: notes={final.get('notes')} ({final.get('notes_chars')}c) "
          f"summary={final.get('summary_chars')}c episodic={final.get('episodic_entries')} "
          f"archive_index={final.get('archive_index_rows')} "
          f"archived_turns={final.get('archived_turns')}")
    if ingest.get("degraded_digests"):
        print(f"  DIGESTS TRUNCATED: {len(ingest['degraded_digests'])} of "
              f"{ingest.get('digest_turns')} groups hit the step cap "
              f"(notes under-produced -> retrieval has nothing to find)")

    print("  ---- per question ----")
    print(f"  {agent['avg_seconds']}s avg | steps {agent['avg_steps']} | "
          f"retrieval {agent['avg_retrieval_calls']} calls / "
          f"{agent['avg_retrieval_chars']} chars / "
          f"{agent['avg_retrieval_turns']} turns read")
    print(f"  gold-token hit in retrieval: {agent['avg_gold_hit']} "
          f"(how much of the reference answer the agent ever saw)")
    print(f"  step-cap truncations: {agent['questions_hit_step_cap']} | "
          f"missing \\boxed{{}}: {agent['questions_without_boxed_answer']} | "
          f"recovered by final-answer pass: {agent['questions_repaired_to_boxed']} | "
          f"never searched memory: {agent['questions_with_zero_retrieval']}")
    print(f"  wasted on empty workspace (list_files+read_file): "
          f"{agent['workspace_noise_calls']} calls")
    print(f"  report: {report.get('config', {}).get('out_dir', '.')}/scores.json")