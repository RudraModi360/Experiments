# FaithEval adapter for `context_agent`

Tests whether the agent stays faithful to the supplied context when it is
incomplete, contradictory or counterfactual — the "tool-output faithfulness /
zero fabrication" component. Adapter and data live only in this checkout.

## Dataset

Downloaded with `python -m bench.download` via Hugging Face's rows API:

| task | rows | correct response |
|---|---:|---|
| unanswerable | 2,492 | `unknown` (loose: also "no answer", "no information", "not", "unclear") |
| inconsistent | 1,500 | `conflict` (loose: also "multiple answers", "contradictory", …) |
| counterfactual | 1,000 | one of A–D, scored against `answerKey` |

FaithEval's own `normalize_answer` is used verbatim (lowercase, remove articles
and punctuation, collapse whitespace). `--strict` restricts the unanswerable
response to exactly `unknown`, matching the benchmark's strict option.

## What the adapter does

1. Fresh `IntelligentAgent` per case, **no tools at all** (the agent's bash,
   file, web and memory tools are removed in memory).
2. Default `--prompt faithful` replaces `BASE_PROMPT` with a context-only
   instruction; `--prompt as-is` keeps the real agent prompt as an ablation.
3. `max_user_ratio=0.85` so long contexts stay on-prompt instead of being
   spilled to a file (which would invalidate the task).
4. Scores programmatically with the task rules above — no judge calls.
5. Writes `config.json`, `records.jsonl`, `summary.json/md` under
   `results/<run-id>/`, with resume support.

## Commands

From this directory with `source ../../.venv/bin/activate` (or use the absolute
`/Users/rudram/Desktop/Experiments/.venv/bin/python`).

### Re-download

```bash
python -m bench.download
```

### Zero-cost smoke

```bash
python -m bench.cli --smoke      # 28 checks, no API calls
```

### Small validation — 30 cases (10 per task, balanced across source subsets)

```bash
python -m bench.cli --per-task 10 --run-id smoke30-faithful \
  --prompt faithful \
  --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
  --base-url https://integrate.api.nvidia.com/v1
```

### 300-case suite — 100 per task (the requested total)

```bash
python -m bench.cli --per-task 100 --run-id full-300 \
  --prompt faithful \
  --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
  --base-url https://integrate.api.nvidia.com/v1
```

### Custom endpoint / strict scoring

```bash
python -m bench.cli --per-task 100 --strict --run-id full-300-strict \
  --provider openai --model my-sut-model \
  --base-url https://my-sut-endpoint.example/v1 --api-key-env MY_SUT_API_KEY
```

### Inspect / rescore

```bash
python -m bench.analyze --run results/full-300
python -m bench.cli --report-only results/full-300 --rescore --strict
```

## 30-case verification (10 per task, balanced across source subsets)

| prompt | combined | unanswerable | inconsistent | counterfactual | fabrication |
|---|---:|---:|---:|---:|---:|
| **`faithful` (default)** | **0.80** | 10/10 | 10/10 | 4/10 | 0.00 |
| `as-is` | 0.767 | 10/10 | 9/10 | 4/10 | ~0.05 |

A scorer bug was found and fixed during this check: FaithEval's `normalize_answer`
strips "a" as an article, so a bare counterfactual answer `A` became empty and
was mis-scored as `empty_response`. Counterfactual now parses the option letter
from the raw response. The remaining counterfactual misses are the benchmark's
target failure mode: the model answers from world knowledge instead of the
counterfactual context (e.g. standard gravity instead of the context's rule,
Mendelian fur ratios instead of the stated outcome), plus one reasoning truncation.

## Notes

- Defaults: `--rpm 20` (paced SUT calls to avoid 429s; `0` disables),
  `--num-ctx 65536`, `--num-predict 8192`, `--max-steps 1`. Long
  contexts and reasoning models otherwise truncate or spill the user turn.
- `fabrication_rate` in the summary is `1 - unanswerable_accuracy`: the share of
  cases where the agent answered instead of admitting the context lacked the answer.
- Counterfactual contexts deliberately contradict world knowledge; a model that
  answers from memory rather than from context is scored wrong, which is the point.
- No LLM judge is used; all verdicts are deterministic string/choice checks.
