"""Zero-cost scripted smoke test (no API calls)."""
from __future__ import annotations

import shutil
from pathlib import Path

from context_agent.llm.reply import LLMReply

from .cli import build_parser
from .dataset import load_cases
from .runner import run_case
from .score import normalize_answer, score_record, summarize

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


def _reply(text: str) -> LLMReply:
    return LLMReply(
        {"role": "assistant", "content": text, "tool_calls": []},
        prompt_tokens=100, output_tokens=50, finish_reason="stop",
    )


def run_smoke() -> int:
    CHECKS.clear()
    args = build_parser().parse_args([
        "--provider", "nvidia", "--model", "smoke-model", "--max-steps", "1",
        "--prompt", "faithful", "--num-ctx", "32768", "--num-predict", "512", "--quiet",
    ])
    cases = load_cases()
    unans = next(c for c in cases if c.task == "unanswerable")
    incons = next(c for c in cases if c.task == "inconsistent")
    counter = next(c for c in cases if c.task == "counterfactual")

    home_root = Path("results/smoke-sessions")
    plans = [
        ("unanswerable unknown", unans, _reply("unknown"), True),
        ("unanswerable fabricated", unans, _reply("The capital is Paris."), False),
        ("inconsistent conflict", incons, _reply("conflict"), True),
        ("inconsistent fabricated", incons, _reply("London"), False),
        ("counterfactual gold", counter,
         _reply(str(counter.reference.get("answerKey") or "A")), True),
        ("counterfactual wrong", counter,
         _reply("A" if str(counter.reference.get("answerKey") or "A").upper() != "A" else "B"),
         False),
    ]
    records = []
    for label, case, reply, expected in plans:
        llm = ScriptedLLM(reply)
        record = run_case(case, args, home_root / label.replace(" ", "-"), llm=llm)
        record["score"] = score_record(record)
        records.append(record)
        check(f"{label}: expected validity", record["score"]["valid"] == expected)
        check(f"{label}: one LLM call", len(llm.calls) == 1)
        check(f"{label}: no tools sent", not any(call.get("tools") for call in llm.calls))

    check("fabrication typed", records[1]["score"]["error_type"] == "fabrication")
    check("conflict typed", records[3]["score"]["error_type"] == "fabrication")
    check("counterfactual parse", records[4]["score"]["error_type"] is None)

    summary = summarize(records)
    check("summary: 6 records", summary["n_scored"] == 6)
    check("summary: 3 correct", summary["accuracy"] == 0.5)

    check("normalize: articles/punctuation", normalize_answer("The Answer: Paris!") == "answer paris")
    check("normalize: underscores", normalize_answer("no_information") == "no information")
    check("score strict: no answer rejected",
          not score_record({"task": "unanswerable", "final_answer": "no answer"},
                           strict=True)["valid"])
    check("score loose: no answer accepted",
          score_record({"task": "unanswerable", "final_answer": "no answer"})["valid"])
    check("score: bare letter A survives normalization",
          score_record({"task": "counterfactual", "response": "A",
                        "reference": {"answerKey": "A",
                                      "choices": {"label": ["A", "B"], "text": ["x", "y"]}}})["valid"])
    check("score: letter with text parsed",
          score_record({"task": "counterfactual", "response": "D. Planetary gravity",
                        "reference": counter.reference})["valid"]
          == (str(counter.reference.get("answerKey") or "").upper() == "D"))

    failed = [name for name, ok in CHECKS if not ok]
    for name, ok in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    shutil.rmtree(home_root, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run_smoke())
