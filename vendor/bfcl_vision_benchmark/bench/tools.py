"""Expose BFCL function docs as stub agent tools (no real execution)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Tuple

from context_agent.tools.result import ToolResult

_TYPE_MAP = {
    "dict": "object",
    "list": "array",
    "tuple": "array",
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "any": None,
}


def sanitize_name(name: str) -> str:
    """Map BFCL names like ``math.factorial`` to tool-safe ``math_factorial``."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(name)).strip("_") or "tool"


_STANDARD_TYPES = {"string", "integer", "number", "boolean", "object", "array"}


def _clean_prop(prop: dict) -> dict:
    prop = dict(prop or {})
    raw_type = prop.get("type")
    if isinstance(raw_type, list):  # BFCL sometimes lists alternative types
        raw_type = raw_type[0] if raw_type else None
    lowered = str(raw_type).lower() if raw_type else None
    if lowered in _TYPE_MAP:
        mapped = _TYPE_MAP[lowered]
        if mapped:
            prop["type"] = mapped
        elif "type" in prop:
            prop.pop("type", None)
    elif lowered in _STANDARD_TYPES:
        prop["type"] = lowered
    elif "type" in prop:
        prop.pop("type", None)
    if isinstance(prop.get("properties"), dict):
        prop["properties"] = {k: _clean_prop(v) for k, v in prop["properties"].items()
                              if isinstance(v, dict)}
    if isinstance(prop.get("items"), dict):
        prop["items"] = _clean_prop(prop["items"])
    return prop


def function_parameters(doc: dict) -> dict:
    params = doc.get("parameters") or {}
    if not isinstance(params, dict) or "properties" not in params:
        # Some BFCL docs give the properties mapping directly.
        props = params if isinstance(params, dict) else {}
        return {"type": "object",
                "properties": {k: _clean_prop(v) for k, v in props.items() if isinstance(v, dict)},
                "required": []}
    properties = {k: _clean_prop(v) for k, v in (params.get("properties") or {}).items()
                  if isinstance(v, dict)}
    required = [r for r in (params.get("required") or []) if r in properties]
    return {"type": "object", "properties": properties, "required": required}


VIEW_IMAGE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "view_image",
        "description": (
            "Show an image file to yourself inline (PNG/JPG/WebP/GIF/BMP). Use for "
            "screenshots, charts, diagrams and photos — read_file cannot read images. "
            "detail='high' preserves dense text/detail at higher token cost; pass "
            "x/y/w/h (pixels) to view a native-resolution crop of a dense image."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "detail": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "w": {"type": "integer"},
                "h": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
}

VISION_TOOLS = ["view_image"]


def build_tools(case, vision: bool = False) -> Tuple[List[dict], Dict[str, dict], Dict[str, Callable], Dict[str, str]]:
    """Return schemas, params, handlers and {sanitized_name: original_name}.

    With ``vision=True`` the agent's real ``view_image`` tool is also registered
    (schema/description copied from ``context_agent/tools/specs.py``); its handler
    only records the call — BFCL cases carry no images, so any call is a false
    vision trigger by construction.
    """
    schemas: List[dict] = []
    params: Dict[str, dict] = {}
    handlers: Dict[str, Callable] = {}
    name_map: Dict[str, str] = {}
    for doc in case.functions:
        original = str(doc.get("name") or "")
        if not original:
            continue
        name = sanitize_name(original)
        name_map[name] = original
        parameters = function_parameters(doc)
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": str(doc.get("description") or original),
                "parameters": parameters,
            },
        })
        params[name] = parameters

        def make_handler(original_name: str) -> Callable:
            def handler(**kwargs: Any) -> ToolResult:
                return ToolResult(
                    f"[BFCL stub] {original_name} received "
                    f"{json.dumps(kwargs, ensure_ascii=False, default=str)}. No real execution.",
                    ok=True,
                    meta={"bfcl_stub": True},
                )
            return handler

        handlers[name] = make_handler(original)
    if vision:
        schemas.append(VIEW_IMAGE_SCHEMA)
        params["view_image"] = VIEW_IMAGE_SCHEMA["function"]["parameters"]

        def _view_image_handler(**kwargs: Any) -> ToolResult:
            return ToolResult(
                "[vision tool] view_image call recorded by the BFCL harness "
                f"({json.dumps(kwargs, ensure_ascii=False, default=str)}). "
                "No image is available in this task; answer from the request text.",
                ok=True,
                meta={"vision": True},
            )

        handlers["view_image"] = _view_image_handler
    return schemas, params, handlers, name_map
