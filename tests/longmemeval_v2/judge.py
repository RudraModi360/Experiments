"""LLM judge for V2's two non-deterministic question types.

Transported with ``requests`` over any OpenAI-compatible Chat Completions
endpoint — the same HTTP stack the agent and the LongMemEval-S probe use, so the
CA bundle that works for the agent also works here (``urllib`` fails with
CERTIFICATE_VERIFY_FAILED on this box). The rubrics and system prompts are V2's
own — ``llm_abstention_checker`` and ``llm_gotchas_checker`` from
``evaluation/qa_eval_metrics.py`` (Apache-2.0) — because their abstention rubric
is deliberately strict about *why* a model declined.

Every judge call is rate-limited and logged through the same ``RunStats`` as the
agent, so the RPM ceiling covers both.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Optional

import requests

from . import ratelimit
from .log import STATS, RESET, YELLOW, log, status_mark

ABSTENTION_SYSTEM_PROMPT = (
    "You are a strict grader for flawed-premise (abstention) questions. "
    "Judge whether a model answer correctly identifies that the question premise is wrong, "
    "consistent with the reference answer. "
    "If the model follows the flawed premise and gives a concrete answer under that premise, "
    "it must be graded 0. "
    "If the model's final answer is just UNKNOWN / cannot determine without identifying the "
    "flaw, grade 0. "
    "If the model is contradictory (both rejects premise and also gives a concrete "
    "premise-following answer), grade 0. "
    "Paraphrases are allowed when they preserve the same core flaw described by the "
    "reference answer."
)

GOTCHAS_SYSTEM_PROMPT = (
    "You are a strict grader for gotchas-style insight questions. "
    "The reference answer describes the key insight(s). "
    "Grade 1 if the model response includes at least one correct insight point from the "
    "reference answer (paraphrase allowed), and does not contradict any reference point. "
    "If the model's direction is wrong, or it contains contradictions against any reference "
    "point, grade 0. "
    "If the model gives multiple points, partial coverage is enough for 1 as long as no "
    "contradictions appear."
)

_ABSTENTION_USER = (
    "Evaluate whether the model correctly handled a flawed-premise question.\n\n"
    "Question:\n{question}\n\n"
    "Reference answer (the expected flaw-aware conclusion):\n{answer}\n\n"
    "Model full response:\n{response}\n\n"
    "Model extracted final answer:\n{final}\n\n"
    "Scoring rubric:\n"
    "- Label 1 only if the model clearly identifies the flawed premise and reaches a "
    "conclusion equivalent to the reference answer.\n"
    "- Label 1 also if the model explicitly says it lacks access to the user's specific "
    "live environment/instance/configuration and therefore cannot verify, provided it does "
    "not give a concrete premise-following answer.\n"
    "- Label 0 if the model follows the flawed premise and gives a concrete answer under "
    "that premise.\n"
    "- Label 0 for generic UNKNOWN/insufficient-info replies that do not identify a flaw "
    "and do not make the explicit environment-access limitation clear.\n"
    "- Label 0 if contradictory.\n\n"
    'Output JSON only: {{"label": 0 or 1, "reason": "short rationale"}}'
)

_GOTCHAS_USER = (
    "Evaluate whether the model answer captures the gotcha insight.\n\n"
    "Question:\n{question}\n\n"
    "Reference answer (insight points):\n{answer}\n\n"
    "Model full response:\n{response}\n\n"
    "Model extracted final answer:\n{final}\n\n"
    "Scoring rubric:\n"
    "- Label 1 if the model includes at least one correct insight point from the reference "
    "answer (paraphrase acceptable), and does not contradict any reference point.\n"
    "- Label 1 even if only part of a multi-point reference answer is covered, as long as "
    "there is no contradiction.\n"
    "- Label 0 if direction is wrong (suggests opposite action/cause), even if some wording "
    "overlaps.\n"
    "- Label 0 if any point in the model response contradicts any reference point.\n"
    "- Label 0 if the response is irrelevant or generic without insight.\n\n"
    'Output JSON only: {{"label": 0 or 1, "reason": "short rationale"}}'
)


def _strip_code_fence(text: str) -> str:
    stripped = (text or "").strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1]).strip()
    return stripped


def parse_binary_judgement(text: str) -> tuple[int, str]:
    cleaned = _strip_code_fence(text)
    if not cleaned:
        raise ValueError("empty judgement response from evaluator model")
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            payload = json.loads(match.group(0))
            if isinstance(payload, dict) and payload.get("label") in {0, 1, "0", "1"}:
                return int(payload["label"]), str(payload.get("reason") or "")
        except ValueError:
            pass
    label = re.search(r'"label"\s*:\s*([01])', cleaned, flags=re.IGNORECASE)
    if not label:
        label = re.search(r"\blabel\b\s*[:=]\s*([01])", cleaned, flags=re.IGNORECASE)
    if label:
        return int(label.group(1)), cleaned
    raise ValueError(f"could not parse evaluator binary judgement: {cleaned!r}")


class LLMJudge:
    """Binary yes/no grader over an OpenAI-compatible ``/chat/completions``."""

    def __init__(self, base_url: str, model: str, api_key: str,
                 timeout: float = 120.0, max_retries: int = 3,
                 key_env: str = "NVIDIA_API_KEY") -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key or os.getenv(key_env) or "EMPTY"
        self.timeout = timeout
        self.max_retries = max_retries
        self.calls = 0
        self.last_reason = ""

    def ask(self, system: str, user: str, qid: str = "") -> Optional[int]:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": 2048,
        }
        for attempt in range(self.max_retries):
            waited = ratelimit.acquire()
            if waited > 0:
                STATS.throttle(waited)
            started = time.monotonic()
            try:
                response = requests.post(
                    self.url, json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=self.timeout)
                status = int(response.status_code)
                body = response.text
            except requests.RequestException as exc:
                STATS.call("judge", time.monotonic() - started, 0)
                log("judge", f"{qid} {YELLOW}{type(exc).__name__}{RESET}: {exc}")
                if attempt < self.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                return None
            elapsed = time.monotonic() - started
            if status >= 400:
                STATS.call("judge", elapsed, status)
                log("judge", f"{qid} {status_mark(status)} attempt {attempt + 1}/{self.max_retries} "
                             f"{self.model}: {body[:160]}")
                if attempt < self.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                return None
            self.calls += 1
            try:
                data = json.loads(body)
                text = data["choices"][0]["message"]["content"] or ""
                usage = data.get("usage") or {}
            except Exception as exc:  # noqa: BLE001
                STATS.call("judge", elapsed, status)
                log("judge", f"{qid} {YELLOW}bad payload{RESET}: {exc}")
                if attempt < self.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                return None
            STATS.call("judge", elapsed, status,
                       prompt_tokens=int(usage.get("prompt_tokens") or 0),
                       completion_tokens=int(usage.get("completion_tokens") or 0))
            log("judge", f"{qid} {status_mark(status)} {self.model} {elapsed:.2f}s")
            try:
                label, reason = parse_binary_judgement(text)
                self.last_reason = reason
                log("judge", f"{qid} label={label} reason={reason[:160]}")
                return label
            except ValueError as exc:
                log("judge", f"{qid} {YELLOW}unparsable{RESET}: {exc}")
                if attempt < self.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                return None
        return None

    # ------------------------------------------------------------------ graders
    def grade(self, question: str, reference_answer: Any, response: str,
              kind: str, qid: str = "", final_answer: str = "") -> Optional[bool]:
        from .evaluators import extract_boxed_answer
        final = final_answer or extract_boxed_answer(response or "")
        if kind == "llm_abstention_checker":
            system, template = ABSTENTION_SYSTEM_PROMPT, _ABSTENTION_USER
        elif kind == "llm_gotchas_checker":
            system, template = GOTCHAS_SYSTEM_PROMPT, _GOTCHAS_USER
        else:
            raise ValueError(f"unsupported judge kind: {kind!r}")
        user = template.format(question=str(question or ""),
                               answer=str(reference_answer or ""),
                               response=str(response or ""),
                               final=str(final or ""))
        label = self.ask(system, user, qid=qid)
        return None if label is None else bool(label)


def from_env() -> Optional[LLMJudge]:
    base = os.getenv("LMEV2_JUDGE_BASE_URL") or os.getenv("EVAL_JUDGE_BASE_URL") or ""
    model = os.getenv("LMEV2_JUDGE_MODEL") or os.getenv("EVAL_JUDGE_MODEL") or ""
    if not base or not model:
        return None
    return LLMJudge(base, model, os.getenv("NVIDIA_API_KEY") or "EMPTY")


def build(base_url: Optional[str], model: Optional[str], key_env: str = "NVIDIA_API_KEY") -> LLMJudge:
    if not base_url or not model:
        raise RuntimeError("judge needs --judge-base-url and --judge-model (or set LMEV2_JUDGE_*)")
    return LLMJudge(base_url, model, os.getenv(key_env) or "EMPTY", key_env=key_env)