"""CLI: SWE-bench Verified instances through context_agent + tracker audit."""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import RESULTS_DIR
from .dataset import load_cases, select_cases
from .materialize import materialize
from .runner import RateLimiter, run_case
from .score import render_markdown, summarize


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m sbench.cli",
        description="Test output clearing & file tracker sync on SWE-bench Verified.",
    )
    p.add_argument("--repo", default="psf/requests")
    p.add_argument("--n", type=int, default=5)
    p.add_argument("--seed", type=int, default=1234)
    p.add_argument("--ids", default=None, help="Comma-separated instance_ids.")
    p.add_argument("--out", default=str(RESULTS_DIR))
    p.add_argument("--run-id", default=None)
    p.add_argument("--no-run-tests", action="store_true", help="Skip FAIL_TO_PASS verification.")
    p.add_argument("--quiet", action="store_true")

    sut = p.add_argument_group("SUT (the agent under test)")
    sut.add_argument("--provider", default="nvidia")
    sut.add_argument("--model", default="thinkingmachines/inkling-2-small")
    sut.add_argument("--base-url", default="https://integrate.api.nvidia.com/v1/chat/completions")
    sut.add_argument("--api-key-env", default="NVIDIA_API_KEY")
    sut.add_argument("--num-ctx", type=int, default=131072)
    sut.add_argument("--num-predict", type=int, default=8192)
    sut.add_argument("--temperature", type=float, default=0.0)
    sut.add_argument("--max-steps", type=int, default=40)
    sut.add_argument("--timeout", type=float, default=300.0)
    sut.add_argument("--rpm", type=float, default=8.0)
    sut.add_argument("--test-timeout", type=float, default=600.0)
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
    args.run_tests = not args.no_run_tests
    if args.api_key_env and not (os.environ.get(args.api_key_env) or "").strip():
        raise RuntimeError(f"--api-key-env {args.api_key_env} is empty")

    ids = [x.strip() for x in (args.ids or "").split(",") if x.strip()] or None
    cases = load_cases(None if ids else args.repo)
    selected = select_cases(cases, n=None if ids else args.n, seed=args.seed, ids=ids)
    if not selected:
        raise RuntimeError("no cases selected")

    run_id = args.run_id or f"swe-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    done = _load_done(records_path)
    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repo": args.repo, "n_selected": len(selected),
        "selected_ids": [c.id for c in selected],
        "provider": args.provider, "model": args.model, "base_url": args.base_url,
        "api_key_env": args.api_key_env, "num_ctx": args.num_ctx,
        "num_predict": args.num_predict, "temperature": args.temperature,
        "max_steps": args.max_steps, "timeout": args.timeout, "rpm": args.rpm,
        "seed": args.seed, "run_tests": args.run_tests,
    }
    (out / "config.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    started = time.monotonic()
    for position, case in enumerate(selected, 1):
        if case.id in done:
            continue
        home = out / "sessions" / case.id
        workspace = out / "workspaces" / case.id
        try:
            materialize(case, workspace)
            record = run_case(case, args, home, workspace)
        except Exception as exc:
            record = {
                "id": case.id, "repo": case.repo, "difficulty": case.difficulty,
                "error_type": "infra_failure",
                "error_detail": f"{type(exc).__name__}: {exc}"[:500],
                "resolved": False,
            }
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        done.add(case.id)
        if not args.quiet:
            a = record.get("audit") or {}
            print(f"[{position}/{len(selected)}] {case.id} resolved={record.get('resolved')} "
                  f"sync={a.get('sync_rate')} tracked={a.get('tracked_files')} "
                  f"cleared={a.get('n_cleared_outputs')} stale={a.get('n_stale_marked_outputs')} "
                  f"err={record.get('error_type')} ({time.monotonic() - started:.0f}s)", flush=True)

    summary = _write_summaries(out, manifest)
    print(f"\nResults: {out}")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
