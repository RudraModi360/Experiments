"""RULER string_match_all scoring + utilisation summaries."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict


def string_match_all(prediction: str, gold: list) -> float:
    if not gold:
        return 0.0
    pred = (prediction or "").lower()
    return sum(1.0 if str(g).lower() in pred else 0.0 for g in gold) / len(gold)


def summarize(records: list) -> dict:
    scored = [r for r in records if isinstance(r.get("score"), (int, float))]
    def agg(rows):
        if not rows:
            return {"n": 0, "mean_score": None, "exact_rate": None}
        return {
            "n": len(rows),
            "mean_score": round(sum(r["score"] for r in rows) / len(rows), 4),
            "exact_rate": round(sum(1 for r in rows if r["score"] >= 0.999) / len(rows), 4),
        }
    by_task = {t: agg([r for r in scored if r.get("task") == t])
               for t in sorted({str(r.get("task")) for r in scored})}
    by_fraction = {f: agg([r for r in scored if r.get("fraction") == f])
                   for f in sorted({r.get("fraction") for r in scored})}
    by_cell = {}
    for t in by_task:
        for f in by_fraction:
            cell = agg([r for r in scored if r.get("task") == t and r.get("fraction") == f])
            if cell["n"]:
                by_cell[f"{t}@{f}"] = cell
    return {
        "n_records": len(records),
        "n_scored": len(scored),
        "overall": agg(scored),
        "by_task": by_task,
        "by_fraction": by_fraction,
        "by_task_x_fraction": by_cell,
        "n_infra_failures": sum(1 for r in records if r.get("error_type") == "infra_failure"),
        "exact_match_rate": agg(scored)["exact_rate"],
        "mean_score": agg(scored)["mean_score"],
        "errors": dict(Counter(str(r.get("error_type")) for r in records if r.get("error_type"))),
    }


def render_markdown(summary: dict, manifest: dict | None = None) -> str:
    lines = ["# RULER-style context stress — context_agent", ""]
    if manifest:
        lines.append(
            f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`"
        )
        lines.append(
            f"- num_ctx={manifest.get('num_ctx')} · fractions={manifest.get('fractions')} · "
            f"tasks={manifest.get('tasks')} · seeds/cell={manifest.get('seeds_per_cell')} · "
            f"max_steps={manifest.get('max_steps')} · prompt={manifest.get('prompt')}"
        )
        lines.append("")
    ov = summary.get("overall") or {}
    lines.append(f"Scored: {summary.get('n_scored')} · mean string_match_all: {summary.get('mean_score')} "
                 f"· exact rate: {summary.get('exact_match_rate')}")
    lines.append("")
    lines.append("| task | n | mean score | exact rate |")
    lines.append("|---|---:|---:|---:|")
    for t, row in sorted((summary.get("by_task") or {}).items()):
        lines.append(f"| {t} | {row['n']} | {row['mean_score']} | {row['exact_rate']} |")
    lines.append("")
    lines.append("| fraction of num_ctx | n | mean score | exact rate |")
    lines.append("|---|---:|---:|---:|")
    for f, row in sorted((summary.get("by_fraction") or {}).items(), key=lambda kv: str(kv[0])):
        lines.append(f"| {f} | {row['n']} | {row['mean_score']} | {row['exact_rate']} |")
    lines.append("")
    lines.append("| task × fraction | n | mean score | exact rate |")
    lines.append("|---|---:|---:|---:|")
    for cell, row in sorted((summary.get("by_task_x_fraction") or {}).items()):
        lines.append(f"| {cell} | {row['n']} | {row['mean_score']} | {row['exact_rate']} |")
    lines.append("")
    lines.append(f"- infra failures: {summary.get('n_infra_failures')} · errors: {summary.get('errors')}")
    return "\n".join(lines) + "\n"
