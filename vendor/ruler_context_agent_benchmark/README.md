# RULER-style benchmark for `context_agent` — High-utilisation context budget stress

## Source studied
- https://github.com/NVIDIA/RULER (cloned to `RULER/` in this folder; paper:
  "What's the Real Context Size of Your Long-Context Language Models?")
- RULER generates synthetic long-context examples at configurable sequence
  lengths across 4 categories / 13 tasks: Retrieval (niah variants),
  Multi-hop Tracing (variable_tracking), Aggregation
  (common_words_extraction, freq_words_extraction), QA (SQuAD/HotpotQA).
  Scoring is `string_match_all` (fraction of gold strings found in the
  prediction, case-insensitive) — see `RULER/scripts/eval/synthetic/constants.py`.
- This adapter implements the **`niah_single_1`** (noise haystack),
  **`vt`** (1 chain, 4 hops) and **`cwe`** (freq_cw=30, freq_ucw=3, num_cw=10)
  configurations from `RULER/scripts/synthetic.yaml`, using the exact prompt
  templates from `RULER/scripts/data/synthetic/constants.py`, the repo's
  `english_words.json` word pool for CWE, and the official metric.
  Deviations (documented): haystack is the RULER noise sentence (not PG19
  essays), length targeting uses context_agent's own TokenCounter instead of
  a model tokenizer, and VT has no few-shot example.

## Capability under test
**High utilisation context budget stress (80–95% of num_ctx).** Each case's
prompt is sized to ≈80% / 87.5% / 95% of `num_ctx=32768` (measured with the
agent's TokenCounter). This stresses the agent's own budget machinery, not
just the raw model: at these fills the agent spills oversized user messages
to files and must retrieve/search them with its tools within `max_steps=8`.
Both utilisations are recorded per case: `est_utilization` (prompt as built)
and `api_max_utilization` (largest request actually sent after agent budget
handling). Note one CWE case sent a 2.12×num_ctx request (69,572 tokens —
a full spill-file read result re-entered history); the server accepted it
(model context > num_ctx) and it scored 1.0, but it shows the agent's cap is
soft for tool-result payloads.

## SUT configuration
- provider `nvidia`, model **`qwen/qwen4-35b-a3b`**, endpoint
  `https://integrate.api.nvidia.com/v1/chat/completions`
- `num_ctx=32768, num_predict=8192, temperature=0, timeout=300, rpm=8,
  max_steps=8`, tools kept (spill recovery path is part of the agent under test)
- prompt: neutral `ruler` prompt (answer from provided text; retrieve spilled
  text via tools if not fully visible)

## Run
```bash
.venv/bin/python ruler_context_agent_benchmark/run_ruler.py --run-id ruler-gate18
```
Gate matrix: 3 tasks × fractions {0.80, 0.875, 0.95} × 2 seeds = 18 cases.

## Results — gate18 (seed_base 42)
Mean `string_match_all` **0.9444**, exact-match **16/18 = 0.8889**, 0 infra failures.

| task | n | mean | exact |
|---|---:|---:|---:|
| niah | 6 | 1.0000 | 1.0000 |
| variable_tracking | 6 | 1.0000 | 1.0000 |
| common_words_extraction | 6 | 0.8333 | 0.6667 |

By fraction: 0.80 → 1.0000 (exact 1.0) · 0.875 → 0.9167 (exact .8333) ·
0.95 → 0.9167 (exact .8333). All CWE loss is at ≥87.5% (two cases at 0.5:
top-10 list half-wrong from partial-frequency estimates over the spilled
list). NIAH/VT retrieval through the spill path was perfect at every fill
and depth (0.05/0.5). Records: `results/ruler-gate18/summary.md`.
Gate verdict: **>0.80 passed** → expanded sample below.

### Expanded sample — ruler36 (seed 1234, crc32-deterministic seeds)
36 fresh cases (4 seeds/cell): mean **0.9472**, exact **0.8333**, 0 infra.
By task: niah 1.0000 · variable_tracking 0.9833 · CWE 0.8583.
By fraction: 0.80 → 0.9750 · 0.875 → 0.9333 · 0.95 → 0.9333 (exact .8333 each).

### Pooled 54 (gate18 + ruler36) — `results/pooled54-summary.{json,md}`
Mean **0.9463**, exact **0.8519**, 0 infra failures.
- niah: 18/18 exact at every fill (0.80/0.875/0.95) — spill+retrieval path perfect
- variable_tracking: mean 0.9889, exact 17/18
- CWE: mean 0.8500, exact 11/18 — the only degradation locus: at ≥87.5% fill
  CWE mean drops to 0.7833 (exact 3/6 per cell) from frequency-estimation
  errors over the spilled word list (partial reads, miscounts), while at 80%
  it is 0.9833.
- Utilisation curve is flat for retrieval/tracing and bends only for
  aggregation at ≥87.5% — agent context handling holds at 95% fill for
  needle/chain tasks; aggregation over spilled content is the residual limit.
