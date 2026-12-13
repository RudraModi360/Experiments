"""CLI for the JSONSchemaBench adapter (runtime SUT endpoint, deterministic validation)."""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import REPO_DIR
from .dataset import DEFAULT_CONFIGS, load_cases, select_cases
from .runner import RateLimiter, run_case
from .validate import render_markdown, summarize, validate_instance


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bench.cli",
        description="Test context_agent's JSON Schema adherence on JSONSchemaBench.",
    )
    parser.add_argument("--configs", default=",".join(DEFAULT_CONFIGS))
    parser.add_argument("--split", default="test")
    parser.add_argument("--ids", default=None, help="Comma-separated unique_ids or full ids.")
    parser.add_argument("--stratified", type=int, default=None, help="N schemas per config.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--mode", choices=("tool", "text"), default="tool",
                        help="tool: schema as one tool's parameters; text: schema in prompt.")
    parser.add_argument("--prompt", choices=("as-is", "discipline"), default="as-is")
    parser.add_argument("--check-formats", action="store_true",
                        help="Also check `format` keywords (off by default, as in JSON Schema).")
    parser.add_argument("--out", default=str(REPO_DIR / "results"))
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--report-only", default=None)
    parser.add_argument("--rescore", action="store_true",
                        help="With --report-only, revalidate with current validator/settings.")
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
        from .smoke import run_smoke
        return run_smoke()

    if args.report_only:
        run_dir = Path(args.report_only)
        if args.rescore:
            path = run_dir / "records.jsonl"
            from .dataset import is_object_schema
            records = [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]
            for record in records:
                if record.get("mode") == "tool" and record.get("tool_calls"):
                    wrapped = not is_object_schema(record.get("schema"))
                    raw = record["tool_calls"][0].get("arguments")
                    if wrapped and isinstance(raw, dict):
                        raw = raw.get("value")
                    record["wrapped"] = wrapped
                    record["raw_instance"] = raw
                record["validation"] = validate_instance(
                    record["schema"], record.get("raw_instance"),
                    check_formats=args.check_formats,
                )
            with path.open("w", encoding="utf-8") as handle:
                for record in records:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        summary = _write_summaries(run_dir)
        print(json.dumps(summary, indent=2))
        return 0

    _validate(args)
    configs = [c.strip() for c in args.configs.split(",") if c.strip()]
    cases = load_cases(configs, args.split)
    selected = select_cases(
        cases, limit=args.limit, stratified=args.stratified,
        ids=[x for x in (args.ids or "").split(",") if x.strip()] or None,
        seed=args.seed,
    )
    if not selected:
        raise RuntimeError("no cases selected")

    run_id = args.run_id or f"jsonschema-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "records.jsonl"
    instances_path = out / "instances.jsonl"
    done = _load_done(records_path)
    manifest = {
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "configs": configs, "split": args.split,
        "n_selected": len(selected), "selected_ids": [c.id for c in selected],
        "mode": args.mode, "prompt": args.prompt, "check_formats": bool(args.check_formats),
        "provider": args.provider, "model": args.model, "base_url": args.base_url,
        "api_key_env": args.api_key_env, "num_ctx": args.num_ctx,
        "num_predict": args.num_predict, "temperature": args.temperature,
        "max_steps": args.max_steps, "timeout": args.timeout, "seed": args.seed,
        "rpm": args.rpm,
    }
    (out / "config.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    started = time.monotonic()
    for position, case in enumerate(selected, 1):
        if case.id in done:
            continue
        home = out / "sessions" / case.uid.replace("/", "_")
        try:
            record = run_case(case, args, home)
            record["validation"] = validate_instance(
                case.schema, record.get("raw_instance"), check_formats=args.check_formats,
            )
        except Exception as exc:
            record = {
                "id": case.id, "uid": case.uid, "config": case.config, "split": case.split,
                "schema": case.schema, "mode": args.mode,
                "validation": {"valid": False, "error_type": "infra_failure",
                               "error": str(exc)[:400], "validator": None},
                "stats": {},
            }
        with records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        with instances_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"id": case.id, "instance": record.get("raw_instance"),
                                     "valid": record["validation"]["valid"]}, ensure_ascii=False) + "\n")
        done.add(case.id)
        if not args.quiet:
            print(f"[{position}/{len(selected)}] {case.id} -> "
                  f"{'VALID' if record['validation']['valid'] else 'INVALID'} "
                  f"({record['validation']['error_type']}) ({time.monotonic() - started:.0f}s)",
                  flush=True)

    summary = _write_summaries(out, manifest)
    print(f"\nResults: {out}")
    print(json.dumps({k: summary[k] for k in (
        "n_scored", "accuracy", "per_config", "errors", "parse_failure_rate",
    )}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
