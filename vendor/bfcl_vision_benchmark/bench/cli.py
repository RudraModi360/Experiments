"""CLI for the restored BFCL adapter (runtime SUT endpoint, AST scoring)."""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import REPO_DIR
from .dataset import DEFAULT_CATEGORIES, load_cases, select_cases
from .runner import RateLimiter, run_case
from .score import render_markdown, score_case, summarize


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bench.cli",
        description="Test context_agent's function calling on BFCL (single-turn subset).",
    )
    parser.add_argument("--categories", default=",".join(DEFAULT_CATEGORIES))
    parser.add_argument("--ids", default=None, help="Comma-separated BFCL ids.")
    parser.add_argument("--stratified", type=int, default=None,
                        help="N cases per category (seed-shuffled).")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--prompt", choices=("as-is", "discipline"), default="discipline")
    parser.add_argument("--out", default=str(REPO_DIR / "results"))
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--report-only", default=None)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--quiet", action="store_true")

    sut = parser.add_argument_group("SUT (the agent under test)")
    sut.add_argument("--provider", default="openai",
                     help="context_agent provider: openai/llama-cpp/nvidia/google/ollama/mirai.")
    sut.add_argument("--model", default=None, help="Required for a live run.")
    sut.add_argument("--base-url", default=None)
    sut.add_argument("--api-key-env", default=None)
    sut.add_argument("--num-ctx", type=int, default=32768)
    sut.add_argument("--num-predict", type=int, default=8192)
    sut.add_argument("--temperature", type=float, default=0.0)
    sut.add_argument("--max-steps", type=int, default=1)
    sut.add_argument("--timeout", type=float, default=120.0)
    sut.add_argument("--rpm", type=float, default=20.0,
                     help="Max SUT requests per minute (20 by default to avoid 429s; 0 disables).")
    sut.add_argument("--vision", action="store_true",
                     help="Register the agent's view_image vision tool alongside BFCL functions.")
    return parser


def _validate(args: argparse.Namespace) -> None:
    if not args.model:
        raise RuntimeError("a live run needs --model (the SUT model id)")
    provider = (args.provider or "").strip().lower()
    if provider in {"openai", "llama-cpp", "llamacpp", "openai-compatible"} and not args.base_url:
        raise RuntimeError("--provider openai/llama-cpp needs --base-url")
    if args.api_key_env and not (os.environ.get(args.api_key_env) or "").strip():
        raise RuntimeError(f"--api-key-env {args.api_key_env} is empty")


def _load_done(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {str(json.loads(line).get("id") or "") for line in path.open(encoding="utf-8")
            if line.strip()}


def _write_summaries(run_dir: Path, manifest: dict | None = None) -> dict:
    records = [json.loads(line) for line in (run_dir / "records.jsonl").open(encoding="utf-8")
               if line.strip()]
    summary = summarize(records)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (run_dir / "summary.md").write_text(render_markdown(summary, manifest), encoding="utf-8")
    return summary


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    args._limiter = RateLimiter(args.rpm)
    if args.smoke:
        _validate(args)
        from .smoke import run_smoke
        return run_smoke(args)

    if args.report_only:
        run_dir = Path(args.report_only)
        summary = _write_summaries(run_dir)
        print(json.dumps(summary, indent=2))
        return 0

    _validate(args)
    categories = [c.strip() for c in args.categories.split(",") if c.strip()]
    cases = load_cases(categories)
    selected = select_cases(
        cases, limit=args.limit, stratified=args.stratified,
        ids=[x for x in (args.ids or "").split(",") if x.strip()] or None,
        seed=args.seed,
    )
    if not selected:
        raise RuntimeError("no cases selected")

    run_id = args.run_id or f"bfcl-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    done = _load_done(records_path)
    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "categories": categories,
        "n_selected": len(selected),
        "selected_ids": [c.id for c in selected],
        "provider": args.provider, "model": args.model, "base_url": args.base_url,
        "api_key_env": args.api_key_env, "num_ctx": args.num_ctx,
        "num_predict": args.num_predict, "temperature": args.temperature,
        "max_steps": args.max_steps, "timeout": args.timeout,
        "prompt": args.prompt, "seed": args.seed, "rpm": args.rpm,
        "vision": bool(args.vision),
        "vision_tools": ["view_image"] if args.vision else [],
    }
    (out / "config.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    started = time.monotonic()
    for position, case in enumerate(selected, 1):
        if case.id in done:
            continue
        home = out / "sessions" / case.id.replace("/", "_")
        try:
            record = run_case(case, args, home)
            record["score"] = score_case(case, record["predicted_calls"])
        except Exception as exc:
            record = {
                "id": case.id, "category": case.category, "question": case.question,
                "gold": case.gold, "available_functions": [str(d.get("name")) for d in case.functions],
                "predicted_calls": [], "first_text": "", "final_answer": "",
                "step_limited": False, "unknown_tools": [],
                "tool_stats": {"calls": 0, "ok": 0, "failed": 0, "blocked": 0},
                "stats": {}, "prompt_variant": args.prompt,
                "score": {"valid": False, "error_type": "infra_failure", "detail": str(exc)[:300]},
            }
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        done.add(case.id)
        if not args.quiet:
            print(f"[{position}/{len(selected)}] {case.id} [{case.category}] -> "
                  f"{'VALID' if record['score']['valid'] else 'INVALID'} "
                  f"({record['score'].get('detail')}) ({time.monotonic() - started:.0f}s)",
                  flush=True)

    summary = _write_summaries(out, manifest)
    print(f"\nResults: {out}")
    print(json.dumps({k: summary[k] for k in (
        "n_scored", "accuracy", "per_category", "tool_hallucination_rate",
    )}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
