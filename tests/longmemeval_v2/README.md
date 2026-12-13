# LongMemEval-V2 memory probe for `context_agent`

A standalone benchmark for the agent's **long-term memory module over agent
trajectories**. Deliberately outside `tests/evals/` (no DeepEval cases, no
workspace fixtures) and outside `tests/longmemeval/` (which probes *chat-history*
memory on LongMemEval-S) so the only thing under test is memory at long range.

Upstream: <https://github.com/xiaowu0162/LongMemEval-V2> — *LongMemEval-V2:
Evaluating Long-Term Agent Memory Toward Experienced Colleagues* (Apache-2.0).

## What it measures that LongMemEval-S does not

| | `tests/longmemeval/` (S) | this probe (V2) |
|---|---|---|
| haystack | synthetic chat sessions, median **122k tokens** | 100 web-agent trajectories, **~17M tokens (enterprise small)** |
| haystack / 32k window | ~4× | **~500×** |
| abilities | recall, preference, multi-hop, temporal, knowledge-update | **static recall, dynamic state tracking, workflow/procedure, gotchas, premise awareness** |
| scoring | 100% LLM yes/no judge | **65% deterministic** (`\boxed{}` extraction), 35% LLM judge |
| latency | not measured | `memory_query` avg/p50/p95, and LAFS accuracy-latency gain |

Dynamic tracking, procedure knowledge and gotchas have **no counterpart in S** —
a rolling summary can pass S and still fail to say "which two modules do we use
to rebalance workload" or "what usually breaks here".

## Size and cost (measured, V2-Small enterprise)

| | value |
|---|---|
| trajectories per haystack | 100 (shared by all 211 enterprise questions) |
| states | 3,358 |
| raw accessibility-tree text | 79.5M chars |
| rendered with `--render structured` | ~15M chars (~3.7M tokens) |
| compaction LLM calls at 32k | **~470** |
| messages injected | ~3,400 |
| ingest wall clock at `--rpm 30` | ~30–50 min, **once per domain** |
| data on disk | 1.2 GB (`trajectories.jsonl`); screenshots (~6 GB) are not used |

Because every question of a domain shares one haystack, the ingest is built once
and each question is asked against a copy of it.

## Setup

```bash
mkdir -p tests/longmemeval_v2/data
python3 -m tests.longmemeval_v2.download --data tests/longmemeval_v2/data
```

Text-only by design: `trajectory_screenshots/*.tar.gz` (~6 GB) are **not**
downloaded. 29 of 451 questions ship a screenshot; those are still asked from
their question text, and the gap is recorded as a deviation (the published
AgentRunbook-C number uses images).

## Run the pilot

```bash
python3 -m tests.longmemeval_v2.cli \
  --data tests/longmemeval_v2/data \
  --out runs/lmev2-32k-pilot \
  --domain enterprise --tier small --num-ctx 32768 \
  --model poolside/laguna-xs-2.1 \
  --base-url https://integrate.api.nvidia.com/v1 \
  --judge-base-url https://integrate.api.nvidia.com/v1 \
  --judge-model thinkingmachines/inkling-2-small
```

That runs the 12 shipped pilot ids (all five abilities, 7 deterministic + 5
judged). Useful flags:

- `--skip-ingest` — reuse `runs/.../memory/` from an earlier run, so re-judging
  or re-asking questions costs nothing.
- `--stratified N` / `--ids a,b,c` — choose the question set.
- `--haystack-limit N` — ingest only the first N trajectories (cheap probes).
- `--render verbatim|clip|structured`, `--state-max-chars N` — how much of each
  state's accessibility tree is ingested (see below).
- `--note-digest-every N` — every N trajectories the agent is asked to
  `save_note` what it just learned. `0` disables it. Default 5. The digest gets
  the evidence **inline** (label-bearing states) and is told *not* to call
  `read_history`/`search_history` — otherwise it spends its whole budget paging
  through the transcript instead of writing notes. Every note must carry its
  source trajectory id.
- `--max-steps N` — answer-turn step budget, default **35**. A 10-step cap cut
  every answer off mid-search in the pilot.
- `--digest-max-steps N` — digest-turn step budget, default `3 × --max-steps`.
  Digests write many `save_note` calls, so they need their own budget.
- `--no-box-repair` — disable the final-answer pass. By default, when a reply
  ends mid-tool-call without `\boxed{}`, the harness asks once more in a short
  tool-free turn (3 steps) to supply the box; the agent's own step budget is
  restored immediately. The wrap-up "(Stopped early: …)" suffix is stripped
  before scoring either way. Use the flag for A/B.
- `--isolation isolated|shared` — `isolated` copies the built session per
  question so question N cannot retrieve N-1's answer (default, ~15 MB each);
  `shared` reuses one agent for all questions.
- `--num-ctx`, `--max-steps`, `--rpm`, `--heartbeat`, `--log-every`, `--quiet`.

### The renderer

One state can carry up to 500k characters of accessibility tree, so the budget
alone decides what the benchmark actually tests:

| `--render` | what is kept | when to use |
|---|---|---|
| `structured` (default) | label-bearing lines only (`link 'Home'`, `heading '…'`, `StaticText '…'`), then clipped | default; ~4× more content per character than `clip` |
| `clip` | first + last characters of each state | cheaper, can cut the middle of a long element list |
| `verbatim` | the accessibility tree unchanged | `--haystack-limit 1` probes only; a single state can exceed the window |

Whichever was used is written into `config.json` — never read a score without
checking it.

## What lands in `--out`

```
out/
  config.json            # ids, window, render, judge, rpm
  scores.json            # per-ability accuracy + wrong/unknown split + agent diagnostics
  per_question.jsonl     # one record per question (answer, memory state, retrieval, timing)
  memory_report.json     # ingest report: states, chars, compaction passes, final memory
  llm_calls.jsonl        # one line per LLM request: status, latency, tokens, unit
  llm_stats.json         # call counts by kind, RPM throttling, token totals
  questions/<id>.json    # full record per question
  memory/enterprise/     # the built session (transcript, spills, snapshot)
  memory/q_<id>/         # per-question copy of that session
```

## Reading the result

`scores.json`:

- **`scores.non_abstention_by_category`** — per memory ability:
  `pct_correct` / `pct_answered_wrong` / `pct_unknown`. The last two are the
  state-awareness signal: an agent that knows the limits of its memory is not
  the same as one that guesses. A high `pct_unknown` means it abstained rather
  than answered wrongly.
- **`scores.abstention_by_category`** — premise awareness
  (`static-abs`, `dynamic-abs`, `procedure-abs`).
- **`scores.overall.overall_full_set`** — the headline number, comparable with
  the paper (small tier: RAG 51.0, AgentRunbook-R 58.6, Codex 69.9,
  AgentRunbook-C 74.9).
- **`ingest`** — `compress_passes` / `mask_passes` / `emergency_passes` and the
  final summary, episodic, archive-index and note sizes. Check the run actually
  crossed the intended regime.
- **`agent`** — per question: seconds, steps, `search_history` /
  `read_history` / `save_note` calls, compaction passes, prompt tokens. 
  `questions_with_zero_retrieval` is the "answered from the window, never looked
  in memory" count.
- **`answered_unknown` / `infra_failures` / `unscored`** — explicit lists so a
  low score can never be silent about *why*.

## Logging

An ingest is hundreds of LLM calls over tens of minutes, so progress is not
optional:

```
[llm] ingest #0147 200 POST chat/completions model=poolside/laguna-xs-2.1
      prompt~38k out~812tok 3.41s | calls=147/~470 (31%) | ETA 21m left
[hb]  calls=147/~470 (31%) | unit=ingest 013696c4 [12/100] | llm=8m30s idle=1m02s | ...
```

- Every request logs a monotonic index, HTTP status, latency, prompt size and
  output tokens — `[llm]`.
- `calls=N/~M (P%)` and `ETA` come from the pre-run estimate; the heartbeat
  (`--heartbeat`, default 30 s) repeats them while a long call is in flight, so a
  stalled model is visible rather than indistinguishable from work.
- `[ingest]` prints a line per trajectory and every `--log-every` states with the
  live compaction counters; `[digest]` and `[ask]` bracket note digests and
  answer turns; `[judge]` logs each graded verdict.
- The estimate is a floor, not a promise: a run that overruns it simply stops
  showing the ETA. The ground truth is `llm_calls.jsonl` / `llm_stats.json`.

## Harness bugs found and fixed (read this before trusting an old score)

An earlier pilot reported `overall 0.0`. It was a harness artefact, not a
memory result. Fixed in this folder:

| # | Bug | Effect |
|---|---|---|
| 1 | relative `--out` re-rooted `cfg.home` after `os.chdir()` | every question answered from an **empty** memory; audit log written inside 12 workspace subdirs |
| 2 | unescaped `{UNKNOWN}` in a `str.format()` answer template | `KeyError('UNKNOWN')` → every answer scored 0 |
| 3 | one `--max-steps` shared by digests and answers | 8/10 digests truncated → 34 notes for 100 trajectories |
| 4 | `avg steps` read the record root, not `stats` | report printed `None` |
| 5 | `transcript_turns` reported compaction passes | always 0 |
| 6 | no retrieval hit/miss metric | a 0.0 could not be attributed to ingest / retrieval / use |
| 7 | judge verdict discarded its reason | abstention zeros had no diagnosis |
| 8 | unscored questions counted as wrong | `--no-judge` silently lost every abstention point |
| 9 | `smoke.py` looked for `tests/tests/.../data` | always fell back to the fixture |
| 10 | `--skip-ingest` needed `memory_report.json` | valid on-disk sessions were rejected |

Regression assertions for 1–3 and 9 live in `smoke.py`; all 16 checks pass,
and reverting any of them makes the smoke test fail.

## Known deviations from upstream

- **Text-only.** No screenshots are ingested or attached to questions.
- **`--isolation isolated`** copies a per-question session; upstream memory
  backends are stateless across queries. `--isolation shared` is the opposite
  trade.
- **Note digest is ours.** Upstream AgentRunbook generates notes with a
  controller model; here the agent under test writes its own `save_note` entries,
  which is the point (it is the memory module being measured).
- **Answer contract is delivered in the user message**, not a system prompt,
  because `ContextView` owns the system prompt.
- **A word-match is not semantic entailment.** `norm_phrase_set_match` passes if
  the gold phrase appears *anywhere* in the boxed answer, even in a sentence that
  contradicts the gold answer. Read the answer text next to the score; a 1.0 can
  be a false positive.
- `evidence_survival` / `stale_updates` from the S probe are **not** portable:
  V2 ships no gold evidence-turn labels. `pct_unknown` + retrieval telemetry are
  the recall proxy instead.

## Tests

```bash
python3 -m tests.longmemeval_v2.smoke    # zero-cost, stub LLM, no API key
```