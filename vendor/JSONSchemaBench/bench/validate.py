"""Validate generated instances against their original JSON Schema."""
from __future__ import annotations

import json
from typing import Any, Iterable

from jsonschema import FormatChecker
from jsonschema.validators import validator_for


def validate_instance(schema: dict, instance: Any, *, check_formats: bool = False) -> dict:
    if instance is None:
        return {"valid": False, "error_type": "no_instance", "error": "no JSON value extracted",
                "validator": None}
    try:
        cls = validator_for(schema)
        cls.check_schema(schema)
    except Exception as exc:
        return {"valid": False, "error_type": "schema_error", "error": str(exc)[:300],
                "validator": None}
    validator = cls(schema, format_checker=FormatChecker() if check_formats else None)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.path))
    if not errors:
        return {"valid": True, "error_type": None, "error": "", "validator": cls.__name__}
    error = errors[0]
    return {
        "valid": False,
        "error_type": error.validator or "validation_error",
        "error": f"{list(error.path)}: {error.message}"[:400],
        "validator": cls.__name__,
    }


def summarize(records: Iterable[dict]) -> dict:
    items = list(records)
    scored = [r for r in items if r.get("validation")]
    correct = sum(1 for r in scored if r["validation"]["valid"])
    by_config: dict[str, dict[str, int]] = {}
    by_error: dict[str, int] = {}
    tokens = 0
    for r in scored:
        bucket = by_config.setdefault(r.get("config") or "unknown", {"n": 0, "valid": 0})
        bucket["n"] += 1
        bucket["valid"] += bool(r["validation"]["valid"])
        if not r["validation"]["valid"]:
            by_error[r["validation"]["error_type"] or "unknown"] = \
                by_error.get(r["validation"]["error_type"] or "unknown", 0) + 1
        tokens += int((r.get("stats") or {}).get("prompt_tokens") or 0)
        tokens += int((r.get("stats") or {}).get("output_tokens") or 0)
    for bucket in by_config.values():
        bucket["accuracy"] = round(bucket["valid"] / bucket["n"], 4) if bucket["n"] else None
    return {
        "n_records": len(items),
        "n_scored": len(scored),
        "accuracy": round(correct / len(scored), 4) if scored else 0.0,
        "per_config": by_config,
        "errors": by_error,
        "parse_failure_rate": round(
            sum(1 for r in scored if r.get("parse_note")) / len(scored), 4) if scored else None,
        "unknown_tool_rate": round(
            sum(1 for r in scored if r.get("unknown_tools")) / len(scored), 4) if scored else None,
        "step_limit_rate": round(
            sum(1 for r in scored if r.get("step_limited")) / len(scored), 4) if scored else None,
        "tokens_total": tokens,
    }


def render_markdown(summary: dict, manifest: dict | None = None) -> str:
    lines = ["# JSONSchemaBench — context_agent", ""]
    if manifest:
        lines += [
            f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`",
            f"- Mode: `{manifest.get('mode')}` · prompt: `{manifest.get('prompt')}` · "
            f"max_steps={manifest.get('max_steps')} · num_ctx={manifest.get('num_ctx')}", "",
        ]
    lines += [
        f"Scored {summary['n_scored']}/{summary['n_records']} schemas.",
        f"- **Schema-valid rate:** {summary['accuracy']:.3f}",
        f"- **Parse failures:** {summary['parse_failure_rate']}",
        f"- **Unknown tool rate:** {summary['unknown_tool_rate']}",
        f"- **Step-limit rate:** {summary['step_limit_rate']}",
        f"- **Tokens:** {summary['tokens_total']}", "",
        "| config | n | valid | rate |", "|---|---:|---:|---:|",
    ]
    for config, stats in sorted(summary["per_config"].items()):
        lines.append(f"| {config} | {stats['n']} | {stats['valid']} | {stats['accuracy']} |")
    lines += ["", "Error types:", ""]
    for error, count in sorted(summary["errors"].items(), key=lambda x: -x[1]):
        lines.append(f"- {error}: {count}")
    return "\n".join(lines) + "\n"
