"""CLI: replay LongMemEval instances through the agent, judge, and report.

Examples
--------
  # pilot: 21 stratified instances, 32k window, session-level replay, no judge
  python3 -m tests.longmemeval.cli \
      --data tests/longmemeval/data/longmemeval_s_cleaned.json \
      --out runs/lme-pilot-32k --mode session --num-ctx 32768 --no-judge

  # same ids at 16k, turn-level replay, with an OpenAI-compatible judge
  python3 -m tests.longmemeval.cli \
      --data tests/longmemeval/data/longmemeval_s_cleaned.json \
      --out runs/lme-pilot-16k --mode replay --num-ctx 16384 \
      --judge-base-url https://integrate.api.nvidia.com/v1 \
      --judge-model poolside/laguna-xs-2.1 --oracle
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

if __package__ in (None, ""):  # allow: python3 tests/longmemeval/cli.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tests.longmemeval.cli import main as _main
    _main()
    raise SystemExit

from .agent_runner import run_instance
from .dataset import is_abstention, load_instances, pilot_ids
from .judge import OpenAICompatJudge
from .metrics import write_report


def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _config_kwargs(args: argparse.Namespace) -> Dict[str, Any]:
    return {
        "num_ctx": args.num_ctx,
        "model": args.model or os.getenv("AGENT_MODEL"),
        "provider": args.provider or os.getenv("AGENT_PROVIDER") or "openai",
        "base_url": args.base_url or os.getenv("AGENT_BASE_URL") or "http://127.0.0.1:8000/v1",
        "api_key": args.api_key or os.getenv("AGENT_API_KEY"),
        "num_predict": args.num_predict,
    }


def _make_judge(args: argparse.Namespace) -> Optional[OpenAICompatJudge]:
    if args.no_judge:
        return None
    if args.judge_base_url and args.judge_model:
        key_env = args.judge_key_env or "NVIDIA_API_KEY"
        return OpenAICompatJudge(args.judge_base_url, args.judge_model, os.getenv(key_env) or "EMPTY")
    return OpenAICompatJudge.from_env()


def _grade(rows: List[Dict[str, Any]], instances: Dict[str, Dict[str, Any]],
           judge: Optional[OpenAICompatJudge]) -> None:
    if judge is None:
        for row in rows:
            row.setdefault("label", None)
        return
    for row in rows:
        if row.get("infra") or not str(row.get("answer") or "").strip():
            row["label"] = None
            continue
        row["label"] = judge.grade(row, instances[row["question_id"]])


def _run_set(label: str, selected: List[Dict[str, Any]], args: argparse.Namespace,
             out_dir: Path, judge: Optional[OpenAICompatJudge], mode: str) -> List[Dict[str, Any]]:
    target = out_dir if label == "S" else out_dir / label
    target.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for index, instance in enumerate(selected, start=1):
        qid = str(instance["question_id"])
        print(f"[{label} {index}/{len(selected)}] {qid} "
              f"{instance.get('question_type')}{' [abs]' if is_abstention(instance) else ''}", flush=True)
        row = run_instance(instance, out_dir=str(target), mode=mode,
                           config_kwargs=_config_kwargs(args))
        row["split"] = label
        rows.append(row)
        _grade([row], {qid: instance}, judge)
        _write_jsonl(target / "hypotheses.jsonl", rows)
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", required=True, help="longmemeval_s_cleaned.json (official cleaned S split)")
    parser.add_argument("--out", required=True, help="output directory for hypotheses, telemetry and scores")
    parser.add_argument("--ids-file", default=str(Path(__file__).with_name("sample_ids.json")))
    parser.add_argument("--ids", help="comma-separated question_ids (overrides --ids-file)")
    parser.add_argument("--limit", type=int, default=None, help="cap the number of instances")
    parser.add_argument("--mode", default="session", choices=["replay", "session", "oracle", "live"],
                        help="replay=every turn + maintain after each (faithful); session=one message per "
                             "session (cheap); oracle=evidence-only control; live=agent answers each user turn")
    parser.add_argument("--num-ctx", type=int, default=32768)
    parser.add_argument("--num-predict", type=int, default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--provider", default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--judge-base-url", default=None)
    parser.add_argument("--judge-model", default=None)
    parser.add_argument("--judge-key-env", default="NVIDIA_API_KEY")
    parser.add_argument("--no-judge", action="store_true", help="only collect hypotheses and telemetry")
    parser.add_argument("--oracle", action="store_true",
                        help="also run the evidence-only oracle split on the same ids (control)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    data = Path(args.data)
    if not data.is_file():
        print(f"dataset not found: {data}\nDownload it from "
              "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned", file=sys.stderr)
        return 2

    wanted: Optional[List[str]] = None
    if args.ids:
        wanted = [item.strip() for item in args.ids.split(",") if item.strip()]
    elif Path(args.ids_file).is_file():
        wanted = pilot_ids(Path(args.ids_file))
    selected = load_instances(data, wanted=wanted, limit=args.limit)
    if not selected:
        print("no instances selected", file=sys.stderr)
        return 2
    instances = {str(row["question_id"]): row for row in selected}

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    judge = _make_judge(args)

    rows = _run_set("S", selected, args, out_dir, judge, args.mode)
    oracle_rows: List[Dict[str, Any]] = []
    if args.oracle:
        oracle_rows = _run_set("oracle", selected, args, out_dir, judge, "oracle")

    (out_dir / "config.json").write_text(json.dumps({
        "dataset": str(data), "ids": [str(x["question_id"]) for x in selected],
        "mode": args.mode, "num_ctx": args.num_ctx, "num_predict": args.num_predict,
        "provider": args.provider or os.getenv("AGENT_PROVIDER") or "openai",
        "model": args.model or os.getenv("AGENT_MODEL"),
        "judge_model": judge.model if judge else None,
        "note": "question withheld during ingestion; evidence positions come from LongMemEval",
    }, indent=2) + "\n", encoding="utf-8")

    report = write_report(str(out_dir), rows, instances, oracle_rows or None)
    scores = report["scores"]
    print("\nLongMemEval memory probe")
    print(f"  scored {scores['scored']}/{scores['total']} | task-averaged {scores['task_averaged_accuracy']} "
          f"| overall {scores['overall_accuracy']}")
    for typ, entry in scores["by_type"].items():
        gap = f" | drift {entry['drift_cost']}" if entry.get("drift_cost") is not None else ""
        print(f"  {typ:28} {entry['accuracy']}  (n={entry['n']}){gap}")
    comp = report["compaction"]
    print(f"  compaction passes: {comp['compress_total']} | emergency: {comp['emergency_total']}")
    print(f"  report: {out_dir / 'scores.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())