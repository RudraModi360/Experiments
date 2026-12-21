"""Deterministic OCR scoring per source (no LLM judge).

- OCRBench: case-insensitive normalized exact / substring match vs any gold.
- DocVQA: ANLS (max normalized-Levenshtein similarity over gold answers);
  headline correct := ANLS >= 0.5, mean ANLS also reported.
- ChartQA: relaxed accuracy — numeric within 5%, else normalized exact match.
"""
from __future__ import annotations

import re
from typing import Any

_PUNCT = re.compile(r"[^\w\s]", re.U)
_WS = re.compile(r"\s+")


def _norm(text: Any) -> str:
    s = str(text or "").strip().lower()
    s = _PUNCT.sub(" ", s)
    return _WS.sub(" ", s).strip()


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def anls_one(prediction: str, gold: str) -> float:
    p, g = _norm(prediction), _norm(gold)
    if not p and not g:
        return 1.0
    if not p or not g:
        return 0.0
    return max(0.0, 1.0 - _levenshtein(p, g) / max(len(p), len(g)))


def _numeric(text: Any) -> float | None:
    s = str(text or "").strip().replace(",", "").replace("$", "").rstrip("%")
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def score_case(source: str, predicted: str, answers: list) -> dict[str, Any]:
    pred = str(predicted or "")
    golds = [str(a) for a in (answers or [])]
    if source == "docvqa":
        best = max((anls_one(pred, g) for g in golds), default=0.0)
        return {"valid": best >= 0.5, "anls": round(best, 4),
                "error_type": None if best >= 0.5 else "low_anls", "detail": f"anls={best:.3f}"}
    if source == "chartqa":
        p_num = _numeric(pred)
        extracted = False
        if p_num is None:
            # Verbose/unit-suffixed predictions ("2.95 thousand metric tons"):
            # extract the first number for the relaxed comparison (logged).
            m = re.search(r"-?\d[\d,]*(?:\.\d+)?", pred)
            if m:
                p_num = _numeric(m.group(0))
                extracted = p_num is not None
        for g in golds:
            g_num = _numeric(g)
            if p_num is not None and g_num is not None:
                ok = (p_num == 0.0 and g_num == 0.0) or (
                    g_num != 0 and abs(p_num - g_num) / abs(g_num) <= 0.05)
                if ok:
                    return {"valid": True, "anls": None, "error_type": None,
                            "extracted": extracted,
                            "detail": "relaxed_numeric_extracted" if extracted else "relaxed_numeric"}
            elif _norm(pred) == _norm(g):
                return {"valid": True, "anls": None, "error_type": None,
                        "extracted": False, "detail": "exact"}
        return {"valid": False, "anls": None, "error_type": "wrong_answer",
                "extracted": extracted, "detail": "no_match"}
    # ocrbench (default): exact or substring, case-insensitive normalized
    p_norm = _norm(pred)
    exact = any(p_norm == _norm(g) for g in golds)
    substring = (not exact) and any(_norm(g) and _norm(g) in p_norm for g in golds)
    return {"valid": bool(exact or substring), "anls": None,
            "exact": exact, "substring": bool(substring),
            "error_type": None if (exact or substring) else "wrong_answer",
            "detail": "exact" if exact else ("substring" if substring else "no_match")}


def summarize(records: list[dict]) -> dict:
    scored = [r for r in records if isinstance(r.get("score"), dict)]
    n = len(scored)
    correct = sum(1 for r in scored if r["score"].get("valid"))

    def _block(rows: list[dict]) -> dict:
        hits = sum(1 for r in rows if r["score"].get("valid"))
        return {"n": len(rows), "correct": hits,
                "accuracy": round(hits / len(rows), 4) if rows else 0.0}

    per_source = {s: _block([r for r in scored if r.get("source") == s])
                  for s in sorted({str(r.get("source")) for r in scored})}
    per_category: dict[str, dict] = {}
    for key in sorted({f'{r.get("source")}/{r.get("category")}' for r in scored}):
        src, cat = key.split("/", 1)
        per_category[key] = _block([r for r in scored
                                    if r.get("source") == src and r.get("category") == cat])
    docvqa = [r for r in scored if r.get("source") == "docvqa" and r["score"].get("anls") is not None]
    return {
        "n_records": len(records),
        "n_scored": n,
        "accuracy": round(correct / n, 4) if n else None,
        "correct": correct,
        "per_source": per_source,
        "per_category": per_category,
        "docvqa_mean_anls": round(sum(r["score"]["anls"] for r in docvqa) / len(docvqa), 4) if docvqa else None,
        "view_image_rate": round(sum(1 for r in records if r.get("view_image_calls")) / len(records), 4) if records else 0.0,
        "vision_rejected": sum(1 for r in records if r.get("vision_rejected")),
        "errors": {e: sum(1 for r in scored if (r["score"].get("error_type") or "") == e)
                   for e in sorted({str(r["score"].get("error_type")) for r in scored
                                    if not r["score"].get("valid")})},
    }
