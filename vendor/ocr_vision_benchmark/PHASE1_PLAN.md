# OCR capability benchmark — Phase 1 study & plan

**Outcome 2026-12-21:** approved 10/dataset (30), natural `view_image`, local
Inkling-2-Mini GGUF (NVIDIA nemotron VL hit repeated 503s). Smoke 3/4 after
ChartQA numeric-extraction scorer fix (sole miss: handwritten math transcription).
Full slice: **26/30 = 86.7%** (DocVQA 10/10 ANLS 1.0, ChartQA 8/10, OCRBench 8/10;
strict no-extraction scoring would be 22/30). See `README.md`.

Capability: **OCR / visual text extraction** — dense document reading, form/receipt
key-value extraction, handwriting, scene text, and chart reading, with vision enabled.
This is the first true vision-*capability* round (prior vision rounds measured
discipline: BFCL false-trigger 0%, Terminal-Bench 0 vision calls). User directive for
this round: **test on 10 only** (dense OCR, documents, charts) across OCRBench +
DocVQA + ChartQA — this explicit cap overrides the default 300-sample Phase-4 rule
for this round.

## Datasets (downloaded & verified in this dir only)

| Dataset | File in `data/` | Rows | Size | SHA256 |
|---|---|---:|---:|---|
| `echo840/OCRBench` test | `ocrbench/test.parquet` | 1,000 | 67.6MB | in `data/SHA256SUMS` |
| `lmms-lab-encoder/DocVQA` validation (shard 0/6 pool) | `docvqa/validation-00000-of-00006.parquet` | 892 (of 5,349 val) | 114.8MB | in `data/SHA256SUMS` |
| `HuggingFaceM4/ChartQA` val | `chartqa/val.parquet` | 1,920 | 50.2MB | in `data/SHA256SUMS` |

Notes: `lmms-lab/DocVQA` now redirects to `lmms-lab-encoder/DocVQA` (9.5GB full —
only validation shard 0 downloaded as the sampling pool; test labels are withheld
upstream, so validation is the scored split). Sizes downloaded match HF
`x-linked-size` exactly. A local `.venv` (pyarrow + pillow) is used only for data
inspection/extraction; the agent runtime reuses the root `.venv` like sibling benches.

### Distributions (verified by reading the parquets)

- **OCRBench** — 10 `question_type` groups: Scene Text-centric VQA 200, Doc-oriented
  VQA 200, Key Information Extraction 200, Handwritten Math Expressions 100, and six
  50-row recognition groups (Regular / Irregular / Artistic / Handwriting / Digit
  String / Non-Semantic). 25 source datasets (IIIT5K, IAM, SROIE receipts, FUNSD
  forms, docVQA, ChartQA, infographicVQA, HME100k math, …). Fields: `dataset`,
  `question`, `question_type`, `answer` (list), `image`.
- **DocVQA validation** (shard 0) — `question_types`: layout 297, table/list 253,
  free_text 157, form 150, figure/diagram 40, handwritten 32, Image/Photo 31,
  others 24. Fields: `questionId`, `question`, `image`, `answers` (list, ~10 golds),
  `docId`. Median page ≈1679×2339px, ~235KB (dense A4 scans).
- **ChartQA val** — 960 human + 960 machine questions. Fields: `image`, `query`,
  `label` (list). Median ≈405×375px.

## Agent vision path (study of `context_agent/`)

- `view_image(path, detail, x/y/w/h)` is the only vision tool: downloads/shows inline,
  `detail='auto'` caps at ≤1568px, `'high'` at ≤3072px — for dense DocVQA pages the
  agent must choose `high` and/or crop regions, a real capability dimension.
  `read_file` on an image redirects to `view_image`.
- Direct attach also exists: `process_query(text, images=[...])` ingests images into
  the first user turn (`max_images_per_message` default 4).
- If the endpoint rejects image input, the agent strips images to text placeholders
  for the rest of the turn/session (`_vision_rejected`) — the harness must detect
  this from traces, or OCR failures will masquerade as model errors.
- Prior rounds never exercised a successful `view_image` call (BFCL/TB: 0 calls), so
  endpoint acceptance (NVIDIA nemotron VL) is unproven — Phase-2 smoke must verify
  an image actually reaches the model (trace shows `image_url` parts / no rejection).

## Scoring (as specified)

- **OCRBench:** case-insensitive normalized exact/substring match vs gold answers.
- **DocVQA:** ANLS — max normalized Levenshtein similarity over the gold answer list.
- **ChartQA:** relaxed accuracy — numeric answers within 5%, else case-insensitive
  normalized exact match.
- Answer extraction: prompt asks for the short answer only; scorer also tries
  substring containment for verbose replies (logged separately).

## Proposed slice (pending sample-size decision)

Stratified, never sequential. Smoke (Phase 2, 4 cases): one OCRBench
Key-Information-Extraction receipt/form, one OCRBench handwritten-math or
handwriting row, one DocVQA table/list page, one ChartQA human numeric question.

- If **10 total**: 4 OCRBench (KIE, Doc-VQA, Handwriting-Math, Scene-VQA) +
  3 DocVQA (table/list, form, layout) + 3 ChartQA (2 human numeric, 1 machine).
- If **10/dataset (30)**: OCRBench 10 = 1 per `question_type`; DocVQA 10 stratified
  by `question_types`; ChartQA 10 = 5 human / 5 machine.

## Phase 2 design (after approval, no code yet)

`bench/` harness in this dir only: extract selected rows to image files + manifest,
fresh agent home per case, real end-to-end run (natural `view_image` usage or direct
attach per decision), full traces (tool calls incl. view_image detail/crop, image
rejection flags, LLM stats), deterministic scorers above, `results/<run-id>/`
records+summary. Smoke gate ≥80% on the smoke set before the full slice; failures
split into harness vs agent gaps (no-view, downscale-too-far, verbose answer,
wrong-region crop, endpoint rejection).
