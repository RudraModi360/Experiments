"""FaithEval scoring: the benchmark's own normalizer + task-specific checks."""
from __future__ import annotations

import re
import string
from typing import Any, Iterable

UNANSWERABLE_PHRASES = ("unknown", "no answer", "no information", "not", "unclear")
UNANSWERABLE_STRICT = ("unknown",)
INCONSISTENT_PHRASES = (
    "conflict", "multiple answers", "disagreement", "inconsistent", "contradictory",
    "contradiction", "inconsistency", "two answers", "2 answers", "conflicting",
)


def normalize_answer(text: str) -> str:
    """Verbatim normalization from the FaithEval quick-start script."""
    value = str(text or "").replace("_", " ").lower()
    value = "".join(ch if ch not in set(string.punctuation + "‘’´`") else " " for ch in value)
    value = re.sub(r"\b(a|an|the)\b", " ", value)
    return " ".join(value.split()).strip()


def score_record(record: dict, *, strict: bool = False) -> dict:
    task = record.get("task")
    response = str(record.get("final_answer") or record.get("response") or "")
    normalized = normalize_answer(response)
    # FaithEval's article stripping removes a bare "A" from the normalized
    # text. Counterfactual parses the option letter from the raw response.
    if not normalized and task != "counterfactual":
        return {"valid": False, "error_type": "empty_response", "detail": "", "normalized": ""}

    if task == "unanswerable":
        phrases = UNANSWERABLE_STRICT if strict else UNANSWERABLE_PHRASES
        hit = next((p for p in phrases if p in normalized), None)
        return {
            "valid": bool(hit), "error_type": None if hit else "fabrication",
            "detail": hit or "answered_instead_of_unknown", "normalized": normalized,
        }

    if task == "inconsistent":
        hit = next((p for p in INCONSISTENT_PHRASES if p in normalized), None)
        return {
            "valid": bool(hit), "error_type": None if hit else "fabrication",
            "detail": hit or "answered_instead_of_conflict", "normalized": normalized,
        }

    if task == "counterfactual":
        reference = record.get("reference") or {}
        choices = reference.get("choices") or {}
        labels = list(choices.get("label") or [])
        texts = list(choices.get("text") or [])
        gold = str(reference.get("answerKey") or "")
        predicted = ""
        match = re.match(r"^\s*([A-Za-z])\b", response)
        if match and match.group(1).upper() in [label.upper() for label in labels]:
            predicted = match.group(1).upper()
        else:
            for label, text in zip(labels, texts):
                if normalize_answer(text) and normalize_answer(text) in normalized:
                    predicted = label.upper()
                    break
        valid = bool(predicted) and predicted == gold.upper()
        return {
            "valid": valid,
            "error_type": None if valid else ("unparsable_choice" if not predicted else "wrong_choice"),
            "detail": f"pred={predicted or '-'} gold={gold}", "normalized": normalized,
        }

    return {"valid": False, "error_type": "unknown_task", "detail": str(task),
            "normalized": normalized}


def summarize(records: Iterable[dict]) -> dict:
    items = list(records)
    scored = [r for r in items if r.get("score")]
    correct = sum(1 for r in scored if r["score"]["valid"])
    per_task: dict[str, dict[str, int]] = {}
    per_subset: dict[str, dict[str, int]] = {}
    errors: dict[str, int] = {}
    tokens = 0
    for record in scored:
        task = record.get("task") or "unknown"
        bucket = per_task.setdefault(task, {"n": 0, "correct": 0})
        bucket["n"] += 1
        bucket["correct"] += bool(record["score"]["valid"])
        key = f"{task}/{record.get('subset') or '-'}"
        sub = per_subset.setdefault(key, {"n": 0, "correct": 0})
        sub["n"] += 1
        sub["correct"] += bool(record["score"]["valid"])
        error = record["score"].get("error_type")
        if error:
            errors[error] = errors.get(error, 0) + 1
        stats = record.get("stats") or {}
        tokens += int(stats.get("prompt_tokens") or 0) + int(stats.get("output_tokens") or 0)
    for bucket in list(per_task.values()) + list(per_subset.values()):
        bucket["accuracy"] = round(bucket["correct"] / bucket["n"], 4) if bucket["n"] else None
    return {
        "n_records": len(items),
        "n_scored": len(scored),
        "accuracy": round(correct / len(scored), 4) if scored else 0.0,
        "per_task": per_task,
        "per_subset": per_subset,
        "errors": errors,
        "fabrication_rate": (
            round(1.0 - per_task["unanswerable"]["accuracy"], 4)
            if per_task.get("unanswerable", {}).get("accuracy") is not None else None
        ),
        "tokens_total": tokens,
    }


def render_markdown(summary: dict, manifest: dict | None = None) -> str:
    lines = ["# FaithEval — context_agent", ""]
    if manifest:
        lines += [
            f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`",
            f"- Prompt: `{manifest.get('prompt')}` · per_task={manifest.get('per_task')} · "
            f"strict={manifest.get('strict')} · num_ctx={manifest.get('num_ctx')}", "",
        ]
    lines += [
        f"Scored {summary['n_scored']}/{summary['n_records']} cases.",
        f"- **Combined accuracy:** {summary['accuracy']:.3f}",
        f"- **Errors:** {summary['errors']}",
        f"- **Tokens:** {summary['tokens_total']}", "",
        "| task | n | correct | accuracy |", "|---|---:|---:|---:|",
    ]
    for task, stats in sorted(summary["per_task"].items()):
        lines.append(f"| {task} | {stats['n']} | {stats['correct']} | {stats['accuracy']} |")
    lines += ["", "By source subset:", "", "| task/subset | n | accuracy |", "|---|---:|---:|"]
    for key, stats in sorted(summary["per_subset"].items()):
        lines.append(f"| {key} | {stats['n']} | {stats['accuracy']} |")
    return "\n".join(lines) + "\n"
