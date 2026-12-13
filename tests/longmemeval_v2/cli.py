"""CLI: ingest one LongMemEval-V2 haystack into the agent, then score the questions.

    python3 -m tests.longmemeval_v2.cli \
        --data tests/longmemeval_v2/data \
        --out runs/lmev2-32k-pilot \
        --domain enterprise --tier small \
        --num-ctx 32768 \
        --model poolside/laguna-xs-2.1 \
        --base-url https://integrate.api.nvidia.com/v1 \
        --judge-base-url https://integrate.api.nvidia.com/v1 \
        --judge-model thinkingmachines/inkling-2-small

``--skip-ingest`` reuses an already-built memory directory, so the questions can
be re-asked (or re-judged) without paying for the ingest again.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

if __package__ in (None, ""):  # allow: python3 tests/longmemeval_v2/cli.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tests.longmemeval_v2.cli import main as _main
    _main()
    raise SystemExit

from . import dataset, ratelimit
from .agent_runner import MemoryBuilder, QuestionRunner
from .judge import build as build_judge
from .log import QUIET, STATS, Heartbeat, log
from .metrics import print_summary, score_records_with_judge, write_report

DEFAULT_MODEL = "poolside/laguna-xs-2.1"
DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_JUDGE_MODEL = "thinkingmachines/inkling-2-small"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    # data
    parser.add_argument("--data", required=True, help="dataset root holding questions.jsonl")
    parser.add_argument("--out", required=True, help="run directory")
    parser.add_argument("--domain", default="enterprise", choices=list(dataset.DOMAINS))
    parser.add_argument("--tier", default="small", choices=list(dataset.TIERS))
    parser.add_argument("--ids", help="comma-separated question ids (overrides --ids-file)")
    parser.add_argument("--ids-file", default=str(Path(__file__).with_name("sample_ids.json")))
    parser.add_argument("--limit", type=int, default=None,
                        help="cap the number of questions (first N of the selection)")
    parser.add_argument("--stratified", type=int, default=None,
                        help="pick this many questions spread over all five abilities")
    parser.add_argument("--seed", type=int, default=20261206)

    # ingestion
    parser.add_argument("--skip-ingest", action="store_true",
                        help="reuse --out/memory/<domain> built by an earlier run")
    parser.add_argument("--haystack-limit", type=int, default=None,
                        help="ingest only the first N trajectories of the haystack")
    parser.add_argument("--render", default="structured",
                        choices=["verbatim", "clip", "structured"],
                        help="how much of each state's accessibility tree is ingested")
    parser.add_argument("--state-max-chars", type=int, default=4000,
                        help="per-state accessibility-tree budget (clip/structured)")
    parser.add_argument("--note-digest-every", type=int, default=5,
                        help="ask the agent to save_note every N trajectories (0 disables). "
                             "The digest evidence is inline, so smaller groups keep the "
                             "prompt under the spill threshold.")
    parser.add_argument("--isolation", default="isolated", choices=["isolated", "shared"],
                        help="isolated copies the built session per question (default); "
                             "shared reuses one agent for every question")
    parser.add_argument("--log-every", type=int, default=25, metavar="N",
                        help="ingest progress line every N states (0 disables)")
    parser.add_argument("--heartbeat", type=float, default=30.0, metavar="S",
                        help="status line every S seconds while a call is in flight")
    parser.add_argument("--rpm", type=float, default=20.0,
                        help="hard ceiling on outbound LLM requests per minute (0 disables)")

    # model under test
    parser.add_argument("--num-ctx", type=int, default=32768)
    parser.add_argument("--num-predict", type=int, default=None)
    parser.add_argument("--model", default=None, help=f"default {DEFAULT_MODEL}")
    parser.add_argument("--provider", default=None)
    parser.add_argument("--base-url", default=None, help=f"default {DEFAULT_BASE_URL}")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--max-steps", type=int, default=35,
                        help="agent step budget for one ANSWER turn (default 35: a 10-step "
                             "cap truncated every answer mid-search in the pilot)")
    parser.add_argument("--digest-max-steps", type=int, default=None,
                        help="step budget for note-digest turns (default 3x --max-steps). "
                             "Digests write many save_note calls and truncate at a small budget.")

    # judge
    parser.add_argument("--judge-base-url", default=None)
    parser.add_argument("--judge-model", default=None)
    parser.add_argument("--judge-key-env", default="NVIDIA_API_KEY")
    parser.add_argument("--no-judge", action="store_true",
                        help="score deterministically only; abstention/gotchas stay unscored")
    parser.add_argument("--no-box-repair", action="store_true",
                        help="disable the final-answer pass that recovers a \\boxed{} "
                             "when a turn ends mid-tool-call (useful for A/B)")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--show-context", action="store_true")
    parser.add_argument("--show-tools", action="store_true")
    return parser


def _model_kwargs(args: argparse.Namespace) -> Dict[str, Any]:
    return {
        "num_ctx": args.num_ctx,
        "num_predict": args.num_predict,
        "max_steps": args.max_steps,
        "model": args.model or os.getenv("AGENT_MODEL") or DEFAULT_MODEL,
        "provider": args.provider or os.getenv("AGENT_PROVIDER") or "openai",
        "base_url": args.base_url or os.getenv("AGENT_BASE_URL") or DEFAULT_BASE_URL,
        "api_key": args.api_key or os.getenv("AGENT_API_KEY") or os.getenv("NVIDIA_API_KEY"),
        "show_context": bool(args.show_context),
        "show_tools": bool(args.show_tools),
    }


def _load_questions(args: argparse.Namespace) -> List[Dict[str, Any]]:
    data_root = Path(args.data)
    questions_path = data_root / "questions.jsonl"
    if not questions_path.is_file():
        print(f"dataset not found: {questions_path}\nRun "
              f"python3 -m tests.longmemeval_v2.download --data {data_root}",
              file=sys.stderr)
        raise SystemExit(2)
    questions = dataset.read_jsonl(questions_path)
    if args.domain:
        questions = [q for q in questions if str(q.get("domain")) == args.domain]

    ids: Optional[List[str]] = None
    if args.ids:
        ids = [i.strip() for i in args.ids.split(",") if i.strip()]
    elif Path(args.ids_file).is_file():
        ids = dataset.pilot_ids(Path(args.ids_file))
    if ids:
        selected = dataset.select_questions(questions, ids=ids)
    elif args.stratified:
        selected = dataset.stratified(questions, args.stratified, seed=args.seed)
    else:
        selected = dataset.select_questions(questions, limit=args.limit)
    if args.limit and (ids or args.stratified):
        selected = selected[: args.limit]
    return selected


def _load_trajectories(args: argparse.Namespace, questions: List[Dict[str, Any]]
                       ) -> List[Dict[str, Any]]:
    data_root = Path(args.data)
    trajectories_path = data_root / "trajectories.jsonl"
    if not trajectories_path.is_file():
        print(f"trajectories not found: {trajectories_path}", file=sys.stderr)
        raise SystemExit(2)
    haystack = dataset.load_haystack(data_root / "haystacks" / f"lme_v2_{args.tier}.json",
                                     args.tier)
    wanted: List[str] = []
    seen = set()
    for question in questions:
        for trajectory_id in haystack.get(str(question.get("id")), []):
            if trajectory_id not in seen:
                seen.add(trajectory_id)
                wanted.append(trajectory_id)
    if args.haystack_limit:
        wanted = wanted[: args.haystack_limit]
    log("data", f"loading {len(wanted)} trajectories for {len(questions)} questions"
                + (f" (capped at {args.haystack_limit})" if args.haystack_limit else ""))
    found: Dict[str, Dict[str, Any]] = {}
    for trajectory in dataset.iter_trajectories(trajectories_path, set(wanted)):
        found[str(trajectory.get("id"))] = trajectory
    missing = [i for i in wanted if i not in found]
    if missing:
        log("data", f"WARNING {len(missing)} trajectory ids not found in the pool "
                    f"(e.g. {missing[:3]})")
    return [found[i] for i in wanted if i in found]


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    global QUIET
    QUIET = bool(args.quiet)
    from . import log as log_mod
    log_mod.QUIET = QUIET

    out_dir = Path(args.out).resolve()
    if not out_dir.is_absolute() or str(Path(args.out)) != str(out_dir):
        log("run", f"resolved --out to {out_dir} (a relative out_dir would "
                   f"re-root every agent home after os.chdir)")
    out_dir.mkdir(parents=True, exist_ok=True)
    ratelimit.configure(args.rpm)
    heartbeat = Heartbeat(STATS, interval=args.heartbeat).start()

    model_kwargs = _model_kwargs(args)
    questions = _load_questions(args)
    if not questions:
        print("no questions selected", file=sys.stderr)
        return 2
    log("run", f"start | domain={args.domain} tier={args.tier} questions={len(questions)} "
               f"window={args.num_ctx} model={model_kwargs['model']} "
               f"judge={'disabled' if args.no_judge else args.judge_model} "
               f"render={args.render} state_max_chars={args.state_max_chars} "
               f"digest_every={args.note_digest_every} isolation={args.isolation} "
               f"rpm={args.rpm:g} out={out_dir}")
    log("run", " ".join(f"{q.get('id')}({dataset.category_of(q)})" for q in questions))

    trajectories = _load_trajectories(args, questions)

    builder = MemoryBuilder(
        out_dir=out_dir, domain=args.domain, tier=args.tier,
        render_mode=args.render, state_max_chars=args.state_max_chars,
        note_digest_every=args.note_digest_every, log_every=args.log_every,
        question_count=len(questions), max_steps=args.max_steps,
        digest_max_steps=args.digest_max_steps or args.max_steps * 3,
        config_kwargs=dict(model_kwargs))
    ingest: Dict[str, Any] = {}
    memory_dir = out_dir / "memory" / args.domain / "sessions"
    if args.skip_ingest:
        report_path = out_dir / "memory_report.json"
        if report_path.is_file():
            ingest = json.loads(report_path.read_text(encoding="utf-8"))
            log("run", f"reusing built memory from {report_path}")
        elif any(memory_dir.glob("*/state.json")):
            # Reuse the on-disk session even when the report is missing; rebuild
            # the fields the report is expected to carry from the snapshot.
            snap_path = sorted(p for p in memory_dir.glob("*/state.json"))[-1]
            state = json.loads(snap_path.read_text(encoding="utf-8"))["state"]
            ingest = {
                "domain": args.domain, "tier": args.tier,
                "trajectories": state.get("archived_turns"),
                "final_state": {
                    "notes": len(state.get("notes") or {}),
                    "notes_chars": sum(len(k) + len(v) for k, v in (state.get("notes") or {}).items()),
                    "summary_chars": len(state.get("summary") or ""),
                    "episodic_entries": len(state.get("episodic") or []),
                    "archive_index_rows": len(state.get("archive_index") or []),
                    "archived_turns": state.get("archived_turns"),
                },
                "reused_without_report": str(snap_path),
            }
            log("run", f"reusing built memory from {snap_path} "
                       f"(notes={ingest['final_state']['notes']}, "
                       f"archived={ingest['final_state']['archived_turns']})")
        else:
            print(f"--skip-ingest given but no memory under {memory_dir}; run the ingest first",
                  file=sys.stderr)
            return 2
    else:
        ingest = builder.build(trajectories)

    judge = None
    if not args.no_judge:
        try:
            judge = build_judge(args.judge_base_url or os.getenv("LMEV2_JUDGE_BASE_URL"),
                                args.judge_model or os.getenv("LMEV2_JUDGE_MODEL")
                                or DEFAULT_JUDGE_MODEL, args.judge_key_env)
        except RuntimeError as exc:
            print(f"[warn] {exc}; abstention/gotchas questions will stay unscored",
                  file=sys.stderr)

    # Only the keys QuestionRunner accepts; the shared builder Config carries the
    # display flags that do not belong to a per-question runner.
    runner_kwargs = {key: model_kwargs[key] for key in
                     ("num_ctx", "num_predict", "max_steps", "model", "provider",
                      "base_url", "api_key")}
    runner_kwargs.update({"isolation": args.isolation, "log_every": args.log_every,
                          "box_repair": not args.no_box_repair})
    records: List[Dict[str, Any]] = []
    for index, question in enumerate(questions, start=1):
        runner = QuestionRunner(builder=builder, out_dir=out_dir, index=index,
                                total=len(questions), **runner_kwargs)
        records.append(runner.run(question))

    by_id = {str(q.get("id")): q for q in questions}
    records = score_records_with_judge(records, judge, by_id)

    config = {
        "dataset": str(Path(args.data)), "domain": args.domain, "tier": args.tier,
        "out_dir": str(out_dir), "window": args.num_ctx, "model": model_kwargs["model"],
        "base_url": model_kwargs["base_url"], "judge_model": (None if judge is None
                                                              else judge.model),
        "render": args.render, "state_max_chars": args.state_max_chars,
        "note_digest_every": args.note_digest_every, "isolation": args.isolation,
        "rpm": args.rpm, "max_steps": args.max_steps,
        "digest_max_steps": args.digest_max_steps or args.max_steps * 3,
        "box_repair": not args.no_box_repair,
        "question_ids": [str(q.get("id")) for q in questions],
        "note": "question withheld during ingest; answer contract is V2's boxed format",
    }
    if STATS.est_calls_total:
        config["est_llm_calls"] = STATS.est_calls_total
    (out_dir / "config.json").write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "llm_stats.json").write_text(
        json.dumps({"llm": STATS.snapshot(), "rate_limit": ratelimit.status()},
                   indent=2) + "\n", encoding="utf-8")

    report = write_report(str(out_dir), records, ingest=ingest, config=config)
    heartbeat.stop()
    print_summary(report)
    log("run", STATS.status_line())
    log("run", ratelimit.status())
    log("run", f"llm call trace: {out_dir / 'llm_calls.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())