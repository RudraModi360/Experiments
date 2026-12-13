# LongMemEval memory probe for `context_agent`

A standalone sample setup for measuring how much the agent remembers after its
context has been compacted many times. It is deliberately **separate from
`tests/evals/`** (no DeepEval cases, no workspace fixtures) so the only thing
under test is long-horizon memory.

Upstream benchmark: <https://github.com/xiaowu0162/LongMemEval> (ICLR 2025,
MIT). The yes/no judging prompts in `judge.py` are its own, copied from
`src/evaluation/evaluate_qa.py:24-43`.

## Why this split

Measured on the official cleaned files (`longmemeval_s_cleaned.json`,
`longmemeval_oracle.json`, 500 instances each):

| | S split | oracle split |
|---|---|---|
| sessions per question (median) | 48 | 2 |
| turns per question (median) | 491 | 23 |
| characters (median) | 489,794 | 26,064 |
| ≈ tokens (chars/4) | 122k | 6.5k |

Evidence is spread across the whole history (median relative position 0.51,
range 0.00–1.00). For `knowledge-update` the old fact is at position **0.16**
and the updated fact at **0.86** on average — the exact failure mode a rolling
summary can produce. Question types: `single-session-user` 70,
`single-session-assistant` 56, `single-session-preference` 30,
`multi-session` 133, `temporal-reasoning` 133, `knowledge-update` 78; plus 30
ids ending `_abs` (abstention).

With this agent's budgets (32k: trigger 15,347 / keep 7,162; 16k: trigger 6,868
/ keep 3,205), ingesting S means roughly **14–17 compactions at 32k** and
**33–38 at 16k** — window turnovers of 3.7× / 7.5×, but many more maintenance
passes because each pass only frees `trigger − keep`.

## Setup

Download the two official files (the S file is ~277 MB) into
`tests/longmemeval/data/`:

```bash
mkdir -p tests/longmemeval/data
cd tests/longmemeval/data
curl -L -O https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json
curl -L -O https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_oracle.json
```

Use the **cleaned** files (2025/09 release) — earlier copies contain interfering
sessions. The data directory is gitignored.

## Run a pilot

```bash
# cheap first pass: 21 stratified ids, 32k window, one message per session
python3 -m tests.longmemeval.cli \
  --data tests/longmemeval/data/longmemeval_s_cleaned.json \
  --out runs/lme-32k --mode session --num-ctx 32768 \
  --model thinkingmachines/inkling-2-small \
  --base-url https://integrate.api.nvidia.com/v1 \
  --judge-base-url https://integrate.api.nvidia.com/v1 \
  --judge-model poolside/laguna-xs-2.1 \
  --oracle

# heavy pass: same ids at 16k, maintain() after every single turn
python3 -m tests.longmemeval.cli \
  --data tests/longmemeval/data/longmemeval_s_cleaned.json \
  --out runs/lme-16k --mode replay --num-ctx 16384 \
  --model thinkingmachines/inkling-2-small \
  --base-url https://integrate.api.nvidia.com/v1 \
  --judge-base-url https://integrate.api.nvidia.com/v1 \
  --judge-model poolside/laguna-xs-2.1 --oracle
```

Add `--no-judge` to collect answers and telemetry without calling a judge; the
score report then reports `scored: 0` but still emits compaction diagnostics.
`--ids 6a1eabeb,...` overrides the pilot list; `--limit N` caps it.

### Replay modes

| mode | what it does | maintenance | cost / instance |
|---|---|---|---|
| `session` (default) | all turns of a session concatenated into one user message, injected verbatim | `ctx.maintain()` once per session | ~48 injected messages + 1 model call |
| `replay` | every user and assistant turn injected verbatim | `ctx.maintain()` after **every** turn | ~490 injected messages + 1 model call |
| `oracle` | only `answer_session_ids` sessions | same as `session` | ~2 sessions |
| `live` | only dataset user turns go through `process_query`; the agent writes its own replies | real `process_query` path | ~245 model calls |

The question is only sent after all sessions have been ingested. The agent
never knows which fact will be asked about — this is the benchmark's intent.
Each session is prefixed with `### Session N / Session Date: ...` exactly as
`run_generation.py:251-252` does, because temporal questions need the dates.

## What lands in `--out`

```
out/
  config.json                 # ids, mode, window, model, judge
  hypotheses.jsonl             # question_id, answer, label, telemetry summary
  scores.json                  # per-type accuracy + drift + compaction + fact survival
  oracle/hypotheses.jsonl      # control split (when --oracle)
  <question_id>/
    run.json                   # full context telemetry, passes, summary, notes
    transcript.jsonl           # agent's own message log
    context_events.jsonl       # one record per maintenance pass (archived)
```

## Reading the result

`scores.json` contains:

- `scores.by_type` — accuracy per question type; `drift_cost =
  accuracy(oracle) − accuracy(S)` when `--oracle` was run. This is the actual
  "remembering score": the gap isolates compaction damage from model ability.
- `scores.abstention_accuracy` — reported separately (30 items in the full set).
- `compaction` — per-instance `compress_passes`, `mask_passes`,
  `emergency_passes`, `folded_messages`, final summary size. Verify that the
  run actually crossed the intended regime (e.g. ~14–17 compressions at 32k).
- `stale_updates` — for `knowledge-update`: whether the answer used the old
  numbers only, the new ones, or both; and whether each survived into the
  summary. A stale answer is the signature of an update overwritten by
  compaction.
- `evidence_survival` — fraction of numbers from `has_answer` turns still
  present in the final rolling summary. This diagnostic is not part of the
  upstream benchmark.

## First real results (21 stratified ids, SUT/judge `poolside/laguna-xs-2.1`)

`session` replay, same ids and rubric for S and oracle:

| type | 32k S / oracle | 16k S / oracle |
|---|---|---|
| single-session-user | 0.00 / 1.00 | 0.00 / 0.67 |
| single-session-assistant | 0.00 / 1.00 | 0.00 / 1.00 |
| single-session-preference | 0.33 / 0.33 | 0.00 / 0.33 |
| multi-session | 0.25 / 0.50 | 0.25 / 0.50 |
| temporal-reasoning | 0.00 / 1.00 | 0.25 / 0.50 |
| knowledge-update | 0.75 / 0.50 | 0.50 / 1.00 |
| abstention | 0.33 / 1.00 | 1.00 / 1.00 |
| **task-averaged** | **0.22 / 0.72** | **0.17 / 0.67** |

Compaction: 267 passes at 32k (median 13/instance) and 788 at 16k (median
38/instance, one emergency pass). Results are in
`runs/lme-32k-full21/scores.json` and `runs/lme-16k-full21/scores.json`.

### After the agent's memory fix (same 21 ids, `*-fixed-v2` runs)

| | before 32k | fixed 32k | before 16k | fixed 16k |
|---|---:|---:|---:|---:|
| S task-averaged | 0.222 | **0.417** | 0.167 | **0.458** |
| oracle task-averaged | 0.722 | 0.667 | 0.667 | 0.708 |
| S abstention | 0.333 | **0.667** | 1.000 | 0.667 |
| evidence-token survival | 0.350 | **0.536** | 0.250 | **0.692** |
| compaction passes | 267 | 318 | 788 | 886 |
| emergency passes | 0 | 0 | 1 | 20 |

Per type after the fix (S / oracle): 32k — user 0.33/1.00, assistant 0.33/1.00,
preference 0.33/0.00, multi-session 0.25/0.75, temporal 0.50/1.00,
knowledge-update 0.75/0.25; 16k — user 0.00/1.00, assistant 0.67/0.67,
preference 0.33/0.33, multi-session 0.50/0.75, temporal 0.50/0.75,
knowledge-update 0.75/0.75. No stale knowledge-update answers in either run.

The fix roughly doubles remembered performance at both windows and raises
evidence survival substantially. Remaining weak spots: `single-session-user`
at 16k (0.00 vs oracle 1.00) and the rise in emergency passes at 16k (1 → 20),
which means the new episodic budget still lets the window overflow before
maintenance catches up. Reports: `runs/lme-32k-fixed-v2/scores.json`,
`runs/lme-16k-fixed-v2/scores.json`; full live logs are their `run.log` files.

### Third run — same 21 ids, same model, after the next agent update (`*-v3`)

| | original 32k | fix 32k | v3 32k | original 16k | fix 16k | v3 16k |
|---|---:|---:|---:|---:|---:|---:|
| S task-averaged | 0.222 | 0.417 | **0.667** | 0.167 | 0.458 | **0.569** |
| S abstention | 0.333 | 0.667 | **1.000** | 1.000 | 0.667 | 0.667 |
| evidence-token survival | 0.350 | 0.536 | 0.510 | 0.250 | 0.692 | 0.379 |
| compaction passes | 267 | 318 | 306 | 788 | 886 | 844 |
| emergency passes | 0 | 0 | 0 | 1 | 20 | 9 |

v3 per type (S / oracle): 32k — user 0.67/0.67, assistant 1.00/1.00,
preference 0.33/0.33, multi-session 0.50/0.50, temporal 0.75/1.00,
knowledge-update 0.75/0.25; 16k — user 0.33/0.67, assistant 1.00/1.00,
preference 0.33/0.33, multi-session 0.25/0.50, temporal 1.00/1.00,
knowledge-update 0.50/1.00. Zero infra failures, zero stale updates in both.

The v3 agent nearly closes the S-vs-oracle gap at 32k and improves 16k further.
`evidence_survival` dropped at 16k because the agent now *retrieves* archived
turns with `search_history`/`read_history` instead of keeping their tokens in
the summary — the metric only counts summary + episodic text, so it
underestimates this retrieval-based memory. Remaining drift is
`single-session-user` and `multi-session` at 16k and knowledge-update (n=4).
Reports and live logs: `runs/lme-32k-v3/`, `runs/lme-16k-v3/`.

The dominant S-mode failure is the agent answering *"I don't have access to
your history"* after the summary replaced raw sessions, while the same question
answered correctly in the oracle split. Evidence-token survival was 0.35 (32k)
and 0.25 (16k), so this is partly a fact-loss problem and partly a failure to
treat `SESSION MEMORY` as authoritative. No stale knowledge-update answers
appeared in either pilot; the 16k knowledge-update gap needs a larger sample.
These are pilot numbers (n=3–4 per type), not a benchmark claim.

## Known limitations

- The judge is an LLM yes/no verdict, so it inherits judge noise; scores are
  comparable to the paper only if you use the same judge model. `--no-judge`
  runs are still useful for compaction/fact-survival diagnostics.
- `evidence_survival` compares numeric tokens by regex; it is a coarse proxy,
  not a semantic entailment check.
- `answer` can be an int in the released data; everything is stringified.
- At 16k, a whole-session user message would exceed the user-message spill
  threshold (`0.25 × L ≈ 2.3k tokens`), which is why `session` mode injects
  turns directly and calls `maintain()` manually. `live` mode is the only one
  that exercises `_start_turn` spill.
- This probes memory, not tool use: `max_steps_per_turn` is capped at 3.
