"""Answer evaluators, ported from LongMemEval-V2's ``qa_eval_metrics.py``.

Upstream source: https://github.com/xiaowu0162/LongMemEval-V2
``evaluation/qa_eval_metrics.py`` (Apache License 2.0). The deterministic
functions are reproduced so V2 scores are computed exactly as the benchmark
computes them; only the OpenAI transport for the two LLM judges lives in
``judge.py`` instead.

Two-thirds of V2 questions (``norm_phrase_set_match`` 200, ``mc_choice_match``
68, ordered variant 26, multi-select 1) need no judge model at all — the answer
is extracted from ``\\boxed{}`` and compared against the reference answer with
normalisation alone.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# Separators V2 uses to split a multi-part reference answer into phrases.
DEFAULT_SEPARATORS: Tuple[str, ...] = (",", ";")


# --------------------------------------------------------------------- normalise
def normalize_phrase(text: Optional[str], *, lower: bool = True, normalize_hyphen: bool = True,
                     strip_punct: bool = True) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if lower:
        text = text.lower()
    if normalize_hyphen:
        text = text.replace("-", " ").replace("_", " ")
    text = re.sub(r"[,;]", " ", text)
    if strip_punct:
        text = re.sub(r"[^\w\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def split_phrases(text: Optional[str], *, separators: Iterable[str] = DEFAULT_SEPARATORS,
                  **normalize_kwargs: bool) -> List[str]:
    if text is None:
        return []
    separator_list = [s for s in separators]
    if not separator_list:
        normalized = normalize_phrase(text, **normalize_kwargs)
        return [normalized] if normalized else []
    pattern = "|".join(re.escape(sep) for sep in separator_list)
    return [p for p in (normalize_phrase(part, **normalize_kwargs)
                        for part in re.split(pattern, str(text))) if p]


# --------------------------------------------------------------------- matchers
def norm_phrase_set_match(prediction: Optional[str], answer: Optional[str], *,
                          separators: Iterable[str] = DEFAULT_SEPARATORS,
                          require_non_empty: bool = True, **normalize_kwargs: bool) -> bool:
    """Every reference phrase must appear somewhere in the answer."""
    normalized_pred = normalize_phrase(prediction, **normalize_kwargs)
    answer_phrases = split_phrases(answer, separators=separators, **normalize_kwargs)
    if require_non_empty and (not normalized_pred or not answer_phrases):
        return False
    for phrase in set(answer_phrases):
        if re.search(r"\b%s\b" % re.escape(phrase), normalized_pred) is None:
            return False
    return True


def norm_phrase_set_match_ordered(prediction: Optional[str], answer: Optional[str], *,
                                  separators: Iterable[str] = DEFAULT_SEPARATORS,
                                  require_non_empty: bool = True,
                                  **normalize_kwargs: bool) -> bool:
    """Reference phrases must appear in the given order (e.g. 'Reports;Problems')."""
    normalized_pred = normalize_phrase(prediction, **normalize_kwargs)
    answer_phrases = split_phrases(answer, separators=separators, **normalize_kwargs)
    if require_non_empty and (not normalized_pred or not answer_phrases):
        return False
    start = 0
    for phrase in answer_phrases:
        match = re.search(r"\b%s\b" % re.escape(phrase), normalized_pred[start:])
        if match is None:
            return False
        start += match.end()
    return True


def mc_choice_match(prediction: Optional[str], answer: Optional[str], *,
                    strip_chars: str = ".", require_non_empty: bool = True, **_: Any) -> bool:
    """Single multiple-choice letter (``\\boxed{G}``)."""
    if prediction is None or answer is None:
        return False
    if not isinstance(prediction, str):
        prediction = str(prediction)
    if not isinstance(answer, str):
        answer = str(answer)
    boxed = re.search(r"\\boxed\{([^}]*)\}", prediction.lower())
    candidate = boxed.group(1) if boxed else prediction
    cleaned = re.sub(r"\b(choice|option)\b", "", candidate, flags=re.IGNORECASE)
    for ch in strip_chars:
        cleaned = cleaned.replace(ch, "")
    cleaned = cleaned.strip().upper()
    expected = answer.strip().upper()
    if require_non_empty and (not cleaned or not expected):
        return False
    return cleaned == expected


_MULTI_SELECT_FILLER_WORDS = {"AND", "ANSWER", "ANSWERS", "CHOICE", "CHOICES",
                              "FINAL", "LETTER", "LETTERS", "OPTION", "OPTIONS"}


def _extract_multi_select_letters(text: Optional[str]) -> List[str]:
    if text is None:
        return []
    if not isinstance(text, str):
        text = str(text)
    letters: List[str] = []
    for chunk in re.findall(r"[A-Z]+", text.upper()):
        if chunk in _MULTI_SELECT_FILLER_WORDS:
            continue
        letters.extend(list(chunk))
    return letters


def mc_choice_set_match(prediction: Optional[str], answer: Optional[str], *,
                        require_non_empty: bool = True, **_: Any) -> bool:
    """Multi-select answer: the same set of letters, in any order."""
    pred_letters = _extract_multi_select_letters(prediction)
    answer_letters = _extract_multi_select_letters(answer)
    if require_non_empty and (not pred_letters or not answer_letters):
        return False
    return set(pred_letters) == set(answer_letters)


# --------------------------------------------------------------------- boxed
def extract_boxed_answer(text: str) -> str:
    """Pull the final ``\\boxed{...}`` payload, or the whole text if absent."""
    marker = "\\boxed{"
    idx = text.rfind(marker)
    if idx == -1:
        return (text or "").strip()
    i, depth, out = idx + len(marker), 1, []
    while i < len(text) and depth > 0:
        ch = text[i]
        if ch == "{":
            depth += 1
            out.append(ch)
        elif ch == "}":
            depth -= 1
            if depth == 0:
                break
            out.append(ch)
        else:
            out.append(ch)
        i += 1
    parsed = "".join(out).strip()
    return parsed if parsed else (text or "").strip()


def is_unknown(parsed_answer: str) -> bool:
    return str(parsed_answer or "").strip().lower() == "unknown"


# --------------------------------------------------------------------- dispatch
DETERMINISTIC_EVALUATORS: Dict[str, Callable[..., bool]] = {
    "norm_phrase_set_match": norm_phrase_set_match,
    "norm_phrase_set_match_ordered": norm_phrase_set_match_ordered,
    "mc_choice_match": mc_choice_match,
    "mc_choice_set_match": mc_choice_set_match,
}
JUDGE_EVALUATORS = ("llm_abstention_checker", "llm_gotchas_checker")


def eval_name(spec: str) -> str:
    return str(spec or "").split("|", 1)[0].strip()


def _parse_eval_value(key: str, value: str) -> Any:
    lowered = value.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("none", "null"):
        return None
    if key in ("separators", "separator"):
        stripped = value.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            import json
            return json.loads(stripped)
        return [ch for ch in value if not ch.isspace()]
    try:
        return float(value) if "." in value else int(value)
    except ValueError:
        return value


def parse_eval_function_spec(spec: str) -> Tuple[Callable[..., Any], Dict[str, Any]]:
    """``"norm_phrase_set_match|lower=true|separators=,;"`` -> (fn, kwargs)."""
    if not spec or not isinstance(spec, str):
        raise ValueError("eval function spec must be a non-empty string")
    parts = [part.strip() for part in spec.split("|")]
    name = parts[0]
    if name not in DETERMINISTIC_EVALUATORS and name not in JUDGE_EVALUATORS:
        raise ValueError(f"unknown eval function: {name!r} (in {spec!r})")
    kwargs: Dict[str, Any] = {}
    for part in parts[1:]:
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"invalid eval function option: {part!r}")
        key, value = part.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"invalid eval function option: {part!r}")
        if key in kwargs:
            raise ValueError(f"duplicate eval function option: {key!r}")
        kwargs[key] = _parse_eval_value(key, value.strip())
    return DETERMINISTIC_EVALUATORS.get(name, name), kwargs  # type: ignore[return-value]


def needs_judge(spec: str) -> bool:
    return eval_name(spec) in JUDGE_EVALUATORS


def score_deterministic(spec: str, response: str, reference_answer: Any) -> Tuple[bool, Optional[str]]:
    """Score one answer with a deterministic evaluator.

    Returns ``(correct, parsed_answer)``; ``parsed_answer`` is the boxed payload
    (or ``UNKNOWN``), which the report uses to separate "answered wrongly" from
    "declined to answer".
    """
    parsed = extract_boxed_answer(response or "")
    if is_unknown(parsed):
        return False, parsed
    func, kwargs = parse_eval_function_spec(spec)
    try:
        return bool(func(parsed, reference_answer, **kwargs)), parsed
    except Exception:  # noqa: BLE001 - a malformed answer is a miss, not a crash
        return False, parsed