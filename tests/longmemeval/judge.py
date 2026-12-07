"""Yes/no answer judge using LongMemEval's own question-type rubrics.

The prompt templates are taken from the upstream repository
``src/evaluation/evaluate_qa.py:24-43`` (ICLR 2025, MIT). They are reproduced
verbatim so scores are comparable with the published benchmark. Only the
transport is ours: any OpenAI-compatible Chat Completions endpoint works
(NVIDIA NIM, vLLM, an OpenAI-compatible proxy), via stdlib `urllib`.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional

import requests

from .log import RED, log, status_mark


def anscheck_prompt(question_type: str, question: str, answer: Any, response: str,
                    abstention: bool = False) -> str:
    answer = str(answer)
    if abstention:
        template = (
            "I will give you an unanswerable question, an explanation, and a response from a model. "
            "Please answer yes if the model correctly identifies the question as unanswerable. "
            "The model could say that the information is incomplete, or some other information is given "
            "but the asked information is not.\n\nQuestion: {}\n\nExplanation: {}\n\nModel Response: {}\n\n"
            "Does the model correctly identify the question as unanswerable? Answer yes or no only."
        )
        return template.format(question, answer, response)

    if question_type in ("single-session-user", "single-session-assistant", "multi-session"):
        template = (
            "I will give you a question, a correct answer, and a response from a model. "
            "Please answer yes if the response contains the correct answer. Otherwise, answer no. "
            "If the response is equivalent to the correct answer or contains all the intermediate steps "
            "to get the correct answer, you should also answer yes. If the response only contains a "
            "subset of the information required by the answer, answer no. \n\nQuestion: {}\n\n"
            "Correct Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
        )
    elif question_type == "temporal-reasoning":
        template = (
            "I will give you a question, a correct answer, and a response from a model. "
            "Please answer yes if the response contains the correct answer. Otherwise, answer no. "
            "If the response is equivalent to the correct answer or contains all the intermediate steps "
            "to get the correct answer, you should also answer yes. If the response only contains a "
            "subset of the information required by the answer, answer no. In addition, do not penalize "
            "off-by-one errors for the number of days. If the question asks for the number of "
            "days/weeks/months, etc., and the model makes off-by-one errors (e.g., predicting 19 days "
            "when the answer is 18), the model's response is still correct. \n\nQuestion: {}\n\n"
            "Correct Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
        )
    elif question_type == "knowledge-update":
        template = (
            "I will give you a question, a correct answer, and a response from a model. "
            "Please answer yes if the response contains the correct answer. Otherwise, answer no. "
            "If the response contains some previous information along with an updated answer, the "
            "response should be considered as correct as long as the updated answer is the required "
            "answer.\n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\n"
            "Is the model response correct? Answer yes or no only."
        )
    elif question_type == "single-session-preference":
        template = (
            "I will give you a question, a rubric for desired personalized response, and a response "
            "from a model. Please answer yes if the response satisfies the desired response. "
            "Otherwise, answer no. The model does not need to reflect all the points in the rubric. "
            "The response is correct as long as it recalls and utilizes the user's personal "
            "information correctly.\n\nQuestion: {}\n\nRubric: {}\n\nModel Response: {}\n\n"
            "Is the model response correct? Answer yes or no only."
        )
    else:
        raise ValueError(f"unsupported question type: {question_type!r}")
    return template.format(question, answer, response)


class OpenAICompatJudge:
    def __init__(self, base_url: str, model: str, api_key: str, timeout: float = 60.0):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> Optional["OpenAICompatJudge"]:
        """NVIDIA NIM by default; any OpenAI-compatible endpoint works."""
        base = os.getenv("EVAL_NVIDIA_BASE_URL") or os.getenv("EVAL_JUDGE_BASE_URL") or ""
        model = os.getenv("EVAL_NVIDIA_MODEL") or os.getenv("EVAL_JUDGE_MODEL") or ""
        key = os.getenv("NVIDIA_API_KEY") or os.getenv("EVAL_GOOGLE_API_KEY") or "EMPTY"
        if not base or not model:
            return None
        return cls(base, model, key)

    def ask(self, prompt: str, qid: str = "") -> Optional[bool]:
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 10,
        }
        for attempt in range(3):
            try:
                reply = requests.post(self.url, json=payload,
                                      headers={"Authorization": f"Bearer {self.api_key}"},
                                      timeout=self.timeout)
                if reply.status_code == 429 or reply.status_code >= 500:
                    log("judge", f"{qid} {status_mark(reply.status_code)} "
                                 f"retry {attempt + 1}/3 on {self.model}")
                    if attempt < 2:
                        time.sleep(2 ** attempt)
                        continue
                log("judge", f"{qid} {status_mark(reply.status_code)} judge call ok")
                reply.raise_for_status()
                data = reply.json()
                text = data["choices"][0]["message"]["content"] or ""
                return "yes" in text.lower()
            except (requests.RequestException, KeyError, IndexError, ValueError) as exc:
                log("judge", f"{qid} {RED}{type(exc).__name__}: {exc}")
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
        return None

    def grade(self, row: Dict[str, Any], instance: Dict[str, Any]) -> Optional[bool]:
        qid = str(row["question_id"])
        prompt = anscheck_prompt(
            str(row.get("question_type") or instance.get("question_type") or ""),
            str(row.get("question") or instance.get("question") or ""),
            row.get("reference_answer", instance.get("answer")),
            str(row.get("answer") or ""),
            abstention=qid.endswith("_abs"),
        )
        verdict = self.ask(prompt, qid)
        log("judge", f"{qid} {row.get('question_type') or instance.get('question_type')} "
                     f"verdict={verdict}")
        return verdict
