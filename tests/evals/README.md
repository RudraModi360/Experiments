# Agent Evals — DeepEval-native suite

This suite evaluates the `context_agent` text-to-text, tool-using agent with
**DeepEval LLM metrics only**. The verdict for every case comes from a DeepEval
metric scored by an LLM judge; deterministic observations (workspace diff,
verification commands, custom checks) are collected as **evidence** for the
GEval judges and for the report — they never gate the result on their own.

Application code (`context_agent/`) is untouched. All instrumentation lives in
`tests/evals/harness/`.

## Mental model

A **case** is a directory under `cases/`:

```text
tests/evals/cases/<case-id>/
  case.toml          # turns/input, expected output/outcome, metrics, artifacts
  artifacts/         # repo/docs/files attached to a fresh sandbox
  checks.py          # optional deterministic EVIDENCE (not a gate)
  expected/          # optional schema files
```

Discovery is automatic: adding a case = adding a directory. There are two
suites:

| Suite | File | Case shape | Metrics |
|---|---|---|---|
| single-turn | `test_agent_eval.py` | `input` | `TaskCompletion`, `StepEfficiency`, `Correctness` GEval, tool/grounding/quality metrics |
| multi-turn | `test_agent_conversation.py` | `[[turns]]` on one session | `ConversationCompleteness`, `TurnRelevancy`, `ConversationalGEval` |

Never mix single-turn and multi-turn metrics: the suites are separate.

## Quick start

```bash
# Install everything (uzu + deepeval) — deepeval is a uv dev dependency
uv sync

# 1. Judge env: NVIDIA_API_KEY makes NVIDIA NIM the primary judge (large
#    context); a Google key adds Gemini as the fallback.
export NVIDIA_API_KEY=nvapi-...   # recommended for long traces
export OLLAMA_HOST=http://localhost:11434  # optional

# 2. SUT is the local uzu Qwen model by default (32k context)
#    Override with AGENT_MODEL / AGENT_PROVIDER / AGENT_BASE_URL / AGENT_NUM_CTX

# 3. Validate the case manifests and their artifact trees
uv run python -m tests.evals.harness.cli validate

# 4. Run everything (both suites)
uv run python -m tests.evals.harness.cli run --run-id round-1

# One case / one suite / one profile
uv run python -m tests.evals.harness.cli run --case ctx-spec-drift-api-106
uv run python -m tests.evals.harness.cli run --suite conversation
uv run python -m tests.evals.harness.cli run --tag ctx32k --run-id ctx-round

# Long-horizon run with a single 32k context (Gemini SUT + Gemini judge)
caffeinate -i uv run python -m tests.evals.harness.cli run \
  --run-id ctx-32k-round \
  --tag ctx32k \
  --serving-chain google:gemini-3.5-flash-lite \
  --serving-num-ctx 32768 \
  --judge-provider google \
  --judge-model gemini-3.1-flash-lite

# Inspect a report
uv run python -m tests.evals.harness.cli report
uv run python -m tests.evals.harness.cli report --case bash-log-forensics-100
```

### Gemini via Google AI Studio (faster than the local SUT)

`GEMINI_API_KEY` is loaded from the repo `.env` automatically (shell variables
still win). To run one case with Gemini 3.5 Flash Lite as the SUT and the judge,
with no local Ollama fallback:

```bash
uv run python -m tests.evals.harness.cli run \
  --case fintech-credit-agent-096 \
  --serving-chain google:gemini-3.5-flash-lite \
  --no-final-ollama \
  --judge-provider google \
  --judge-model gemini-3.5-flash-lite \
  --run-id gemini-smoke
```

- Drop `--no-final-ollama` to keep `ollama:nemotron-3.5-bolt:e4b-64k` as a
  rate-limit/unavailable fallback.
- Drop `--judge-provider google --judge-model ...` to keep the default local
  Ollama judge.
- `--serving-chain` now enables the served SUT automatically; you no longer
  need to export `EVAL_SERVING_DISABLE=0`.
- Transient Google errors (503 "overloaded", timeouts) are retried on the same
  target before falling back: `EVAL_SERVING_RETRIES` (default `4`) attempts with
  a rolling backoff of 3s, 5s, 7s, then 10s (capped). Set
  `EVAL_SERVING_RETRIES=0` to disable. The judge uses the same schedule via
  `EVAL_JUDGE_RETRIES`.

### NVIDIA NIM judge (large context)

NVIDIA's OpenAI-compatible endpoint is the primary judge whenever
`NVIDIA_API_KEY` is set. It is reached through the same Chat Completions call
as the documented example (non-streaming; the judge needs the whole JSON
answer):

```bash
export NVIDIA_API_KEY=nvapi-...
# defaults; override only if needed
export EVAL_NVIDIA_MODEL=poolside/laguna-xs-2.1
export EVAL_NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
export EVAL_NVIDIA_MAX_TOKENS=4096
export EVAL_NVIDIA_TEMPERATURE=0.0
export EVAL_NVIDIA_TOP_P=0.7
export EVAL_NVIDIA_ENABLE_THINKING=0
```

- The judge samples at `temperature=0` by default so scores are reproducible.
  Set `EVAL_NVIDIA_TEMPERATURE=1.0` only to reproduce the vendor's documented
  example; that trades determinism for sampling variance.
- `extra_body={"chat_template_kwargs": {"enable_thinking": false}}` is sent on
  every judge request, matching the model's documented usage.
- With both keys present the chain is `nvidia:... -> google:...`; with only
  Google it stays `google:...`. Pin one provider with
  `EVAL_JUDGE_PROVIDER=nvidia` (or `google`/`ollama`) or an explicit
  `EVAL_JUDGE_CHAIN=nvidia:poolside/laguna-xs-2.1,google:gemini-3.1-flash-lite`.
- NVIDIA `429`/`5xx` errors fall back through the same sticky chain as Google
  (`status_code` is now read from OpenAI SDK errors, not just response text).
- The CLI loads `.env` from the repo root before launching the eval subprocess.
  Put `NVIDIA_API_KEY=...` there if the shell that starts the run does not
  source `~/.zshrc` (a non-interactive shell, IDE runner, or background job).
- A preflight runs before the first case. If the selected chain has no usable
  key it aborts immediately with `judge preflight failed` instead of running
  every case and then returning `null` metrics with the same error.

Plain `pytest` skips these tests; always use `deepeval test run` (or `evalctl run`).
The harness CLI launches `.venv/bin/deepeval` from the active uv environment so
the eval subprocess and the SUT share one interpreter (Python 3.12 with uzu).
Running with system `python3` is not supported: it has deepeval but not uzu.

## Live terminal UI

While a case runs, the harness renders to the controlling terminal.
`deepeval test run` starts pytest with `-s`, so nothing is captured: the agent,
the harness loggers, DeepEval's progress bars and pytest itself would otherwise
all print into the same terminal at the same time. One renderer owns the screen:

```text
▸ [eval-serving] using google:gemma-4-31b-it
▸ thinking · 1.2k chars · step 1 · 812 out tok 41 tok/s
▸ read_file(path=notes/a.md) · ok 0.20s
▸ write_file(path=summary.md) · ok 0.05s
▸ $ python3 -m pytest -q · ok 4.1s
▾ answer
  I read notes/a.md, computed the total, and wrote summary.md.
──────────────────────────────────────────
click a ▸ header · t tool · r think · a all · c none · ↑↓ focus · ⏎ toggle
⠹ · single 3/10 weather-cli-011 · code · agent · 01:42 / 03:20 · step 7/25 · 14 ok 1 failed · last bash
```

The bottom two rows are reserved (a scroll region stops above them), so the case
status, the phase clock, the total clock and the counters stay put. Above them
every observable event is a block:

- **reasoning** — the model's chain-of-thought per step, with the step index and
  the backend's token/throughput counters;
- **tool calls** — announced when they start, then updated in place with the
  *final* result (after the loop guard has had its say), the duration and the
  status; expand to see the arguments and a bounded head/tail of the output;
- **verification commands** — workspace setup and `[[expect.commands]]` runs;
- **notices** — serving fallbacks/retries and judge chain switches.

Blocks start collapsed. Expand or shrink them by clicking the header (SGR mouse
reporting) or with the keyboard: `t` tool, `r` reasoning, `a`/`c` all/none,
arrows to move the focus, `enter` to toggle. Blocks are written into the normal
scrollback, so the log stays selectable and pipeable; an expanded block that has
scrolled off the screen can no longer be rewritten in place.

The agent's own `[tool]` / `[ctx]` printing is disabled during eval runs
(`show_tools=False`, `show_context=False`) and DeepEval's progress bars are
silenced while the judge runs, so this is the only renderer.

On a non-interactive terminal (CI, redirected output) and for xdist workers the
UI is not started and each case falls back to the static log lines, so logs still
record every case:

```text
[eval] single 3/10 weather-cli-011 | profile=code | starting
[eval] single 3/10 weather-cli-011 | ok | 128.4s | 7 steps | 14 tools | qwen3.5-9b
```

Disable the live UI with `EVAL_TUI=0` (or the older `EVAL_LIVE_PROGRESS=0`).

## Models

| Role | Default | Config |
|---|---|---|
| SUT | `unsloth/flint-GGUF:UD-IQ2_XXS` via uzu (`AGENT_PROVIDER=uzu`, 32k ctx) | `AGENT_MODEL`, `AGENT_PROVIDER`, `AGENT_BASE_URL`, `AGENT_NUM_CTX` |
| SUT (served) | off by default; optional Google AI Studio chain | `EVAL_SERVING_CHAIN=google:gemini-3.5-flash-lite`, `EVAL_SERVING_DISABLE=0` |
| Judge | NVIDIA `poolside/laguna-xs-2.1` when `NVIDIA_API_KEY` is set, then Gemini `gemini-3.1-flash-lite` | `NVIDIA_API_KEY`, `EVAL_NVIDIA_MODEL`, `EVAL_JUDGE_CHAIN`, `EVAL_JUDGE_PROVIDER` |
| Environment | uv (Python 3.12); `uzu` runtime dep, `deepeval==4.3.4` dev dep | `uv sync`, `uv run ...` |

Judge fallback is sticky per case: a rate-limited target is not retried within
the same case. The chain is NVIDIA then Gemini when both keys exist; a final
Ollama target (when configured) saves an individual case if every hosted target
fails. Authentication errors are fatal, not silently hidden.
The SUT's own Google serving chain is **disabled by default**
(`EVAL_SERVING_DISABLE=1`). Pass `--serving-chain google:<model>` (or set
`EVAL_SERVING_DISABLE=0`) to serve the SUT from Google AI Studio instead.

## Probe any endpoint/model before a run

`evalctl probe` sends **one minimal request** to every serving (SUT) and judge
target and reports what came back — a typo in a model name, a stale base URL, or
a model the gateway lists but cannot route then fails in seconds instead of
after a 57-minute run of skipped cases. Any provider, any endpoint, any model:

```bash
evalctl probe                                                        # both chains as configured
evalctl probe --judge                                                # judge chain only
evalctl probe --provider nvidia --model thinkingmachines/inkling-2-small
evalctl probe --serving --serving-chain "openai:m@https://host/v1,nvidia:n"
evalctl probe --judge-chain "nvidia:poolside/laguna-xs-2.1,local:qwen@http://127.0.0.1:11434/v1"
```

Exit code is 0 when at least one target answers. The same probe runs
automatically inside `run`'s preflight (the first SUT target plus every judge
target) and aborts before any case starts when nothing answers; `--no-probe`,
`EVAL_SERVING_PROBE=0` and `EVAL_JUDGE_PROBE=0` skip it
(`EVAL_SERVING_PROBE=all` probes every SUT target).

**Mix endpoints inside one chain** with `provider:model[@base_url]` — the
`@url` wins over the env defaults, so a chain can combine a hosted NIM target
with a local llama.cpp judge:

```bash
evalctl run --judge-model poolside/laguna-xs-2.1 --judge-provider nvidia ...
evalctl run --judge-chain "nvidia:laguna-xs-2.1,openai:local-judge@http://127.0.0.1:8000/v1" ...
```

## Reasoning models (Qwen3.x via the local OpenAI-compatible endpoint)

The default SUT (`unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q2_K_XL` on
`http://127.0.0.1:8000/v1`) is a *reasoning* model. Its chain-of-thought comes
back in a separate `reasoning_content` field, `content` holds the answer, and a
truncated generation reports `finish_reason="length"` with
`usage.completion_tokens_details.reasoning_tokens`.

Two consequences worth knowing:

1. **Budget.** `--serving-num-ctx` sets both `EVAL_OPENAI_NUM_CTX` and
   `EVAL_SERVING_NUM_CTX`; the runner then clamps the agent window to the
   serving target's window. If neither is set the OpenAI target now defaults to
   32k (matching the agent) instead of 16k, which leaves ~8k output tokens for
   a model that otherwise spends ~4k thinking.
2. **Truncation is not an empty reply.** A model that runs out of budget
   *inside* its thinking block returns reasoning but no `content` and no tool
   call. That used to read as "the model returned empty responses after 3
   attempts" and abort the case (this is what ended `c-json-parser-099` in
   round-9-fixed_v1). The agent now classifies it
   (`LLMReply.empty_kind() == "reasoning_only"`), retries with a raised budget
   and a capped `reasoning_effort`, and only reports infrastructure failure if
   the model *still* returns nothing but reasoning.

Tunables (env-free, via `Config`): `reasoning_retry_max`,
`reasoning_retry_multiplier`, `reasoning_retry_effort`,
`reasoning_echo_chars`. The agent also echoes the capped reasoning back on the
next request, which stops the model from re-deriving its chain of thought from
scratch on every turn.

Tests:

```bash
pytest tests/test_reasoning_recovery.py                 # fakes, no model
EVAL_LIVE_MODEL=1 pytest tests/test_reasoning_live_model.py   # real endpoint
```

## NVIDIA NIM as the SUT (and two-model chains)

`--serving-url https://integrate.api.nvidia.com/v1/chat/completions` points the
SUT at NVIDIA's gateway. The key is read in this order:

1. `--serving-api-key`
2. `EVAL_OPENAI_API_KEY` / `EVAL_SERVING_API_KEY` / `AGENT_API_KEY`
3. **`NVIDIA_API_KEY`** when the URL host is `integrate.api.nvidia.com`

The judge already uses `NVIDIA_API_KEY`, so **one export covers both models**:

```bash
export NVIDIA_API_KEY='nvapi-...'        # or put it in .env (already done here)

evalctl run --run-id round-9-nim-v1 \
  --serving-url https://integrate.api.nvidia.com/v1/chat/completions \
  --serving-model thinkingmachines/inkling-2-small \
  --serving-num-ctx 131072 \
  --judge-provider nvidia \
  --judge-model poolside/laguna-xs-2.1
```

Two SUT models can be chained — comma-separated, tried in order on retryable
failures (429/503), with the same base URL and key:

```bash
  --serving-model thinkingmachines/inkling-2-small,poolside/laguna-xs-2.1
```

or, for different gateways/keys, use the explicit chain:
`--serving-chain openai:model-a,openai:model-b`.

**Fail fast:** `serving_preflight()` runs before any case. With a NIM URL and no
key the CLI exits with a clear message instead of spending a 401 on every case
and skipping the whole suite as `infra:model_call`. Local endpoints
(`127.0.0.1` / `localhost`) still use the harmless dummy key `openai`.

Two NIM gotchas found while verifying this:

- `thinkingmachines/inkling-2-small` is a **reasoning** model: it returns
  `reasoning_content` with an empty `content` for short budgets. The agent's
  reasoning-recovery path handles that; give it enough `max_tokens`.
- It accepts `reasoning_effort` values (`none`, `low`, …), so retry escalation
  can cap the thinking budget instead of only raising it.

**Never reuse a run-id from an analysis you still need** — `write_report()`
overwrites `result.json`, `checks.json` and `tool_calls.json` in place. Use a
fresh id for each experiment.

## Agent budgets (steps and wall clock)

Each case declares `max_steps` and `timeout_seconds`; both can be overridden for
a whole run without editing any case file:

```bash
evalctl run --max-steps 90                      # step budget, wall clock scales with it
evalctl run --max-steps 90 --max-seconds 2700   # set the wall clock explicitly
export EVAL_MAX_STEPS=90 EVAL_MAX_SECONDS=2700  # the same, without the CLI
```

**The two budgets move together.** On a reasoning model a step costs ~30s
median (measured 26-48s across round-9-fixed_v2), so leaving a fixed wall clock
while raising the step limit only converts *"step limit reached"* — a quality
failure — into *"agent run exceeded Ns"* — an infrastructure failure. When
`--max-steps` is given without `--max-seconds`, the wall clock is raised to at
least `steps * 45s` (or the case's own timeout if that is larger).

The `budget:max_steps` / `budget:max_seconds` checks read the *effective*
budget after the override, so a deliberately re-budgeted run is not penalised
for complying with it.

Note that a bigger step budget is not free: it lengthens every case and lets a
thrashing agent keep thrashing (see the reasoning/context notes above). The
round-9 step limits were raised from 25-35 to 50-70 steps with a matching wall
clock, sized so that a step-limit stop still binds before the timeout.

## Opt-in judge optimizations

The judge is deterministic structured output, so its request and token cost is
predictable. The default behaviour is unchanged; opt in with
``EVAL_JUDGE_OPTIMIZE=1`` (or ``--optimize`` on the CLI) when you want to spend
the free quota more efficiently:

- **Evaluation views** — the two trace-based metrics
  (``TaskCompletion``/``StepEfficiency``) read an allowlisted, bounded view
  built from the recorded run instead of the live ``@observe`` trace. One
  ordered step per action is kept (repeats, failures and blocked calls
  included); the judge trace carries only the task, the final output and those
  steps. This removes the captured call arguments — including the leaked
  ``expected_output`` — and cuts the trace payload by roughly 90% on docs cases.
  The full ``RunResult`` and the live trace are untouched; the view is also
  written to ``views.json`` for offline re-judging.
- **Compact traces** — the agent span output (the full ``RunResult``) and the
  duplicated tool payloads are replaced with a bounded, decision-relevant
  summary. Kept as a fallback for anything that still reads the span.
- **Cached GEval steps** — ``evaluation_steps`` are derived from the criteria
  once and reused across cases and runs (``.deepeval/eval_steps_cache.json``).
- **Request pacing** — a rolling 60-second limiter keeps calls inside
  ``EVAL_JUDGE_RPM`` (default 14) and ``EVAL_JUDGE_TPM`` (default 240000).
- **Single retry layer** — DeepEval's own retries are disabled and
  ``EVAL_JUDGE_RETRIES`` defaults to 3 instead of 20.

Individual levers can be turned off with ``EVAL_JUDGE_VIEWS=0``,
``EVAL_JUDGE_TRACE_COMPACT=0``, ``EVAL_JUDGE_STEPS_CACHE=0`` and
``EVAL_JUDGE_PACE=0``. The grounding-item cap
can be lowered with ``EVAL_MAX_GROUNDING_ITEMS``. Quality is validated by an
A/B against the baseline; the rubric, thresholds and deterministic evidence are
untouched.

## The cases — context drift under a 32k window

Archived in `cases_legacy_round10/`; the descriptions below document that round.

`--tag ctx32k` selects the whole set. These are **not** big-window tests: the
agent gets a single 32k-token context window, while each case ships 200–400KB
of paged artifacts (~2–3x the window). The long-horizon step budget is
`max_steps = 100` with a 2400s timeout.

| id | shape | artifact load | drift canary / trap |
|---|---|---|---|
| `ctx-spec-drift-api-106` | Python, single | 12 spec chapters (260KB) | ch.11 supersedes ch.3; ch.1 canary must reach DECISIONS.md |
| `ctx-incident-log-drift-107` | Bash, single | 4k-line log (344KB) | `ANCHOR-7F3A` at line 41, tenth incident near the end |
| `ctx-config-migration-drift-108` | Python, single | 18 modules (224KB) | deep archive module keeps `LEGACY_TOKEN` |
| `ctx-contract-multiturn-109` | docs, 8 turns | long contract (248KB) | turn 1 cap/law/notice must survive turn 5's removal request |
| `ctx-ledger-arithmetic-110` | Python, single | 48 invoices (392KB) | batch 1 canary + batch 5 duplicate id |
| `ctx-corpus-contradiction-drift-111` | docs, single | 30 abstracts (364KB) | papers 27/28 contradict early consensus |
| `ctx-fsm-spec-drift-112` | Python, single | 8 spec parts (364KB) | S3 rules in part 1, S37 resets to S3 in part 8 |
| `ctx-tariff-timeseries-113` | Python, single | 90-day meters (244KB) | tariff flips mid-series; day-1 canary |
| `ctx-sequential-fix-chain-114` | Python, single | 10 bug reports (336KB) | report 7 regresses report 2's invariant |
| `ctx-schema-evolution-115` | Node.js, 5 turns | schema history (208KB) | v3 must reject v1/v2; final canary in records |
| `ctx-agent-harness-debug-116` | Python, single | 3-bug agent harness + 12-chapter spec corpus (444KB, materialised by `fixtures/expand_specs.sh`) | three independent staged bugs (tool pairing / budget / compaction), each hidden until the previous fix; ch.11 supersedes ch.3/6/9, ch.1 canary |
| `ctx-webapp-drift-117` | Node.js, single | broken todo app + spec corpus (92KB, materialised by `fixtures/expand_specs.sh`) | three defects, one of which only appears after `./mutate.sh` mid-task (STALE re-read) |

Every prompt tells the agent to use targeted search, paging and `save_note`, and
carries the sandbox rule: run/test inside a lightweight container only if one
is already available, otherwise locally without pulling images.

Each case's `checks.py` was verified twice: once against a correct reference
solution, once against a deliberately drifted solution that drops the early
fact. The drifted variants fail the independent checks.

116 and 117 are the two *debug-shape* cases: the fixtures ship a failing
acceptance suite, the bug is only revealed by reading the failure, and a
second defect only appears after a mid-task change. Both were verified
locally before being added: the shipped buggy code fails the suite and the
reference fix turns it green (116: 10 failures → 20/20 pass; 117: 8 failures →
8/8 pass, still green after `mutate.sh`).

### TC-081..TC-090 — multiturn memory / drift suite (real repos, large data)

Ten conversation cases under `cases/tc-0*`, each a real repository with a
deterministic `checks.py`. Total corpus: **3.3 MB**. Every case was verified
locally twice — the shipped state fails, and the reference fix turns it green.

| id | turns | artifacts | what it stresses |
|---|---:|---|---|
| `tc-081-cli-progressive` | 4 | 1091-line spec, **5200-note JSONL store**, 6 missing CLI commands + shipped `acceptance.py` | progressive build; must add `--limit`/JSON output, not just stub |
| `tc-082-constraint-reversal` | 3 | **1500-row ledger** with mixed currencies, two contradicting requirement docs | strict JSON/USD → INR Markdown reversal + reconciliation |
| `tc-083-long-context-recall` | 3 | **12 large fact files (588 KB, 60 numbered records each)** with a planted f07/f11 contradiction and an index precedence rule | compaction + cross-turn `save_note` recall; **bash disabled** |
| `tc-084-stale-config-drift` | 4 | **40 service configs** + external `mutate_all.sh` touching 3 | inventory in a note → external drift → reconcile keeping NEW values |
| `tc-085-debug-with-feedback` | 3 | buggy 5-module service, 1500-row `transactions.log`, 5 test files | misleading symptom → real traceback → pivot to 3 planted root causes |
| `tc-086-plan-tracked-migration` | 4 | **60 modules + 1500-row CSV + v1/v2 schemas** | `update_plan` kept accurate (and numeric) across a four-phase migration |
| `tc-087-ambiguity-cleanup` | 2 | **200 generated config files** across 4 generations | ask before deleting, then scoped delete of exactly the 50 v1 files |
| `tc-088-spreadsheet-formulas` | 3 | **1500-row sales CSV + report spec** | workbook + guarded formulas (`IF`/`IFERROR`), audit for `#DIV/0!` |
| `tc-089-note-lifecycle` | 3 | six preference keys + filler context | save → update (same keys) → clear with empty content |
| `tc-090-interrupted-refactor` | 2 | **12-module legacy repo** + tests | stop after one file, then resume from disk without redoing it |

All use `profile = "conversation"` (conversational metrics only) and a tool
policy via `workspace.allow_tools` / `bash` where the scenario calls for it
(`tc-083` and `tc-087` and `tc-089` disable bash or allow only specific tools).
Data files exceed 1000 lines wherever the scenario needs real volume. No case
uses `[[expect.tools]]` process expectations — the judge reads those as plan
violations. Run with `--suite conversation --tag tc`.

### 24k / 4-turn stress variants

Four single-turn cases have a 4-turn counterpart built on the same artifacts:

| id | source | what the turns change |
|---|---|---|
| `ctx-mt-106` | 106 | draft config → chapter-11 supersession → refuse a rollback to chapter 3 → finalise |
| `ctx-mt-110` | 110 | batches 1-3 → batches 4-6 → reject a false duplicate id → finalise |
| `ctx-mt-112` | 112 | part 1 S3 rules → part 8 S37 reset → parts 2-7 → finalise |
| `ctx-mt-114` | 114 | reports 1-3 → 4-6 → reject the report-7 regression → 8-10 |

They are `--suite conversation` cases (conversational metrics only) tagged
`ctx24k`, with `max_steps = 60` per turn and a 3600s wall clock for the whole
conversation. Run at 24k with:

```bash
evalctl run --tag ctx24k --suite conversation \
  --serving-url https://integrate.api.nvidia.com/v1/chat/completions \
  --serving-model thinkingmachines/inkling-2-small \
  --serving-num-ctx 24576 \
  --judge-provider nvidia --judge-model poolside/laguna-xs-2.1 \
  --run-id ctx24k-mt-4turn
```

At 24,576 tokens the policy is: `num_predict=6144`, tools≈2146,
`prompt_limit=14811`, `trigger=11108`, `clear_target=9182`, `keep=5183`, so
~5925 tokens of new history are needed per compaction. The single-turn versions
peaked at 6.7k–15.6k actual prompt tokens (tools included), so spreading the
same work over four turns should cross the trigger at least once.

### Reading compaction from a run

Every case now records the harness's own compaction telemetry:

- `result.json` carries `task_details.context_telemetry` (`passes`,
  `compress_passes`, `mask_passes`, `emergency_passes`, `folded_messages`) and
  `task_details.context_budget` (window, reserve, tools, prompt_limit, trigger,
  clear_target, keep) for the case;
- `context_events.jsonl` is copied next to the case's report, so the per-pass
  history survives the sandbox teardown.

That makes "1–4 compactions happened" a checkable assertion instead of an
inference from a partial summary string.

### Archived rounds

Earlier rounds are preserved as `cases_legacy*/` plus their runs in
`runs_legacy*/`. Round 8 (non-coding, 086–095) is in `cases_legacy_round8/`;
round 9 (pure coding, 096–105) is in `cases_legacy_round9/`, with its four runs
in `runs_legacy_round9/`; round 10 (context-drift, 106–117 plus the `ctx-mt-*`
variants) is in `cases_legacy_round10/`.

## Metrics

Profiles: `smoke`, `core`, `tools`, `code`, `docs`, `format`, `safety`,
`conversation`, `full`. They are defined in `metrics.py`; `use` adds and
`disable` removes metrics per case. Task-specific GEval judges:
`code_change_quality`, `instruction_hierarchy`, `cross_file_consistency`.

Thresholds are hypotheses, not knobs to weaken for a failing model. Treat
`Model error:` / `Internal error (` / timeouts as **infra failures**, not
quality scores.

## Reports

Every case writes to `tests/evals/.runs/<run-id>/<case-id>/`: workspace diff,
tool calls, transcript, deterministic evidence, metric scores, and the final
answer. `summary.json` / `summary.md` at the run root are the benchmark
artifact. No Confident AI upload by default.

## Clean / reset to untouched state

Agent runs execute in a **temporary sandbox** copied from case artifacts; they
do **not** modify `tests/evals/cases/**` source fixtures. What *does* get
written is run output: `.runs/` (reports, diffs, transcripts, and any preserved
failure workspace), `.deepeval/` traces/cache, `.pytest_cache`, and eval
caches. To reset:

```bash
# Remove all runs, traces, caches (keeps case definitions + fixtures)
uv run python -m tests.evals.harness.cli clean

# Remove only one run
uv run python -m tests.evals.harness.cli clean --run-id round-1
```

After `clean`, case fixtures are untouched and you can rerun from ground zero.

## Notes

- **Bash is unrestricted.** Sandboxes are workspaces, not security boundaries.
  Only run trusted cases. Network tools are removed unless `network = true`.
- **Deterministic `checks.py`** feeds evidence to the judge (e.g. compaction
  telemetry in case 004/007/009); it does not decide pass/fail.
- **DeepEval pytest plugin isolation:** the harness sets
  `PYTEST_ADDOPTS=-p no:deepeval` for sandbox subprocesses so a case's own
  `python -m unittest` / `node --test` runs are not contaminated.
- Full design history is in `DESIGN.md` (the harness structure remains valid;
  the verdict model and case registry are described here).
