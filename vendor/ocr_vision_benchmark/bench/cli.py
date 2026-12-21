"""CLI for the OCR capability benchmark (natural view_image mode)."""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import REPO_DIR
from .runner import RateLimiter, load_cases, run_case
from .score import score_case, summarize
from .smoke import SMOKE_IDS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bench.cli",
        description="Test context_agent OCR capability (OCRBench/DocVQA/ChartQA slice30).")
    parser.add_argument("--ids", default=None, help="Comma-separated case ids (subset of slice30).")
    parser.add_argument("--out", default=str(REPO_DIR / "results"))
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--report-only", default=None)
    parser.add_argument("--rescore", action="store_true",
                        help="With --report-only: recompute scores from saved predictions.")
    parser.add_argument("--smoke", action="store_true", help="Run the fixed 4-case smoke set.")
    parser.add_argument("--quiet", action="store_true")

    sut = parser.add_argument_group("SUT (the agent under test)")
    sut.add_argument("--provider", default="nvidia")
    sut.add_argument("--model", default=None, help="Required for a live run.")
    sut.add_argument("--base-url", default="https://integrate.api.nvidia.com/v1")
    sut.add_argument("--api-key-env", default="NVIDIA_API_KEY")
    sut.add_argument("--num-ctx", type=int, default=131072)
    sut.add_argument("--num-predict", type=int, default=8192)
    sut.add_argument("--temperature", type=float, default=0.0)
    sut.add_argument("--max-steps", type=int, default=15)
    sut.add_argument("--timeout", type=float, default=300.0)
    sut.add_argument("--rpm", type=float, default=20.0)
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
    # last record per id wins (resume retries)
    by_id: dict[str, dict] = {}
    for r in records:
        by_id[str(r.get("id"))] = r
    summary = summarize(list(by_id.values()))
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    lines = ["# OCR capability — context_agent", ""]
    if manifest:
        lines.append(f"- SUT: `{manifest.get('provider')}` / `{manifest.get('model')}` @ `{manifest.get('base_url')}`")
        lines.append(f"- Sample: {manifest.get('n_selected')} · max_steps={manifest.get('max_steps')}")
    lines += ["", f"Scored: {summary.get('n_scored')} · accuracy: {summary.get('accuracy')} "
              f"({summary.get('correct')} correct) · DocVQA mean ANLS: {summary.get('docvqa_mean_anls')}", ""]
    lines.append("| source | n | correct | accuracy |")
    lines.append("|---|---:|---:|---:|")
    for src, row in sorted((summary.get("per_source") or {}).items()):
        lines.append(f"| {src} | {row['n']} | {row['correct']} | {row['accuracy']} |")
    lines += ["",
              f"- view_image used on {summary.get('view_image_rate')} of tasks · "
              f"vision_rejected tasks: {summary.get('vision_rejected')}",
              f"- errors: {summary.get('errors')}"]
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    args._limiter = RateLimiter(args.rpm)
    if args.report_only:
        run_dir = Path(args.report_only)
        if args.rescore:
            records = [json.loads(line) for line in (run_dir / "records.jsonl").open(encoding="utf-8")
                       if line.strip()]
            for r in records:
                if r.get("score", {}).get("error_type") != "infra_failure":
                    r["score"] = score_case(str(r.get("source")), str(r.get("predicted") or ""),
                                            list(r.get("answers") or []))
            (run_dir / "records.jsonl").write_text(
                "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        summary = _write_summaries(run_dir)
        print(json.dumps(summary, indent=2))
        return 0

    _validate(args)
    all_cases = load_cases()
    if args.smoke:
        wanted = set(SMOKE_IDS)
        selected = [c for c in all_cases if c["id"] in wanted]
        default_run = "smoke4-nemotron-v1"
    elif args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        selected = [c for c in all_cases if c["id"] in wanted]
        default_run = "ocr30-nemotron-v1"
    else:
        selected = all_cases
        default_run = "ocr30-nemotron-v1"
    if not selected:
        raise RuntimeError("no cases selected")

    run_id = args.run_id or default_run
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    done = _load_done(records_path)
    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "n_selected": len(selected),
        "selected_ids": [c["id"] for c in selected],
        "provider": args.provider, "model": args.model, "base_url": args.base_url,
        "api_key_env": args.api_key_env, "num_ctx": args.num_ctx,
        "num_predict": args.num_predict, "temperature": args.temperature,
        "max_steps": args.max_steps, "timeout": args.timeout, "rpm": args.rpm,
        "mode": "natural-view_image",
    }
    (out / "config.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    started = time.monotonic()
    for position, case in enumerate(selected, 1):
        if case["id"] in done:
            continue
        home = out / "sessions" / case["id"]
        try:
            record = run_case(case, args, home)
            record["score"] = score_case(case["source"], record["predicted"], case["answers"])
        except Exception as exc:
            record = {
                "id": case["id"], "source": case["source"], "category": case["category"],
                "question": case["question"], "answers": case["answers"], "image": case["image"],
                "predicted": "", "view_image_calls": [], "vision_rejected": False,
                "agent_error": f"{type(exc).__name__}: {exc}"[:300],
                "score": {"valid": False, "error_type": "infra_failure",
                          "detail": str(exc)[:200]},
            }
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        done.add(case["id"])
        if not args.quiet:
            print(f"[{position}/{len(selected)}] {case['id']} [{case['source']}/{case['category']}] "
                  f"-> {'VALID' if record['score']['valid'] else 'INVALID'} "
                  f"({record['score'].get('detail')}) view_image={len(record.get('view_image_calls') or [])} "
                  f"rej={record.get('vision_rejected')} pred={str(record.get('predicted'))[:60]!r} "
                  f"({time.monotonic() - started:.0f}s)", flush=True)

    summary = _write_summaries(out, manifest)
    print(f"\nResults: {out}")
    print(json.dumps({k: summary[k] for k in (
        "n_scored", "accuracy", "correct", "per_source", "docvqa_mean_anls",
        "view_image_rate", "vision_rejected")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
