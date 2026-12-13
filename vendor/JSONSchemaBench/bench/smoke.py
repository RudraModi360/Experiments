"""Zero-cost scripted smoke test (no API calls)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from context_agent.llm.reply import LLMReply

from .cli import build_parser
from .dataset import load_cases
from .runner import parse_json_response, run_case
from .tools import TOOL_NAME, build_tool, clean_schema
from .validate import summarize, validate_instance

CHECKS: list[tuple[str, bool]] = []


def check(name: str, condition: bool) -> None:
    CHECKS.append((name, bool(condition)))


class ScriptedLLM:
    supports_streaming = False

    def __init__(self, *replies: LLMReply):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append({"messages": messages, "tools": tools})
        if not self.replies:
            raise RuntimeError("scripted replies exhausted")
        return self.replies.pop(0)


def _reply(text: str = "", *, calls: list | None = None) -> LLMReply:
    return LLMReply(
        {"role": "assistant", "content": text, "tool_calls": calls or []},
        prompt_tokens=100, output_tokens=50, finish_reason="stop",
    )


def _call(name: str, args: dict) -> dict:
    return {"function": {"name": name, "arguments": args}}


def run_smoke() -> int:
    CHECKS.clear()
    base = ["--provider", "nvidia", "--model", "smoke-model", "--max-steps", "1",
            "--prompt", "as-is", "--num-ctx", "32768", "--num-predict", "512", "--quiet"]
    tool_args = build_parser().parse_args(base + ["--mode", "tool"])
    text_args = build_parser().parse_args(base + ["--mode", "text"])

    cases = load_cases(("Github_trivial",))
    by_uid = {c.uid: c for c in cases}
    obj = by_uid["o2142"]
    boolean = by_uid["o63996"]

    home_root = Path("results/smoke-sessions")
    plans = [
        ("object valid", obj, tool_args,
         _reply(calls=[_call(TOOL_NAME, {"type": "Annotation"})]), True),
        ("object invalid", obj, tool_args,
         _reply(calls=[_call(TOOL_NAME, {"type": 7})]), False),
        ("wrapped boolean valid", boolean, tool_args,
         _reply(calls=[_call(TOOL_NAME, {"value": True})]), True),
        ("text mode valid", obj, text_args,
         _reply('```json\n{"type": "Annotation"}\n```'), True),
        ("text mode unparsable", obj, text_args,
         _reply("I cannot produce that."), False),
    ]
    records = []
    for label, case, args, reply, expected_valid in plans:
        llm = ScriptedLLM(reply)
        record = run_case(case, args, home_root / label.replace(" ", "-"), llm=llm)
        record["validation"] = validate_instance(case.schema, record.get("raw_instance"))
        records.append(record)
        check(f"{label}: expected validity", record["validation"]["valid"] == expected_valid)
        check(f"{label}: one LLM call", len(llm.calls) == 1)

    check("object invalid: required/type error",
          records[1]["validation"]["error_type"] in ("anyOf", "type", "required"))
    check("wrapped boolean: root unwrapped", records[2]["wrapped"] is True)
    check("text mode: parsed from fence", records[3]["raw_instance"] == {"type": "Annotation"})
    check("text mode: parse note on failure", bool(records[4]["parse_note"]))

    summary = summarize(records)
    check("summary: 5 records", summary["n_scored"] == 5)
    check("summary: 3 valid", summary["accuracy"] == 0.6)
    check("summary: parse failure counted", summary["parse_failure_rate"] > 0)

    schemas, params, handlers, wrapped = build_tool(obj)
    check("tool: object root not wrapped", wrapped is False)
    check("tool: registry in sync", len(schemas) == len(handlers) == len(params) == 1)
    check("tool: stub no execution", "[JSONSchemaBench stub]" in handlers[TOOL_NAME]().text)
    _, _, _, wrapped_bool = build_tool(boolean)
    check("tool: non-object root wrapped", wrapped_bool is True)
    cases_easy = load_cases(("Github_easy",))
    no_type = next(c for c in cases_easy if c.uid == "o90287")
    _, _, _, wrapped_no_type = build_tool(no_type)
    check("tool: properties-only schema not wrapped", wrapped_no_type is False)
    check("validator: properties-only object accepted",
          validate_instance(no_type.schema, {"interactionMode": "slider",
                                             "numberOfStops": 3})["valid"])
    cleaned = clean_schema(json.loads(boolean.schema_text))
    check("schema: $schema stripped", "$schema" not in cleaned)

    value, note = parse_json_response('Here: {"a": 1} thanks')
    check("parse: JSON extracted from prose", value == {"a": 1} and note == "extracted_from_prose")

    check("validator: valid boolean", validate_instance(boolean.schema, True)["valid"])
    check("validator: invalid boolean", not validate_instance(boolean.schema, "yes")["valid"])

    failed = [name for name, ok in CHECKS if not ok]
    for name, ok in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    shutil.rmtree(home_root, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run_smoke())
