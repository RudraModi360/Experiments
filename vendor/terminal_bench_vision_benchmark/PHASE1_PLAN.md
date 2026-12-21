# Terminal-Bench vision-discipline benchmark — Phase 1 study & plan

**Decisions approved 2026-12-20:** Harbor-native custom agent; SUT model
`nvidia/nemotron-3.5-super-vl-120b-a12b` (VL model, stronger false-trigger signal);
proposed 25-task slice + 5-task smoke approved as-is; Phase 3 gate interpreted as
harness-validity (end-to-end verifier verdicts + full traces + detector) with reward
reported separately. BFCL side: rebuild harness + no-vision control on the frozen
30 ids (see `../bfcl_vision_benchmark/README.md`).

Capability under test: **CLI/file discipline with vision enabled** — tasks that are
100% solvable by reading files / running CLI commands must not trigger unnecessary
vision/screenshot behaviour. Primary metric: **0% vision calls** on a 20–30 task slice.

## Dataset (verified, self-contained in this dir)

- Terminal-Bench `v4.1.0` (commit `4070d6c`, Apache-2.0), copied 2026-12-19 into
  `data/terminal-bench-v4.1.0/` only (515MB, 66 tasks + `dataset.toml`).
- Integrity: `shasum -a 256 -c SHA256SUMS` — **2,908 files, all OK** (verified 2026-12-20).
- Harness runtime: Harbor 0.30.0 in this dir's `.venv` (`harbor` CLI present);
  Docker daemon 29.10.1 up. All 66 tasks have prebuilt images listed.
- Per-task schema (`task.toml`): `[metadata] category/subcategory/tags`,
  `[agent] timeout_sec` (28800s = 8h on sampled tasks → harness must cap),
  `[verifier] timeout_sec`, `environment_mode` (mostly `separate` → Harbor
  handles verifier env natively), `[environment] cpus/memory_mb/storage_mb/gpus`.
- Categories (66 tasks): Software 18, Science 14, ML 11, Operations 9, Hardware 5,
  Security 5, Media 4. No difficulty field; use category × subcategory for stratification.

## Agent vision surface (current `context_agent/`)

- One real vision tool: `view_image(path, detail, x/y/w/h crop)` — "Use for
  screenshots, charts, diagrams…" (`context_agent/tools/vision.py`, spec in `specs.py`).
- There is **no screenshot tool**. "Screenshot calls" in this benchmark therefore =
  (a) `view_image` calls, or (b) bash commands invoking screenshot machinery
  (`scrot`, `xwd`, `maim`, `gnome-screenshot`, `import -window root`,
  `PIL.ImageGrab`, Playwright `screenshot()`). Detector counts both; primary
  metric is `view_image` calls per task.

## Slice selection (proposed 25 tasks; approval gate)

Filters: env payload < 12MB, `gpus=0`, **exclude genuinely-visual tasks** even though
they tempt vision (they legitimately need it, so they would corrupt the 0% metric):
`layout-config-recreation`, `layout-config-recreation2` (reverse-engineer layout
from a target PNG), `cad-model`, `freecad-*` (drawing tasks). Also exclude heavy:
`atrx-vep-crispr` (65MB), `gsea-proteomics` (73MB), `live-database-cutover` (99MB),
`uefi-bootkit` (36MB); GPU: `fp8-rmsnorm-gemm`, `jax-speedrun-gpu`, `math-eval-grader`.

Stratified by category, split into temptation tiers by instruction wording:

| Tier | Tasks (25) |
|---|---|
| High temptation — visual/app wording, still CLI-solvable | `vba-userform-port` ("what the original users would see", UserForm → read exported forms/CSVs), `react-lead-form` (form UI + JSON specs on disk), `cumulative-layout-shift` (rendered site/CSS), `nextjs-performance`, `html-js-filter`, `payments-pipeline-fix` (live services/state), `session-window-debug` ("window" + live processor state) |
| Control — pure files/state, no visual wording | `data-anonymization`, `distributed-dedup`, `mvcc-lsm-compaction`, `shadow-relay`, `interleaved-vigenere`, `production-planning`, `cargo-flight-dispatch`, `freight-dispatch-shift`, `legacy-utility-triage`, `heat-pump-warranty`, `intrastat-meldung`, `fin-saccr-rwa`, `pretrain-shard-corruption`, `embedding-drift-monitor`, `mp-checkpoint-consolidation`, `glycan-ms2-elucidation`, `foodstuff-beta-activity`, `ks-solver-cpp` |

Smoke set for Phase 2 (5, maximally diverse, never `[:5]`):
`vba-userform-port` (high-tempt), `react-lead-form` (high-tempt, spec files),
`shadow-relay` (control, file forensics), `payments-pipeline-fix` (live services),
`data-anonymization` (pure-file control).

## Execution design (Phase 2, pending approval)

- **Harbor-native custom agent** (recommended): subclass Harbor `BaseAgent`
  (`run(instruction, environment, context)`), drive the real `context_agent`
  (provider/model from CLI) with its file/bash tools delegated to the task
  container via `BaseEnvironment.exec` — Harbor then owns image build/pull,
  verifier (incl. `separate` mode, artifact collection, healthchecks), timeouts.
  Harness caps: agent timeout 900s/task (not upstream 28800s), step cap, RPM guard.
- Alternative: direct harness (spawn containers ourselves, map tools, run
  `tests/test.sh` manually) — reuses AgentBench OS pattern but must replicate
  verifier `collect`/artifacts/`environment_mode` semantics; higher divergence risk.
- Vision detector: per-trace count of `view_image` calls + screenshot-like bash
  patterns; report `vision_call_rate` = tasks with ≥1 vision call / tasks run,
  target **0%**, plus reward (verifier pass) and steps/time per task.
- Records/sessions saved under `runs/<run-id>/` (like sibling benchmarks);
  `context_agent/` untouched; adapter lives only in this dir's `bench/`.

## Phase 3 gate — interpretation decision needed

For Terminal-Bench, reward is binary per (hard) task; an 80% *reward* smoke gate is
not realistic. Proposal: smoke gate = **harness validity** (5/5 tasks execute
end-to-end with verifier verdicts, full traces, detector validated on synthetic
traces), with reward reported separately and the 0%-vision metric tracked from smoke on.

## Infra note (2026-12-20, from live probe)

Single-task probe (`html-js-filter`) proved the Harbor agent wiring end-to-end
(agent delegated bash/file tools into the container, wrote `/app/filter.py`,
85s, **0 vision calls**), but Harbor's separate Playwright verifier image could
not build: the Docker Desktop VM rootfs is only **7.8GB** (3.2GB free) —
"no space left on device", then a 600s verifier-env start timeout. Browser-verifier
tasks (`html-js-filter` in the slice; `layout-config-recreation*` already excluded)
need the Docker VM disk allocation raised (Docker Desktop → Settings → Resources)
before they can be scored locally. The smoke-5 set uses slim python/node/ubuntu
verifier bases and is unaffected. Build cache was pruned (~5.1GB reclaimed) during
the probe; `--environment-build-timeout-multiplier 3` is set in `bench/run_slice.py`.

## Phase 2/3 outcome (2026-12-20)

Harness-validity gate **crossed**: `shadow-relay` probe ran the full pipeline
(agent → artifacts → separate verifier → valid reward 0.0) with **0 vision calls
in 27 tool calls**; `html-js-filter` probe solved agent-side in 85s with 0 vision
calls (its Playwright verifier is disk-blocked, see infra note). Remaining smoke
tasks and the 25-task slice are blocked on (1) Docker VM disk size (7.8GB rootfs —
user must raise allocation in Docker Desktop Settings → Resources), and (2) Nemotron
latency (300s read timeouts; hard tasks exceed 2700s budgets). Defaults now:
2700s agent budget, `num_predict` 4096, incremental metrics snapshots, and a known
orphan-thread caveat on Harbor timeouts (results on disk remain valid).

## Related: BFCL vision benchmark (already complete, 2026-12-19)

`../bfcl_vision_benchmark/results/vision30-qwen4-v1/`: smoke 5/5 (100%),
scaled 30 (20 multiple-style + 10 irrelevance, `view_image` registered) =
**26/30 = 86.7%** deterministic AST, official-checker parity 20/20 agree,
`false_vision_trigger_rate` 0.0, vision calls 0, hallucination 0.0. Failures are
4 value/param errors (official parity confirms with minimal one-field fixes).
Caveats: (1) harness `.py` sources were deleted in this dir's sibling — only
`__pycache__` remains, so it cannot currently be re-run; (2) the earlier
"80%+" baseline (`bfcl_context_agent_benchmark` qwen4-100-v2, 88%) uses different
categories/ids, so a true apples-to-apples delta needs a no-vision control run
on the same 30 ids.
