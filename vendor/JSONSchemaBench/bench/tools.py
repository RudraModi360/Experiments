"""Expose a JSON Schema as one safe agent tool.

Object-root schemas become the tool's ``parameters``. Non-object roots are
wrapped as ``{"value": <instance>}`` so OpenAI-compatible tool calls remain
valid; the validator unwraps before checking.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Tuple

from context_agent.tools.result import ToolResult

TOOL_NAME = "emit_instance"


def clean_schema(schema: dict) -> dict:
    """Remove keywords most chat-completion tool APIs reject."""
    result = json.loads(json.dumps(schema))
    result.pop("$schema", None)
    result.pop("$id", None)
    result.pop("id", None)
    result.pop("default", None)
    return result


def build_tool(case) -> Tuple[List[dict], Dict[str, dict], Dict[str, Callable], bool]:
    """Return schemas, params, handlers and whether the root was wrapped."""
    wrapped = not case.is_object
    if wrapped:
        parameters = {
            "type": "object",
            "properties": {"value": clean_schema(case.schema)},
            "required": ["value"],
        }
    else:
        parameters = clean_schema(case.schema)
    parameters.setdefault("type", "object")
    parameters.setdefault("properties", {})
    parameters.setdefault("required", [])
    schema = {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": "Emit one JSON instance that satisfies the parameter schema.",
            "parameters": parameters,
        },
    }

    def handler(**kwargs: Any) -> ToolResult:
        return ToolResult(
            f"[JSONSchemaBench stub] received {json.dumps(kwargs, ensure_ascii=False, default=str)}. "
            "No real execution.",
            ok=True,
            meta={"jsonschemabench_stub": True},
        )

    return [schema], {TOOL_NAME: parameters}, {TOOL_NAME: handler}, wrapped
