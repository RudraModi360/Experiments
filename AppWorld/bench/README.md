# AppWorld adapter for `context_agent`

Tests error reading and self-recovery: AppWorld's 9 apps expose 457 real Python
APIs with realistic failures (bad IDs, empty searches, pagination, permission
mismatches). The agent drives the stateful REPL through one tool and must read
the returned error trace and correct itself. The adapter lives only here.

## Setup

A dedicated venv keeps AppWorld's pinned dependencies away from the workspace
venv:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install appworld
.venv/bin/python -m appworld.cli install      # unpack the encrypted bundle
.venv/bin/python -m appworld.cli download data
```

`bench/__init__.py` sets `APPWORLD_ROOT` to this directory and adds the parent
workspace to `sys.path`, so `context_agent` is importable from either venv.

## What the adapter does

1. Opens one `AppWorld` task world with a fresh agent and isolated session home.
2. Replaces the agent's tools with a single `appworld_execute(code)` tool whose
   handler calls `world.execute(code)`. Error traces come back to the model as
   tool output (and `ok=False`), so recovery is observable.
3. Uses AppWorld's own ReAct onboarding prompt (generic instructions from the
   upstream `react_code_agent/instructions.txt`) plus supervisor details.
   `--prompt appworld` is the default; `--prompt as-is` keeps the real agent prompt.
4. After the agent stops, calls `world.evaluate()` — the official state-based
   unit tests — and records TGC (task success) and SGC (all variants of a
   scenario succeed).
5. Records every code block + output + error flag, so error-step rate and
   recovery rate (tasks with an error that still succeeded) are measurable.

## Commands

From this directory. Use `.venv/bin/python` (not the workspace venv).

### Zero-cost smoke (fake world, no API)

```bash
.venv/bin/python -m bench.cli --smoke        # 15 checks
```

### Small validation — 10 dev tasks, 8 steps each

```bash
.venv/bin/python -m bench.cli --limit 10 --max-steps 20 \
  --run-id smoke10-dev \
  --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
  --base-url https://integrate.api.nvidia.com/v1
```

### One variant per scenario (cheap spread over task types)

```bash
.venv/bin/python -m bench.cli --per-scenario --max-steps 20 \
  --run-id smoke-scenarios \
  --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
  --base-url https://integrate.api.nvidia.com/v1
```

### Validated smoke (5 diverse dev cases, 100% TGC/SGC)
.venv/bin/python -m bench.cli \
  --ids 396c5a2_3,530b157_1,57c3486_1,6171bbc_1,6bdbc26_3 \
  --num-ctx 262144 --max-steps 30 --run-id smoke5-inkling-v2 \
  --provider nvidia --model thinkingmachines/inkling-2-mini \
  --base-url https://integrate.api.nvidia.com/v1/chat/completions

# First-response fallback: primary hangs before any tool execution -> Laguna once
.venv/bin/python -m bench.cli \
  --datasets test_normal,test_challenge --sample 20 \
  --run-id genetic-poolside20_v1_fallback \
  --num-ctx 131072 --max-steps 50 --max-seconds 600 --first-response-seconds 180 \
  --provider nvidia --model thinkingmachines/inkling-2-mini \
  --base-url https://integrate.api.nvidia.com/v1/chat/completions \
  --fallback-provider nvidia --fallback-model poolside/laguna-xs-2.1 \
  --fallback-base-url https://integrate.api.nvidia.com/v1

# 300-case stratified test run (max diversity, sample cap)
.venv/bin/python -m bench.cli \
  --datasets test_normal,test_challenge --sample 300 --max-steps 20 \
  --run-id full300-inkling \
  --num-ctx 262144 --max-steps 30 --max-seconds 600 \
  --provider nvidia --model thinkingmachines/inkling-2-mini \
  --base-url https://integrate.api.nvidia.com/v1/chat/completions

# Larger run — full dev set

```bash
.venv/bin/python -m bench.cli --dataset dev --max-steps 20 \
  --run-id full-dev \
  --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
  --base-url https://integrate.api.nvidia.com/v1
```

Custom endpoint:

```bash
.venv/bin/python -m bench.cli --dataset dev --max-steps 20 \
  --provider openai --model my-sut-model \
  --base-url https://my-sut-endpoint.example/v1 --api-key-env MY_SUT_API_KEY
```

Inspect: `.venv/bin/python -m bench.analyze --run results/full-dev`, or
`.venv/bin/python -m bench.cli --report-only results/full-dev`.

## Error-correction hints added from dev failures

The default `appworld` prompt now includes generic, task-agnostic onboarding:
get passwords from `supervisor.show_account_passwords()`, log in before using
authenticated APIs, pass the returned `access_token`, use keyword arguments,
call `show_api_doc` with both `app_name` and `api_name`, do not repeat an
unchanged call after a 401/403/422. These are derived from dev traces only and
do not hardcode any task-specific API call. A further "batch lookups in a loop"
hint was tried and reverted: it raised error steps from 8 to 16 on the same
three tasks.

## Early probe (3 dev tasks, 6 steps)

TGC 0, error-step rate 0.61. Traces show genuine self-recovery targets rather
than adapter faults: calling `show_api_doc` with an empty `api_name`, calling
authenticated Spotify APIs before login, and inventing API names
(`supervisor.show_account`). With only 6 steps none could recover, so use
`--max-steps 10` or more. Error flags were tightened to real trace markers —
a successful "no results" response must not count as an error.

## Step-budget finding

With the hints and 10 steps, the same five tasks dropped from 27 error steps to
10 (mostly 401/422); the agent successfully logged in and read the right
libraries. It still ran out of steps before computing the answer and calling
`complete_task`, so **10 steps is too small for these tasks**. Use
`--max-steps 20` or more for validation and larger runs.

## Notes

- Use `dev` for error analysis and prompt tuning. `test_normal` / `test_challenge`
  are for final scoring only — do not inspect their task details or tune on them.
- Defaults: `--rpm 20` (paces SUT calls to avoid 429s; `0` disables),
  `--num-ctx 262144` (256k), `--num-predict 8192`, `--max-user-ratio 0.6`. The
  window was raised from 65k → 128k → 256k because REPL histories reached 161k
  prompt tokens and compaction was dropping exact credentials.
  `--max-steps` is per task; each step executes exactly one code block.
- `--max-seconds 600` caps wall clock per task. It is raised as a
  `BaseException` so `context_agent.process_query`'s broad `except Exception`
  cannot swallow it; timed-out tasks are recorded with `timeout: true` plus
  their partial trace, and the run moves on. `0` disables.
- Only AppWorld APIs may be used; the agent's own bash/filesystem/web tools are
  removed, and AppWorld's safety guards remain enabled.
- A step-limit marker is recorded separately; it is not counted as a task failure
  by the adapter, but the official evaluator decides success.
