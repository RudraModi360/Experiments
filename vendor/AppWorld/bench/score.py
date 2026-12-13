"""AppWorld scoring: official task success plus error/recovery diagnostics."""
from __future__ import annotations

from typing import Iterable

# Only real execution-failure markers. A successful API response can legitimately
# contain phrases like "not found" (empty search results), which must not count
# as an error the agent failed to recover from.
ERROR_MARKERS = (
    "Execution failed", "Traceback", "Response status code is", "Exception:",
)


def is_error(output: str) -> bool:
    text = str(output or "")
    return any(marker in text for marker in ERROR_MARKERS)


def summarize(records: Iterable[dict]) -> dict:
    items = list(records)
    successful = [r for r in items if r.get("success")]
    tgc = round(len(successful) / len(items), 4) if items else 0.0

    scenarios: dict[str, list[bool]] = {}
    for record in items:
        scenarios.setdefault(record.get("scenario") or record["task_id"].split("_")[0], []).append(
            bool(record.get("success"))
        )
    sgc = round(
        sum(1 for values in scenarios.values() if all(values)) / len(scenarios), 4
    ) if scenarios else 0.0

    total_steps = sum(int(r.get("steps") or 0) for r in items)
    error_steps = sum(int(r.get("error_steps") or 0) for r in items)
    with_errors = [r for r in items if int(r.get("error_steps") or 0) > 0]
    recovered = [r for r in with_errors if r.get("success")]
    total_tests = sum(int(r.get("num_tests") or 0) for r in items)
    passed_tests = sum(int(r.get("num_passed") or 0) for r in items)
    tokens = sum(int((r.get("stats") or {}).get("prompt_tokens") or 0)
                 + int((r.get("stats") or {}).get("output_tokens") or 0) for r in items)
    return {
        "n_tasks": len(items),
        "n_timeouts": sum(1 for r in items if r.get("timeout")),
        "tgc": tgc,
        "sgc": sgc,
        "n_scenarios": len(scenarios),
        "passed_tests": passed_tests,
        "total_tests": total_tests,
        "total_steps": total_steps,
        "error_steps": error_steps,
        "error_step_rate": round(error_steps / total_steps, 4) if total_steps else None,
        "tasks_with_errors": len(with_errors),
        "recovery_rate": round(len(recovered) / len(with_errors), 4) if with_errors else None,
        "step_limit_rate": round(sum(1 for r in items if r.get("step_limited")) / len(items), 4)
        if items else None,
        "tokens_total": tokens,
    }


def render_markdown(summary: dict, manifest: dict | None = None) -> str:
    lines = ["# AppWorld — context_agent", ""]
    if manifest:
        lines += [
            f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`",
            f"- Dataset: `{manifest.get('dataset')}` · max_steps={manifest.get('max_steps')} · "
            f"num_ctx={manifest.get('num_ctx')}", "",
        ]
    lines += [
        f"Tasks: {summary['n_tasks']} ({summary['n_scenarios']} scenarios) · "
        f"timeouts: {summary['n_timeouts']}",
        f"- **TGC (task success):** {summary['tgc']:.3f}",
        f"- **SGC (all variants per scenario):** {summary['sgc']:.3f}",
        f"- **Passed unit tests:** {summary['passed_tests']}/{summary['total_tests']}",
        f"- **Error steps:** {summary['error_steps']}/{summary['total_steps']} "
        f"({summary['error_step_rate']})",
        f"- **Recovery rate after an error:** {summary['recovery_rate']} "
        f"(tasks with errors: {summary['tasks_with_errors']})",
        f"- **Step-limit rate:** {summary['step_limit_rate']}",
        f"- **Tokens:** {summary['tokens_total']}",
    ]
    return "\n".join(lines) + "\n"
