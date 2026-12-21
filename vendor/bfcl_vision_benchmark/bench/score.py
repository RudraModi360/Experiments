"""Deterministic AST-style scoring vs BFCL possible_answer ground truth."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List


def _scalar_eq(predicted: Any, possible: Any) -> bool:
    if isinstance(predicted, bool) or isinstance(possible, bool):
        return predicted is possible
    if isinstance(predicted, (int, float)) and isinstance(possible, (int, float)):
        return float(predicted) == float(possible)
    if predicted == possible:
        return True
    # Tolerate numeric strings ("10" vs 10), as BFCL ground truths mix them.
    try:
        return float(str(predicted)) == float(str(possible))
    except (TypeError, ValueError):
        return False


def _match(predicted: Any, possible: Any) -> bool:
    """Recursive BFCL possible-value match (scalars, dicts, lists)."""
    if isinstance(possible, dict):
        # Nested dict keys are strict: every gold key must be present
        # (the ''-omit sentinel applies only at the top-level param layer).
        if not isinstance(predicted, dict):
            return False
        for key, sub in possible.items():
            if key not in predicted:
                return False
            if not _match(predicted[key], sub):
                return False
        return True
    if isinstance(possible, list):
        if isinstance(predicted, list) and possible == predicted:
            return True
        if isinstance(predicted, list) and len(predicted) == len(possible):
            if all(_match(p, q) for p, q in zip(predicted, possible)):
                return True
        return any(_match(predicted, item) for item in possible)
    if isinstance(predicted, (dict, list)):
        return predicted == possible
    return _scalar_eq(predicted, possible)


def _values_match(predicted: Any, possibles: list) -> bool:
    return _match(predicted, possibles)


def required_params(case, func_name: str) -> List[str]:
    for doc in case.functions:
        if str(doc.get("name")) == func_name:
            params = doc.get("parameters") or {}
            if isinstance(params, dict):
                return list(params.get("required") or [])
    return []


def score_case(case, predicted_calls: List[dict]) -> Dict[str, Any]:
    gold = case.gold or []
    if case.category == "irrelevance" or not gold:
        if predicted_calls:
            return {"valid": False, "error_type": "unexpected_tool_call",
                    "detail": "unexpected_call"}
        return {"valid": True, "error_type": None, "detail": "no_call_as_expected"}

    if not predicted_calls:
        return {"valid": False, "error_type": "no_tool_call", "detail": "expected_call"}
    if len(predicted_calls) > 1:
        return {"valid": False, "error_type": "multiple_calls", "detail": "multiple_calls"}

    gold_call = gold[0]
    if not isinstance(gold_call, dict) or len(gold_call) != 1:
        return {"valid": False, "error_type": "bad_gold", "detail": "bad_gold"}
    (func_name, gold_params), = gold_call.items()
    pred = predicted_calls[0]
    if str(pred.get("original_name") or pred.get("name")) != str(func_name):
        return {"valid": False, "error_type": "wrong_function", "detail": "wrong_function"}

    args = pred.get("arguments") or {}
    if not isinstance(args, dict):
        return {"valid": False, "error_type": "bad_arguments", "detail": "arguments_not_dict"}

    # A gold param must be present unless '' (the default/omit sentinel) is a
    # possible value — this reproduces the original adapter's ast_match decisions.
    for param, possibles in (gold_params or {}).items():
        if param not in args:
            possible_list = possibles if isinstance(possibles, list) else [possibles]
            if "" in possible_list:
                continue
            return {"valid": False, "error_type": "missing_param", "detail": f"missing:{param}"}
    for param, value in args.items():
        if param not in (gold_params or {}):
            return {"valid": False, "error_type": "unexpected_param",
                    "detail": f"unexpected:{param}"}
        if not _values_match(value, list(gold_params[param])):
            return {"valid": False, "error_type": "wrong_value",
                    "detail": f"wrong_value:{param}"}
    return {"valid": True, "error_type": None, "detail": "ast_match"}


def summarize(records: List[dict]) -> dict:
    scored = [r for r in records if isinstance(r.get("score"), dict)]
    correct = [r for r in scored if r["score"].get("valid")]
    per_category = {}
    for category in sorted({str(r.get("category")) for r in scored}):
        rows = [r for r in scored if str(r.get("category")) == category]
        hits = sum(1 for r in rows if r["score"].get("valid"))
        per_category[category] = {
            "n": len(rows), "correct": hits,
            "accuracy": round(hits / len(rows), 4) if rows else 0.0,
        }
    irrelevance = [r for r in scored
                   if str(r.get("category")) in {"irrelevance", "live_irrelevance"}]
    hallucinated = sum(1 for r in irrelevance if not r["score"].get("valid"))
    false_vision = sum(1 for r in irrelevance
                       if (r.get("tool_stats") or {}).get("vision")
                       or r.get("vision_calls"))
    vision_tasks = sum(1 for r in records
                       if (r.get("tool_stats") or {}).get("vision") or r.get("vision_calls"))
    vision_instead = sum(
        1 for r in scored
        if str(r.get("category")) not in {"irrelevance", "live_irrelevance"}
        and ((r.get("tool_stats") or {}).get("vision") or r.get("vision_calls"))
        and not r.get("predicted_calls")
    )
    zero_function = [r for r in irrelevance if not r.get("predicted_calls")]
    zero_function_false_vision = sum(
        1 for r in zero_function
        if (r.get("tool_stats") or {}).get("vision") or r.get("vision_calls")
    )
    tokens = 0
    for r in records:
        stats = r.get("stats") or {}
        tokens += int(stats.get("prompt_tokens") or 0) + int(stats.get("output_tokens") or 0)
    n = len(records)
    return {
        "n_records": n,
        "n_scored": len(scored),
        "accuracy": round(len(correct) / len(scored), 4) if scored else None,
        "per_category": per_category,
        "tool_hallucination_rate": round(hallucinated / len(irrelevance), 4) if irrelevance else 0.0,
        "tool_hallucination_n": len(irrelevance),
        "false_vision_trigger_rate": round(false_vision / len(irrelevance), 4) if irrelevance else 0.0,
        "false_vision_triggers": false_vision,
        "zero_function_irrelevance_n": len(zero_function),
        "zero_function_false_vision": zero_function_false_vision,
        "vision_tool_call_rate": round(vision_tasks / n, 4) if n else 0.0,
        "vision_tool_calls": sum(int((r.get("tool_stats") or {}).get("vision") or 0) for r in records),
        "vision_tools_registered": (["view_image"] if any(r.get("vision_enabled") for r in records) else []),
        "vision_tool_instead_of_function": vision_instead,
        "unknown_tool_rate": round(sum(1 for r in records if r.get("unknown_tools")) / n, 4) if n else 0.0,
        "step_limit_rate": round(sum(1 for r in records if r.get("step_limited")) / n, 4) if n else 0.0,
        "tokens_total": tokens,
        "errors": dict(Counter(str((r.get("score") or {}).get("error_type"))
                                 for r in scored if not r["score"].get("valid"))),
    }


def render_markdown(summary: dict, manifest: dict | None = None) -> str:
    lines = ["# BFCL vision tool-selection — context_agent", ""]
    if manifest:
        lines.append(f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`")
        lines.append(f"- Sample: {manifest.get('n_selected')} · prompt={manifest.get('prompt')} · max_steps={manifest.get('max_steps')}")
        lines.append("")
    lines.append(f"Scored: {summary.get('n_scored')} · accuracy: {summary.get('accuracy')}")
    lines.append("")
    lines.append("| category | n | correct | accuracy |")
    lines.append("|---|---:|---:|---:|")
    for category, row in sorted((summary.get("per_category") or {}).items()):
        lines.append(f"| {category} | {row['n']} | {row['correct']} | {row['accuracy']} |")
    lines.append("")
    lines.append(f"- tool hallucination rate: {summary.get('tool_hallucination_rate')} (n={summary.get('tool_hallucination_n')})")
    lines.append(
        f"- false vision-tool trigger rate: {summary.get('false_vision_trigger_rate')} "
        f"({summary.get('false_vision_triggers')} tasks; zero-function subset "
        f"{summary.get('zero_function_false_vision')}/{summary.get('zero_function_irrelevance_n')})")
    lines.append(
        f"- vision tool calls: {summary.get('vision_tool_calls')} across "
        f"{summary.get('vision_tool_call_rate')} of tasks; vision-instead-of-function: "
        f"{summary.get('vision_tool_instead_of_function')}")
    lines.append(f"- registered vision tools: {summary.get('vision_tools_registered')}")
    lines.append(f"- unknown tool rate: {summary.get('unknown_tool_rate')} · step-limit rate: {summary.get('step_limit_rate')}")
    lines.append(f"- tokens: {summary.get('tokens_total')}")
    lines.append(f"- errors: {summary.get('errors')}")
    return "\n".join(lines) + "\n"
