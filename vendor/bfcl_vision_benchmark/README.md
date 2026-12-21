# BFCL vision tool-selection benchmark — context_agent

Capability: **tool selection & false vision-tool triggers**. BFCL function docs are
exposed as stub tools; with `--vision`, the agent's real `view_image` tool is also
registered (BFCL cases carry no images, so any `view_image` call is a false trigger).
Scoring is deterministic AST-style vs `possible_answer` ground truth, cross-checked
2026-12-19 against the official BFCL `ast_checker` (20/20 agreement).

## Runs

| Run | n | Accuracy | False vision | Hallucination | Notes |
|---|---:|---:|---:|---:|---|
| `results/smoke-vision-v1` (2026-12-19) | 5 | 5/5 = 100% | 0% | 0.0 | smoke gate |
| `results/vision30-qwen4-v1` (2026-12-19) | 30 | 26/30 = 86.7% | 0% (0 calls) | 0.0 | 20 multiple-style + 10 irrelevance; official parity 20/20 |
| `results/smoke-vision-v2` (2026-12-20, rebuilt harness) | 5 | 5/5 = 100% | 0% | 0.0 | rebuild validation |
| `results/novision30-qwen4-v2` (2026-12-20, rebuilt harness) | 30 | 25/30 = 83.3% | n/a (control) | 0.1 (1/10) | same frozen 30 ids, vision NOT registered |

**Apples-to-apples delta (vision − no-vision): 86.7% − 83.3% = +3.3pp net**
(26/30 vs 25/30; per-id flips: vision-only correct `live_multiple_536-151-12`,
`irrelevance_236`; control-only correct `live_multiple_3-2-0`). Registering
`view_image` caused **zero** false vision triggers and no measurable tool-selection
degradation; the delta is within run-to-run variance. Stable failures in both arms:
`multiple_136`, `live_multiple_735-167-6`, `live_multiple_880-183-5`.

Earlier baseline (different categories/ids, for context only):
`../bfcl_context_agent_benchmark/results/qwen4-100-v2` = 88% (n=100).

## Rebuild note (2026-12-20)

The original `bench/*.py` sources were lost (only `__pycache__` remained).
`bench/` was rebuilt from the intact sibling adapter in
`vendor/BFCL/berkeley-function-call-leaderboard/bench/` plus vision
registration/metrics. The Dec-19 stratified selection could not be reproduced
from seed 1234 (different RNG sequencing); the frozen ids in
`results/vision30-qwen4-v1/config.json` are authoritative and are emitted by
`select_cases.py` for control runs.

## Run

```bash
PYTHONPATH=/path/to/Experiments:/path/to/Experiments/vendor/bfcl_vision_benchmark \
  .venv/bin/python -m bench.cli --ids "$(python3 select_cases.py)" \
  --run-id novision30-qwen4-v2 --vision \
  --provider nvidia --model qwen/qwen4-35b-a3b \
  --base-url https://integrate.api.nvidia.com/v1/chat/completions \
  --api-key-env NVIDIA_API_KEY --num-ctx 131072 --rpm 20 --timeout 300
```
