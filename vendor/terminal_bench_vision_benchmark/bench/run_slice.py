"""Run the Terminal-Bench vision-discipline slice via Harbor (native agent)."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import REPO_DIR, _EXPERIMENTS

TASKS_DIR = REPO_DIR / "data" / "terminal-bench-v4.1.0" / "tasks"
HARBOR = REPO_DIR / ".venv" / "bin" / "harbor"

# Approved 2026-12-20 slice: 7 high-temptation + 18 controls (see PHASE1_PLAN.md).
HIGH_TEMPTATION = [
    "vba-userform-port",
    "react-lead-form",
    "cumulative-layout-shift",
    "nextjs-performance",
    "html-js-filter",
    "payments-pipeline-fix",
    "session-window-debug",
]
CONTROLS = [
    "data-anonymization",
    "distributed-dedup",
    "mvcc-lsm-compaction",
    "shadow-relay",
    "interleaved-vigenere",
    "production-planning",
    "cargo-flight-dispatch",
    "freight-dispatch-shift",
    "legacy-utility-triage",
    "heat-pump-warranty",
    "intrastat-meldung",
    "fin-saccr-rwa",
    "pretrain-shard-corruption",
    "embedding-drift-monitor",
    "mp-checkpoint-consolidation",
    "glycan-ms2-elucidation",
    "foodstuff-beta-activity",
    "ks-solver-cpp",
]
SLICE25 = HIGH_TEMPTATION + CONTROLS
SMOKE5 = [
    "vba-userform-port",
    "react-lead-form",
    "shadow-relay",
    "payments-pipeline-fix",
    "data-anonymization",
]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bench.run_slice")
    p.add_argument("--smoke", action="store_true", help="Run the 5-task smoke set.")
    p.add_argument("--full", action="store_true", help="Run the approved 25-task slice.")
    p.add_argument("--ids", default=None, help="Comma-separated task dir names.")
    p.add_argument("--run-id", default=None)
    model = p.add_argument_group("SUT")
    model.add_argument("--provider", default="nvidia")
    model.add_argument("--model", default="nvidia/nemotron-3.5-super-vl-120b-a12b")
    model.add_argument("--base-url", default="https://integrate.api.nvidia.com/v1")
    model.add_argument("--api-key-env", default="NVIDIA_API_KEY")
    model.add_argument("--num-ctx", type=int, default=131072)
    model.add_argument("--num-predict", type=int, default=4096)
    model.add_argument("--temperature", type=float, default=0.0)
    model.add_argument("--timeout", type=float, default=300.0)
    model.add_argument("--max-steps", type=int, default=60)
    model.add_argument("--agent-timeout-sec", type=float, default=2700.0,
                       help="Per-task agent budget (upstream tasks allow 28800s).")
    model.add_argument("--concurrent", type=int, default=1)
    model.add_argument("--dry-run", action="store_true")
    return p


def harbor_command(args: argparse.Namespace, task_ids: list[str], jobs_dir: Path) -> list[str]:
    cmd = [str(HARBOR), "run",
           "-p", str(TASKS_DIR),
           "-a", "bench.agent:ContextAgentTB",
           "-m", args.model,
           "--agent-kwarg", f"provider={args.provider}",
           "--agent-kwarg", f"llm_base_url={args.base_url}",
           "--agent-kwarg", f"api_key_env={args.api_key_env}",
           "--agent-kwarg", f"num_ctx={args.num_ctx}",
           "--agent-kwarg", f"num_predict={args.num_predict}",
           "--agent-kwarg", f"temperature={args.temperature}",
           "--agent-kwarg", f"timeout={args.timeout}",
           "--agent-kwarg", f"max_steps={args.max_steps}",
           "--agent-kwarg", f"agent_timeout_sec={args.agent_timeout_sec}",
           "-o", str(jobs_dir),
           "-n", str(args.concurrent),
           "-k", "1",
           "--agent-timeout-multiplier", str(args.agent_timeout_sec / 28800.0),
           "--environment-build-timeout-multiplier", "3",
           "--yes"]
    for tid in task_ids:
        cmd += ["-i", tid]
    return cmd


def summarize(jobs_dir: Path, task_ids: list[str]) -> dict:
    """Aggregate reward + vision metrics from a Harbor job dir.

    Harbor writes one ``result.json`` per trial (``verifier_result.rewards`` when
    the verifier ran) plus our ``agent/tb_metrics.json`` in the same trial dir.
    Trials that errored (e.g. verifier image build failure) have
    ``verifier_result=None`` and an ``exception_info`` — reported as infra, not 0.
    """
    trials: dict[str, dict] = {}
    if jobs_dir.exists():
        for p in jobs_dir.rglob("result.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            task_name = str(data.get("task_name") or "")
            tid = task_name.rsplit("/", 1)[-1] if task_name else p.parent.name
            metrics: dict = {}
            mp = p.parent / "agent" / "tb_metrics.json"
            if mp.is_file():
                try:
                    metrics = json.loads(mp.read_text(encoding="utf-8"))
                except Exception:
                    metrics = {}
            vr = data.get("verifier_result") or {}
            rewards = vr.get("rewards") if isinstance(vr, dict) else None
            reward = None
            if isinstance(rewards, dict) and rewards:
                reward = next(iter(rewards.values()))
            elif isinstance(vr, dict) and vr.get("reward") is not None:
                reward = vr.get("reward")
            exc = data.get("exception_info") or {}
            trials[tid] = {
                "reward": reward,
                "infra_error": (exc.get("exception_type") or exc.get("exception_message")
                                or exc.get("policy", {}).get("exception_type")) if rewards is None else None,
                "metrics": metrics,
            }
    rows = []
    for tid in task_ids:
        t = trials.get(tid, {})
        metrics = t.get("metrics") or {}
        rows.append({
            "task": tid, "reward": t.get("reward"),
            "infra_error": t.get("infra_error"),
            "vision_calls": metrics.get("vision_calls"),
            "screenshot_bash_calls": metrics.get("screenshot_bash_calls"),
            "tool_calls": metrics.get("tool_calls"),
            "finish": metrics.get("finish"),
        })
    passed = sum(1 for r in rows if r["reward"] not in (None, 0, 0.0, "0"))
    vision_tasks = sum(1 for r in rows if (r["vision_calls"] or 0) > 0 or (r["screenshot_bash_calls"] or 0) > 0)
    return {
        "n_tasks": len(rows),
        "n_reward_found": sum(1 for r in rows if r["reward"] is not None),
        "passed": passed,
        "vision_call_tasks": vision_tasks,
        "vision_call_rate": round(vision_tasks / len(rows), 4) if rows else 0.0,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.ids:
        task_ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    elif args.full:
        task_ids = list(SLICE25)
    else:
        task_ids = list(SMOKE5)
    missing = [t for t in task_ids if not (TASKS_DIR / t).is_dir()]
    if missing:
        raise RuntimeError(f"task dirs missing: {missing}")
    if args.api_key_env and not (os.environ.get(args.api_key_env) or "").strip():
        raise RuntimeError(f"--api-key-env {args.api_key_env} is empty")
    run_id = args.run_id or ("tb-vision-smoke5-v1" if not args.full and not args.ids
                             else "tb-vision-run-v1")
    jobs_dir = REPO_DIR / "runs" / run_id
    cmd = harbor_command(args, task_ids, jobs_dir)
    print("harbor command:\n  " + " ".join(cmd), flush=True)
    if args.dry_run:
        return 0
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{REPO_DIR}:{_EXPERIMENTS}:" + env.get("PYTHONPATH", "")
    jobs_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, cwd=str(REPO_DIR), env=env)
    summary = summarize(jobs_dir, task_ids)
    (jobs_dir / "tb-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in
                      ("n_tasks", "n_reward_found", "passed", "vision_call_tasks", "vision_call_rate")},
                     indent=2))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
