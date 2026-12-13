# JSONSchemaBench adapter for `context_agent`

Tests whether the agent can emit a JSON value that satisfies a real-world JSON
Schema — the "tool schema adherence and edge-case formatting" component. The
adapter lives in this checkout only; `context_agent/` and `tests/` are untouched.

## Dataset

Downloaded with `python -m bench.download` into `data/` using Hugging Face's
rows API (no parquet/pyarrow needed):

- `Github_trivial/test` — 134 schemas
- `Github_easy/test` — 577 schemas
- `Glaiveai2K/test` — 513 schemas (function-call schemas)

Each case has `json_schema` and `unique_id`. All downloaded schemas pass
`jsonschema`'s own `check_schema`. The small `jsonschema` package was installed
into the workspace venv for validation.

## Modes

- `--mode tool` (default): the schema becomes the parameters of one tool
  (`emit_instance`) and the agent must call it with a valid instance. Non-object
  root schemas are wrapped as `{"value": <instance>}` because tool parameters
  must be objects; validation unwraps first.
- `--mode text`: no tools; the full schema is placed in the prompt and the agent
  must reply with only the JSON value. Useful as an ablation.

Validation uses `jsonschema.validators.validator_for(schema)` with the
original schema (draft-04 etc.). `format` keywords are **not** checked by
default (standard JSON Schema behaviour); add `--check-formats` if desired.
Each case records the instance, validator name, error type and message.

## Commands

From this directory with `source ../../.venv/bin/activate` (or use the absolute
`/Users/rudram/Desktop/Experiments/.venv/bin/python`).

### Re-download data

```bash
python -m bench.download --configs Github_trivial,Github_easy,Glaiveai2K --split test
```

### Zero-cost smoke

```bash
python -m bench.cli --smoke      # 27 checks, no API calls
```

### Live 20-case smoke — custom SUT endpoint

```bash
python -m bench.cli \
  --stratified 7 --limit 20 --run-id smoke20-tool-as-is \
  --mode tool \
  --provider nvidia --model nvidia/nemotron-3.5-lightning-30b-a3b \
  --base-url https://integrate.api.nvidia.com/v1
```

### Custom OpenAI-compatible endpoint

```bash
python -m bench.cli \
  --mode tool --prompt discipline \
  --provider openai --model my-sut-model \
  --base-url https://my-sut-endpoint.example/v1 --api-key-env MY_SUT_API_KEY \
  --configs Github_easy,Glaiveai2K --run-id full-v1
```

### Inspect / revalidate

```bash
python -m bench.cli --report-only results/full-v1
python -m bench.cli --report-only results/full-v1 --rescore --check-formats
python -m bench.analyze --run results/full-v1
```

Results land in `results/<run-id>/`: `config.json`, `records.jsonl` (full
diagnostics), `instances.jsonl` (id, instance, validity), `summary.json/md`.
Re-running a run-id resumes skipped schemas.

## 20-case verification (same ids, 7 Github_trivial / 7 Github_easy / 6 Glaiveai2K)

| mode / prompt | valid rate | Github_trivial | Github_easy | Glaiveai2K | parse failures |
|---|---:|---:|---:|---:|---:|
| `tool` + `as-is` (default) | **0.95** | 7/7 | 6/7 | 6/6 | 0 |
| `tool` + `discipline` | 0.75 | 6/7 | 5/7 | 4/6 | 3/20 |

Here the `discipline` prompt **hurts**: three replies spent the whole 8192-token
budget on reasoning (`finish_reason=length`, no instance) and one used the
schema `title` as a property name. Use the default `as-is` prompt for this
benchmark. The single `as-is` failure was an array-root schema where the agent
emitted an object instead of an array.

## Notes

- 13 schemas in Glaiveai2K are known unsatisfiable upstream; they remain in the
  dataset and count as failures against the 1,694/1,707 ceiling.
- Tool schemas are passed through largely unchanged except `$schema`, `$id`,
  `id` and `default` are stripped for chat-completion API compatibility. An API
  that rejects a schema is recorded as `infra_failure`, not a model error.
- A schema with `properties` but no top-level `type` is treated as an object
  root (not wrapped). Wrapping those turns a valid object into a JSON string.
- `--rpm` defaults to 20 (SUT calls are spaced to avoid 429s; `0` disables).
- `--num-predict` defaults to 8192 and `--max-steps` to 1; the harness suppresses
  the extra wrap-up LLM call and records `finish_reason`. On the NVIDIA reasoning
  endpoint a few replies still spend the whole budget on thought
  (`finish_reason=length`, empty instance); raise `--num-predict` to 16384 if
  that matters. HTTP 429 retries come from `context_agent`'s adapter.
- `step_limit_rate` is expected to be ~1.0: every case is a single tool call.
- The scorer validates the emitted instance; it does not measure constrained
  decoding speed or token-mask coverage as the original benchmark does.
