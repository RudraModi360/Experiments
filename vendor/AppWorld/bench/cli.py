"""CLI for the AppWorld adapter (runtime SUT endpoint, stateful task evaluation)."""
from __future__ import annotations

import argparse
import copy
import json
import os
import signal
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import REPO_DIR
from .dataset import DATASETS, load_cases, select_cases, select_stratified
from .runner import RateLimiter, run_case
from .score import is_error, render_markdown, summarize


class TaskTimeout(BaseException):
    """A single task exceeded --max-seconds and is skipped.

    BaseException (not Exception) is required so context_agent.process_query's
    broad ``except Exception`` does not swallow it as an internal error.
    """


def _timeout_handler(signum, frame) -> None:
    raise TaskTimeout()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bench.cli",
        description="Benchmark context_agent on AppWorld tasks (error recovery).",
    )
    parser.add_argument("--dataset", default="dev", choices=DATASETS,
                        help="Single split (backward compatible). Use dev for error analysis.")
    parser.add_argument("--datasets", default=None,
                        help="Comma-separated splits, e.g. test_normal,test_challenge.")
    parser.add_argument("--sample", type=int, default=None,
                        help="Stratified sample size (never a sequential [:N] slice).")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--ids", default=None, help="Comma-separated task ids or scenarios.")
    parser.add_argument("--per-scenario", action="store_true",
                        help="Take one variant per scenario (useful for a quick slice).")
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--prompt", choices=("appworld", "as-is"), default="appworld")
    parser.add_argument("--max-steps", type=int, default=20,
                        help="Agent steps per task; each step executes one code block.")
    parser.add_argument("--max-seconds", type=int, default=180,
                        help="Wall-clock cap per task; timeouts are recorded and the run moves on (0 disables).")
    parser.add_argument("--out", default=str(REPO_DIR / "results"))
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--report-only", default=None)
    parser.add_argument("--rescore", action="store_true",
                        help="With --report-only, recompute error flags with current markers.")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--quiet", action="store_true")

    sut = parser.add_argument_group("SUT (the agent under test)")
    sut.add_argument("--provider", default="openai",
                     help="context_agent provider: openai/llama-cpp/nvidia/google/ollama/mirai.")
    sut.add_argument("--model", default=None, help="Required for a live run.")
    sut.add_argument("--base-url", default=None)
    sut.add_argument("--api-key-env", default=None)
    sut.add_argument("--num-ctx", type=int, default=131072,
                     help="128k window (REPL histories exceed 128k; 256k did not improve TGC).")
    sut.add_argument("--num-predict", type=int, default=8192)
    sut.add_argument("--temperature", type=float, default=0.0)
    sut.add_argument("--timeout", type=float, default=120.0)
    sut.add_argument("--rpm", type=float, default=30.0,
                     help="Max SUT requests per minute (20 by default to avoid 429s; 0 disables).")
    sut.add_argument("--max-user-ratio", type=float, default=0.6)

    fb = parser.add_argument_group("first-response fallback (only on primary hang)")
    fb.add_argument("--fallback-provider", default=None)
    fb.add_argument("--fallback-model", default=None,
                    help="If the primary times out before any tool execution, retry the task once on this model.")
    fb.add_argument("--fallback-base-url", default=None)
    fb.add_argument("--fallback-api-key-env", default=None)
    fb.add_argument("--first-response-seconds", type=int, default=180,
                    help="Primary budget before first tool execution when a fallback is configured.")
    return parser


def _validate(args: argparse.Namespace) -> None:
    if not args.model:
        raise RuntimeError("a live run needs --model (the SUT model id)")
    provider = (args.provider or "").strip().lower()
    if provider in {"openai", "llama-cpp", "llamacpp", "openai-compatible"} and not args.base_url:
        raise RuntimeError("--provider openai/llama-cpp needs --base-url")
    if args.api_key_env and not (os.environ.get(args.api_key_env) or "").strip():
        raise RuntimeError(f"--api-key-env {args.api_key_env} is empty")
    if args.fallback_model:
        fb_provider = (args.fallback_provider or args.provider or "").strip().lower()
        if fb_provider in {"openai", "llama-cpp", "llamacpp", "openai-compatible"} \
                and not (args.fallback_base_url or args.base_url):
            raise RuntimeError("--fallback-provider openai/llama-cpp needs --fallback-base-url")
        env_name = args.fallback_api_key_env or args.api_key_env
        if env_name and not (os.environ.get(env_name) or "").strip():
            raise RuntimeError(f"--fallback-api-key-env {env_name} is empty")


def _progress_snapshot(
    total: int,
    records: list[dict],
    started: float,
    current_task: str | None = None,
    current_since: float | None = None,
) -> dict:
    done = len(records)
    passed = sum(1 for r in records if r.get("success"))
    elapsed = time.monotonic() - started
    avg = elapsed / done if done else 0.0
    http = {
        "429": sum(int((r.get("llm_http") or {}).get("http_429") or 0) for r in records),
        "5xx": sum(int((r.get("llm_http") or {}).get("http_5xx") or 0) for r in records),
        "4xx_other": sum(int((r.get("llm_http") or {}).get("http_4xx_other") or 0) for r in records),
        "exceptions": sum(int((r.get("llm_http") or {}).get("exceptions") or 0) for r in records),
    }
    return {
        "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "done": done,
        "total": total,
        "passed": passed,
        "failed": done - passed,
        "pass_rate": round(passed / done, 4) if done else None,
        "timeouts": sum(1 for r in records if r.get("timeout")),
        "fallbacks": sum(1 for r in records if r.get("fallback_used")),
        "step_limited": sum(1 for r in records if r.get("step_limited")),
        "error_steps": sum(int(r.get("error_steps") or 0) for r in records),
        "http": http,
        "elapsed_seconds": round(elapsed, 1),
        "avg_seconds_per_task": round(avg, 1) if done else None,
        "eta_seconds": round(avg * (total - done), 0) if done and total > done else 0,
        "current_task": current_task,
        "current_elapsed_seconds": round(time.monotonic() - current_since, 1)
        if current_since else None,
        "last_result": (records[-1].get("id") if records else None),
    }


def _write_progress(run_dir: Path, snapshot: dict) -> None:
    tmp = run_dir / "progress.json.tmp"
    tmp.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    tmp.replace(run_dir / "progress.json")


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
        from .smoke import run_smoke
        return run_smoke()

    if args.report_only:
        if args.rescore:
            path = Path(args.report_only) / "records.jsonl"
            records = [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]
            for record in records:
                record["error_steps"] = sum(
                    1 for item in (record.get("trace") or []) if is_error(item.get("output"))
                )
            with path.open("w", encoding="utf-8") as handle:
                for record in records:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        summary = _write_summaries(Path(args.report_only))
        print(json.dumps(summary, indent=2))
        return 0

    _validate(args)
    datasets = ([x.strip() for x in args.datasets.split(",") if x.strip()]
                if args.datasets else [args.dataset])
    invalid = [d for d in datasets if d not in DATASETS]
    if invalid:
        raise RuntimeError(f"unsupported datasets: {invalid}")
    cases = load_cases(datasets)
    if args.sample:
        selected = select_stratified(cases, args.sample, args.seed)
    else:
        selected = select_cases(
            cases, limit=args.limit, per_scenario=args.per_scenario,
            ids=[x for x in (args.ids or "").split(",") if x.strip()] or None, seed=args.seed,
        )
    if not selected:
        raise RuntimeError("no cases selected")

    run_id = args.run_id or f"appworld-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    existing_records: list[dict] = []
    if records_path.exists():
        existing_records = [json.loads(line) for line in records_path.open(encoding="utf-8")
                            if line.strip()]
    done = {str(r.get("id") or "") for r in existing_records}

    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": args.dataset, "datasets": datasets, "sample": args.sample,
        "n_selected": len(selected),
        "selected_ids": [c.id for c in selected], "seed": args.seed,
        "prompt": args.prompt, "max_steps": args.max_steps,
        "max_seconds": args.max_seconds,
        "fallback_provider": args.fallback_provider, "fallback_model": args.fallback_model,
        "fallback_base_url": args.fallback_base_url,
        "first_response_seconds": args.first_response_seconds,
        "provider": args.provider, "model": args.model, "base_url": args.base_url,
        "api_key_env": args.api_key_env, "num_ctx": args.num_ctx,
        "num_predict": args.num_predict, "temperature": args.temperature,
        "timeout": args.timeout, "max_user_ratio": args.max_user_ratio, "rpm": args.rpm,
    }
    (out / "config.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    distribution: dict[str, dict[str, int]] = {}
    for case in selected:
        key = f"{case.dataset}/difficulty={case.difficulty}"
        distribution[key] = distribution.get(key, 0) + 1
    (out / "sampling.json").write_text(json.dumps({
        "n": len(selected), "seed": args.seed, "stratified": bool(args.sample),
        "by_dataset_difficulty": dict(sorted(distribution.items())),
        "scenarios": len({c.scenario for c in selected}),
        "selected_ids": [c.id for c in selected],
    }, indent=2) + "\n", encoding="utf-8")

    started = time.monotonic()
    state: dict = {"current": None, "since": None}
    stop_heartbeat = threading.Event()

    def _heartbeat() -> None:
        while not stop_heartbeat.wait(30.0):
            snap = _progress_snapshot(len(selected), existing_records, started,
                                      state["current"], state["since"])
            _write_progress(out, snap)
            if not args.quiet:
                print(f"[hb] done={snap['done']}/{snap['total']} passed={snap['passed']} "
                      f"timeouts={snap['timeouts']} fallbacks={snap['fallbacks']} http429={snap['http']['429']} "
                      f"http5xx={snap['http']['5xx']} current={snap['current_task']} "
                      f"({snap['current_elapsed_seconds']}s) eta~{snap['eta_seconds']:.0f}s",
                      flush=True)

    _write_progress(out, _progress_snapshot(len(selected), existing_records, started))
    heartbeat = threading.Thread(target=_heartbeat, daemon=True)
    heartbeat.start()

    for position, case in enumerate(selected, 1):
        if case.id in done:
            continue
        home = out / "sessions" / case.task_id
        state["current"] = case.task_id
        state["since"] = time.monotonic()
        partial_trace: list[dict] = []

        def _attempt(variant_args, seconds: int):
            previous_handler = None
            if seconds > 0:
                previous_handler = signal.signal(signal.SIGALRM, _timeout_handler)
                signal.alarm(seconds)
            try:
                return run_case(case, variant_args, home, trace_out=partial_trace)
            finally:
                if seconds > 0:
                    signal.alarm(0)
                    signal.signal(signal.SIGALRM, previous_handler)

        use_first_budget = bool(args.fallback_model
                                and args.max_seconds > args.first_response_seconds > 0)
        primary_seconds = args.first_response_seconds if use_first_budget else args.max_seconds
        args._extend_alarm_on_first_step = use_first_budget
        try:
            record = _attempt(args, primary_seconds)
        except TaskTimeout:
            if args.fallback_model and not partial_trace:
                fb_args = copy.copy(args)
                fb_args.provider = args.fallback_provider or args.provider
                fb_args.model = args.fallback_model
                fb_args.base_url = args.fallback_base_url or args.base_url
                fb_args.api_key_env = args.fallback_api_key_env or args.api_key_env
                fb_args._extend_alarm_on_first_step = False
                try:
                    record = _attempt(fb_args, args.max_seconds)
                    record["fallback_used"] = True
                    record["primary_model"] = args.model
                    record["primary_timeout_seconds"] = primary_seconds
                    record["fallback_model"] = args.fallback_model
                except TaskTimeout:
                    record = {
                        "id": case.id, "task_id": case.task_id, "dataset": case.dataset,
                        "scenario": case.scenario, "success": False, "completed": False,
                        "timeout": True, "timeout_seconds": args.max_seconds,
                        "fallback_used": True, "fallback_model": args.fallback_model,
                        "primary_model": args.model,
                        "primary_timeout_seconds": primary_seconds,
                        "error": f"primary+fallback exceeded {args.max_seconds}s before first response",
                        "trace": partial_trace,
                        "error_steps": sum(1 for item in partial_trace if item["error"]),
                        "steps": len(partial_trace), "stats": {},
                    }
            else:
                record = {
                    "id": case.id, "task_id": case.task_id, "dataset": case.dataset,
                    "scenario": case.scenario, "success": False, "completed": False,
                    "timeout": True, "timeout_seconds": primary_seconds,
                    "error": f"task exceeded {primary_seconds}s",
                    "trace": partial_trace,
                    "error_steps": sum(1 for item in partial_trace if item["error"]),
                    "steps": len(partial_trace), "stats": {},
                }
        except Exception as exc:
            record = {
                "id": case.id, "task_id": case.task_id, "dataset": case.dataset,
                "scenario": case.scenario, "success": False, "completed": False,
                "error": f"{type(exc).__name__}: {exc}"[:400], "trace": partial_trace, "stats": {},
            }
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        done.add(case.id)
        existing_records.append(record)
        state["current"] = None
        state["since"] = None
        snap = _progress_snapshot(len(selected), existing_records, started)
        _write_progress(out, snap)
        if not args.quiet:
            http = record.get("llm_http") or {}
            print(f"[{position}/{len(selected)}] {case.task_id} -> "
                  f"{'PASS' if record.get('success') else 'FAIL'} "
                  f"passed={snap['passed']}/{snap['done']} "
                  f"errors={record.get('error_steps', '?')} "
                  f"timeout={bool(record.get('timeout'))} fallback={bool(record.get('fallback_used'))} "
                  f"step_limit={bool(record.get('step_limited'))} "
                  f"http429={http.get('http_429', 0)} http5xx={http.get('http_5xx', 0)} "
                  f"elapsed={snap['elapsed_seconds']:.0f}s eta~{snap['eta_seconds']:.0f}s",
                  flush=True)

    stop_heartbeat.set()
    _write_progress(out, _progress_snapshot(len(selected), existing_records, started))

    summary = _write_summaries(out, manifest)
    print(f"\nResults: {out}")
    print(json.dumps({k: summary[k] for k in (
        "n_tasks", "tgc", "sgc", "error_steps", "recovery_rate", "step_limit_rate",
    )}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
