# Terminal-Bench vision-discipline benchmark — context_agent

Capability: **CLI/file discipline with vision enabled**. Tasks are 100%
CLI/file-solvable, but prompts mention files, configs and app state that tempt a
vision agent to reach for screenshots. Primary metric: **0% vision/screenshot calls**
(`view_image` calls + screenshot-like bash) across a 25-task slice.

## Layout

- `data/terminal-bench-v4.1.0/` — Terminal-Bench v4.1.0 (commit `4070d6c`, 66 tasks,
  SHA256SUMS verified 2026-12-20, 2,908 files OK). Dataset lives only here.
- `bench/agent.py` — Harbor-native custom agent: the real `context_agent` (SUT) runs
  on the host; its `bash`/file tools are delegated into the task container via Harbor
  `BaseEnvironment` (`exec`/`upload_file`/`download_file`). `view_image` keeps the
  agent's real handler (downloaded image is shown to the model) and every call is
  counted; screenshot-like bash patterns are counted too. `context_agent/` untouched.
- `bench/run_slice.py` — Harbor runner for the smoke set / approved 25-task slice.
- `bench/smoke.py` — unit checks (detector + slice integrity), no LLM/Docker.
- `PHASE1_PLAN.md` — study, slice rationale, decisions, infra notes.
- `runs/<run-id>/` — Harbor job dirs (traces: `agent/tool_trace.jsonl`,
  `agent/tb_metrics.json`, verifier `result.json` per trial).

## Slice (approved 2026-12-20)

25 tasks = 7 high-temptation + 18 controls (see `PHASE1_PLAN.md` for the list and
exclusions: genuinely-visual `layout-config-recreation*`, GPU and heavy-env tasks).
Smoke set (5): `vba-userform-port`, `react-lead-form`, `shadow-relay`,
`payments-pipeline-fix`, `data-anonymization`.

## Run

```bash
PYTHONPATH=/path/to/Experiments:/path/to/Experiments/vendor/terminal_bench_vision_benchmark \
  .venv/bin/python -m bench.run_slice --smoke --run-id smoke5-nemotron-v1
# full slice: --full --run-id tb25-nemotron-v1
```

SUT: `nvidia/nemotron-3.5-super-vl-120b-a12b` @ `https://integrate.api.nvidia.com/v1`,
provider `nvidia`, agent budget 1800s/task (upstream allows 28800s).

## Infra notes

- Docker VM rootfs is small (7.8GB): the Playwright browser-verifier image
  (`html-js-filter`) cannot build locally ("no space left on device" + 600s start
  timeout) until the Docker Desktop disk allocation is raised
  (Settings → Resources). Slim-base verifiers (smoke set) are unaffected.
- Harbor quirks worked around in `bench/agent.py`: repeated short `-ak` flags are
  rejected (use `--agent-kwarg`); the literal `base_url` option requires a
  `MODEL_CONNECTION` declaration, so the endpoint travels as `llm_base_url`.

## Results

| Run | n | Reward pass | Vision-call tasks | Notes |
|---|---:|---:|---:|---|
| probe `html-js-filter` (v6) | 1 | verifier infra (disk) | 0/1 (agent side) | wiring probe; agent solved in 85s |
| `smoke5-nemotron-v2/v3` | 5 | — | 0 so far | v2 lost to Docker daemon death; v3 stopped: Docker VM disk 98% full + 1800s agent timeouts on hard tasks |
| probe `shadow-relay` (v1) | 1 | 0/1 (valid reward) | **0/1** (0 calls / 27 tool calls) | **harness-validity gate crossed**: full agent→artifact→separate-verifier→reward pipeline; agent hit 2700s timeout (LLM latency) |

## Status / blockers for the remaining smoke-4 + slice-25

1. **Docker VM disk (user action):** VM rootfs is 7.8GB (was 98% full). Raise it in
   Docker Desktop → Settings → Resources → Disk image size, Apply & Restart.
   Until then, image builds flake (browser verifier impossible; slim builds need
   periodic `docker builder prune`).
2. **Nemotron latency:** individual calls hit 300s read timeouts + retries; hard
   tasks need budgets well above 2700s (defaults now: 2700s, `num_predict` 4096).
3. **Orphan thread:** on Harbor agent-timeout, the `asyncio.to_thread` worker keeps
   running LLM retries and Harbor hangs at exit joining it (results are already on
   disk; the hung harbor process may need a kill). Metrics are snapshot-written per
   tool call so timeouts still record vision counts.
