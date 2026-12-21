"""CLI: RULER-style high-utilisation context stress for context_agent."""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import RESULTS_DIR
from .dataset import generate_cases
from .runner import RateLimiter, run_case
from .score import render_markdown, string_match_all, summarize


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m rbench.cli",
        description="Context budget stress at 80-95% of num_ctx (RULER-style tasks).",
    )
    p.add_argument("--tasks", default="niah,variable_tracking,common_words_extraction")
    p.add_argument("--fractions", default="0.80,0.875,0.95")
    p.add_argument("--seeds-per-cell", type=int, default=2)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--ids", default=None, help="Comma-separated case ids (subset of generated matrix).")
    p.add_argument("--prompt", choices=("ruler", "as-is"), default="ruler")
    p.add_argument("--out", default=str(RESULTS_DIR))
    p.add_argument("--run-id", default=None)
    p.add_argument("--quiet", action="store_true")

    sut = p.add_argument_group("SUT (the agent under test)")
    sut.add_argument("--provider", default="nvidia")
    sut.add_argument("--model", default="qwen/qwen4-35b-a3b")
    sut.add_argument("--base-url", default="https://integrate.api.nvidia.com/v1/chat/completions")
    sut.add_argument("--api-key-env", default="NVIDIA_API_KEY")
    sut.add_argument("--num-ctx", type=int, default=32768)
    sut.add_argument("--num-predict", type=int, default=8192)
    sut.add_argument("--temperature", type=float, default=0.0)
    sut.add_argument("--max-steps", type=int, default=8)
    sut.add_argument("--timeout", type=float, default=300.0)
    sut.add_argument("--rpm", type=float, default=8.0,
                     help="Max SUT requests/minute (shared limiter; 0 disables).")
    return p


def _load_done(path: Path) -> set:
    if not path.exists():
        return set()
    return {str(json.loads(line).get("id") or "")
            for line in path.open(encoding="utf-8") if line.strip()}


def _write_summaries(run_dir: Path, manifest: dict | None = None) -> dict:
    records = [json.loads(line) for line in (run_dir / "records.jsonl").open(encoding="utf-8")
               if line.strip()]
    summary = summarize(records)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (run_dir / "summary.md").write_text(render_markdown(summary, manifest), encoding="utf-8")
    return summary


def main(argv: Optional[list] = None) -> int:
    args = build_parser().parse_args(argv)
    args._limiter = RateLimiter(args.rpm)
    if args.api_key_env and not (os.environ.get(args.api_key_env) or "").strip():
        raise RuntimeError(f"--api-key-env {args.api_key_env} is empty")

    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    fractions = [float(x) for x in args.fractions.split(",") if x.strip()]
    cases = generate_cases(tasks, fractions, args.seeds_per_cell, args.num_ctx, seed_base=args.seed)
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        cases = [c for c in cases if c.id in wanted]
    if not cases:
        raise RuntimeError("no cases selected")

    run_id = args.run_id or f"ruler-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    done = _load_done(records_path)
    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tasks": tasks, "fractions": fractions, "seeds_per_cell": args.seeds_per_cell,
        "seed": args.seed, "n_selected": len(cases),
        "selected_ids": [c.id for c in cases],
        "provider": args.provider, "model": args.model, "base_url": args.base_url,
        "api_key_env": args.api_key_env, "num_ctx": args.num_ctx,
        "num_predict": args.num_predict, "temperature": args.temperature,
        "max_steps": args.max_steps, "timeout": args.timeout, "rpm": args.rpm,
        "prompt": args.prompt,
    }
    (out / "config.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    started = time.monotonic()
    for position, case in enumerate(cases, 1):
        if case.id in done:
            continue
        home = out / "sessions" / case.id
        try:
            record = run_case(case, args, home)
            record["score"] = round(string_match_all(record["prediction"], case.gold), 4)
        except Exception as exc:
            record = {
                "id": case.id, "task": case.task, "fraction": case.fraction,
                "num_ctx": case.num_ctx, "est_prompt_tokens": case.est_tokens,
                "gold": case.gold, "meta": case.meta, "prediction": "",
                "error_type": "infra_failure",
                "error_detail": f"{type(exc).__name__}: {exc}"[:500],
                "stats": {},
            }
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        done.add(case.id)
        if not args.quiet:
            print(f"[{position}/{len(cases)}] {case.id} util~{record.get('est_utilization')} "
                  f"score={record.get('score')} err={record.get('error_type')} "
                  f"spills={record.get('n_spill_files')} ({time.monotonic() - started:.0f}s)",
                  flush=True)

    summary = _write_summaries(out, manifest)
    print(f"\nResults: {out}")
    print(json.dumps({k: summary[k] for k in
                      ("n_scored", "mean_score", "exact_match_rate", "by_task",
                       "by_fraction", "n_infra_failures")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
