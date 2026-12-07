"""Report what the agent remembered, not just whether it answered.

Scores follow `src/evaluation/print_qa_metrics.py:17-32`; the extra diagnostics
(compaction alignment, stale-update rate, evidence-token survival) use the
labels LongMemEval ships with ``has_answer`` / ``answer_session_ids``.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

TYPE_ORDER = [
    "single-session-user", "single-session-assistant", "single-session-preference",
    "multi-session", "temporal-reasoning", "knowledge-update",
]

NUMBER_RE = re.compile(r"\b\d+(?::\d+)?(?:\.\d+)?\b")


def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return round(sum(values) / len(values), 4) if values else 0.0


def score_run(rows: List[Dict[str, Any]], reference: Dict[str, Dict[str, Any]],
              oracle_rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Per-type accuracy, abstention accuracy, and the S-vs-oracle drift gap."""
    labels = defaultdict(list)
    abstention = []
    for row in rows:
        if row.get("label") is None or row.get("infra"):
            continue
        typ = str(row.get("question_type") or reference.get(row["question_id"], {}).get("question_type"))
        labels[typ].append(1 if row["label"] else 0)
        if row.get("abstention") or str(row["question_id"]).endswith("_abs"):
            abstention.append(1 if row["label"] else 0)

    by_type = {typ: {"n": len(labels[typ]), "accuracy": _mean(labels[typ])} for typ in TYPE_ORDER if labels[typ]}
    oracle_by_type: Dict[str, Dict[str, float]] = {}
    if oracle_rows:
        oracle_labels = defaultdict(list)
        for row in oracle_rows:
            if row.get("label") is None or row.get("infra"):
                continue
            typ = str(row.get("question_type") or reference.get(row["question_id"], {}).get("question_type"))
            oracle_labels[typ].append(1 if row["label"] else 0)
        oracle_by_type = {typ: _mean(oracle_labels[typ]) for typ in labels}
        for typ, entry in by_type.items():
            entry["oracle_accuracy"] = oracle_by_type.get(typ)
            entry["drift_cost"] = (
                round(oracle_by_type[typ] - entry["accuracy"], 4) if typ in oracle_by_type else None
            )

    all_values = [value for values in labels.values() for value in values]
    return {
        "by_type": by_type,
        "task_averaged_accuracy": _mean([entry["accuracy"] for entry in by_type.values()]),
        "overall_accuracy": _mean(all_values),
        "abstention_accuracy": _mean(abstention),
        "abstention_n": len(abstention),
        "scored": len(all_values),
        "total": len(rows),
    }


def compaction_report(rows: List[Dict[str, Any]], session_counts: Dict[str, int]) -> Dict[str, Any]:
    """Did the run actually cross the compaction regime it was meant to test?"""
    out = []
    for row in rows:
        totals = row.get("context_telemetry") or {}
        passes = row.get("context_passes") or []
        compress = [p for p in passes if any(a.get("kind") == "compress" for a in p.get("actions", []))]
        mask = [p for p in passes if any(a.get("kind") == "mask" for a in p.get("actions", []))]
        emergency = [p for p in passes if any(a.get("kind") == "emergency" for a in p.get("actions", []))]
        out.append({
            "question_id": row["question_id"],
            "window": row.get("window"),
            "sessions": session_counts.get(row["question_id"]),
            "history_characters": row.get("history_characters"),
            "passes": totals.get("passes"),
            "compress_passes": totals.get("compress_passes", len(compress)),
            "mask_passes": totals.get("mask_passes", len(mask)),
            "emergency_passes": totals.get("emergency_passes", len(emergency)),
            "folded_messages": totals.get("folded_messages"),
            "summary_chars": len(row.get("summary") or ""),
            "answer_correct": row.get("label"),
        })
    return {"per_instance": out,
            "compress_total": sum(item["compress_passes"] or 0 for item in out),
            "emergency_total": sum(item["emergency_passes"] or 0 for item in out)}


def _tokens(text: str) -> set:
    return set(NUMBER_RE.findall(text or ""))


def _memory_text(row: Dict[str, Any]) -> str:
    parts = [str(row.get("summary") or "")]
    for entry in row.get("episodic") or []:
        if isinstance(entry, dict) and entry.get("text"):
            parts.append(str(entry["text"]))
    return "\n".join(p for p in parts if p)


def stale_update_report(rows: List[Dict[str, Any]], instances: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """For knowledge updates: did the answer use the old or the new value?

    ``answer_session_ids`` is ordered [old, new] in the released data. We take
    each evidence turn's explicit numbers and ask whether they are in the final
    answer. This is a heuristic diagnostic, not a replacement for the judge.
    """
    out = []
    for row in rows:
        if row.get("question_type") != "knowledge-update":
            continue
        instance = instances.get(row["question_id"], {})
        ids = list(instance.get("answer_session_ids") or [])
        sessions = {sid: sess for sid, sess in zip(instance.get("haystack_session_ids") or [],
                                                   instance.get("haystack_sessions") or [])}
        old_tokens, new_tokens = set(), set()
        if ids:
            old_tokens = _tokens(" ".join(
                str(t.get("content") or "") for t in sessions.get(ids[0], []) if t.get("has_answer")
            ))
        if len(ids) > 1:
            new_tokens = _tokens(" ".join(
                str(t.get("content") or "") for t in sessions.get(ids[-1], []) if t.get("has_answer")
            ))
        answer_tokens = _tokens(str(row.get("answer") or ""))
        summary_tokens = _tokens(_memory_text(row))
        out.append({
            "question_id": row["question_id"],
            "label": row.get("label"),
            "old_numbers": sorted(old_tokens),
            "new_numbers": sorted(new_tokens),
            "answer_old_only": bool(answer_tokens & (old_tokens - new_tokens)),
            "answer_new_present": bool(answer_tokens & new_tokens),
            "summary_old_present": bool(summary_tokens & old_tokens),
            "summary_new_present": bool(summary_tokens & new_tokens),
        })
    stale = sum(1 for item in out if item["answer_old_only"] and not item["answer_new_present"])
    return {"per_instance": out, "stale_answers": stale, "n": len(out)}


def evidence_survival(rows: List[Dict[str, Any]], instances: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Fraction of evidence-turn numbers still present in the final summary."""
    out = []
    for row in rows:
        instance = instances.get(row["question_id"], {})
        evidence = set(instance.get("answer_session_ids") or [])
        tokens = set()
        for sid, session in zip(instance.get("haystack_session_ids") or [],
                                instance.get("haystack_sessions") or []):
            if sid not in evidence:
                continue
            for turn in session:
                if turn.get("has_answer"):
                    tokens |= _tokens(str(turn.get("content") or ""))
        if not tokens:
            continue
        summary_tokens = _tokens(_memory_text(row))
        kept = tokens & summary_tokens
        out.append({"question_id": row["question_id"], "evidence_tokens": len(tokens),
                    "in_summary": len(kept), "ratio": round(len(kept) / len(tokens), 4)})
    return {"per_instance": out, "mean_ratio": _mean([item["ratio"] for item in out])}


def write_report(out_dir: str, rows: List[Dict[str, Any]], instances: Dict[str, Dict[str, Any]],
                 oracle_rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    scores = score_run(rows, instances, oracle_rows)
    session_counts = {qid: len(instance.get("haystack_sessions") or []) for qid, instance in instances.items()}
    report = {
        "scores": scores,
        "compaction": compaction_report(rows, session_counts),
        "stale_updates": stale_update_report(rows, instances),
        "evidence_survival": evidence_survival(rows, instances),
    }
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    (Path(out_dir) / "scores.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report
