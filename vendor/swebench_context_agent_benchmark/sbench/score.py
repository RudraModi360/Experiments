"""Summarize tracker-sync, clearing, and resolution metrics."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def summarize(records: list) -> dict:
    ok = [r for r in records if not r.get("error_type")]
    audits = [r.get("audit") or {} for r in ok]
    return {
        "n_records": len(records),
        "n_completed": len(ok),
        "n_infra_failures": sum(1 for r in records if r.get("error_type") == "infra_failure"),
        "resolved_rate": round(sum(1 for r in ok if r.get("resolved")) / len(ok), 4) if ok else None,
        "mean_sync_rate": _mean([a.get("sync_rate") for a in audits]),
        "mean_tracked_files": _mean([a.get("tracked_files") for a in audits]),
        "total_cleared_outputs": sum(a.get("n_cleared_outputs", 0) for a in audits),
        "total_stubbed_outputs": sum(a.get("n_stubbed_outputs", 0) for a in audits),
        "total_stale_marked": sum(a.get("n_stale_marked_outputs", 0) for a in audits),
        "total_duplicate_outputs": sum(a.get("n_duplicate_outputs", 0) for a in audits),
        "total_spill_files": sum(a.get("n_spill_files", 0) for a in audits),
        "total_changed_externally": sum(a.get("changed_externally_count", 0) for a in audits),
        "errors": dict(Counter(str(r.get("error_type")) for r in records if r.get("error_type"))),
    }


def render_markdown(summary: dict, manifest: dict | None = None) -> str:
    lines = ["# SWE-bench Verified — output clearing & file tracker sync", ""]
    if manifest:
        lines.append(
            f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`"
        )
        lines.append(
            f"- repo={manifest.get('repo')} · n={manifest.get('n_selected')} · seed={manifest.get('seed')} · "
            f"max_steps={manifest.get('max_steps')} · num_ctx={manifest.get('num_ctx')}"
        )
        lines.append("")
    lines.append(f"- completed: {summary.get('n_completed')} · resolved (FAIL_TO_PASS): {summary.get('resolved_rate')}")
    lines.append(f"- mean tracker sync_rate: {summary.get('mean_sync_rate')} "
                 f"(mean tracked files/case: {summary.get('mean_tracked_files')})")
    lines.append(f"- cleared outputs: {summary.get('total_cleared_outputs')} · stubbed: {summary.get('total_stubbed_outputs')} "
                 f"· STALE-marked: {summary.get('total_stale_marked')} · duplicate-masked: {summary.get('total_duplicate_outputs')}")
    lines.append(f"- spill files: {summary.get('total_spill_files')} · changed-externally flags: {summary.get('total_changed_externally')}")
    lines.append(f"- infra failures: {summary.get('n_infra_failures')} · errors: {summary.get('errors')}")
    return "\n".join(lines) + "\n"
