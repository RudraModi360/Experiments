# ScreenSpot-Pro macOS retina grounding — Phase 1 study & plan

Capability: **screenshot reading / GUI grounding on macOS retina screenshots** —
given a full-screen macOS screenshot and a natural-language instruction, locate the
target UI element. User-directed SUT: NVIDIA `qwen/qwen4-35b-a3b` @
`https://integrate.api.nvidia.com/v1/chat/completions`, reasoning **medium**.
Plan: smoke-30 → threshold check → 100-sample run if it passes.

## Dataset (verified in this dir)

- `Voxel51/ScreenSpot-Pro` (FiftyOne export; official ScreenSpot-Pro): **1,581**
  screenshots, annotations in `data/samples.json` (downloaded, 1.77MB) +
  `data/metadata.json`. Images are individual PNGs under `data/` upstream — only
  selected slice images are downloaded (macOS subset totals 2.41GB).
- Schema per row: `filepath`, `ui_id`, `instruction`,
  `application.label`, `group.label` (Dev/Office/Scientific/OS/Creative/CAD),
  `platform.label` (macos/windows/linux),
  `action_detection.bounding_box` = **[x, y, w, h] normalized 0–1**,
  `metadata.width/height/size_bytes`.
- **macOS subset (this round): 604 rows** — Dev 254, Office 148, Scientific 93,
  OS 65, Creative 44; apps: matlab, word, android_studio, pycharm, macos_common,
  excel, vscode, davinci, vmware. Median screenshot **3456×2160** (retina),
  median PNG 3.2MB. Target boxes are tiny: median width 2.3% of screen width,
  46% narrower than 2% — precision grounding, not coarse clicking.

## Eval design (proposed)

- Natural mode (consistent with OCR round): screenshot copied into a fresh agent
  home; prompt points at it and asks the agent to `view_image` (high detail /
  crops at its discretion) and answer with **only** the target center as relative
  integers `{"x": …, "y": …}` in 0–1000 space.
- Scorer: parse ints from the reply; convert to normalized coords; correct iff the
  point lies inside the gold bbox. Also log pixel-error distance to bbox center
  for near-miss analysis. Unparseable/no-coords = incorrect.
- Slice: macOS-only, seeded stratified by group (proportional): smoke-30 ≈
  Dev 13 / Office 7 / Scientific 5 / OS 3 / Creative 2; the 100-sample run scales
  the same strata (Dev 42 / Office 25 / Scientific 15 / OS 11 / Creative 7),
  smoke-30 nested inside it. Never sequential.
- Threshold: smoke-30 grounding accuracy **≥80%** → proceed to 100; below →
  trace refinement loop (view detail/crop behaviour, coordinate format) and report.

## Endpoint findings (2026-12-21 probes — decision needed)

1. **NVIDIA vision screening is down right now.** Text chat works (HTTP 200), but
   every image request fails: data-URI images → `503 content safety screening is
   temporarily unavailable` for both `qwen/qwen4-35b-a3b` **and**
   `nvidia/nemotron-3.5-super-vl-120b-a12b` (endpoint-wide, 6 attempts);
   URL-hosted image on qwen4 → `422 input rejected by content safety screening`.
   (Nemotron VL image input worked on this endpoint earlier today in the OCR
   smoke, so this is a current upstream outage, not a model property.)
2. **`reasoning_effort="medium"` is rejected by this endpoint** (HTTP 422 on a
   text-only request). The agent sends exactly this key from
   `Config.reasoning_effort`. `chat_template_kwargs` variants are accepted (200)
   but show no measurable effect on a trivial probe. So "medium" cannot be set
   the standard way on NVIDIA qwen4 today; options: leave default (server decides),
   ignore unknown-field risk, or use the local endpoint where Splash honors
   reasoning efforts (minimal…xhigh; default high — medium selectable there).
3. Local endpoint alternative is proven for vision: Splash
   `unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS` @ `127.0.0.1:8000/v1` accepted images
   and read a synthetic screenshot correctly in the OCR round.

## Phase 2 (after endpoint decision)

`bench/` harness in this dir only (extract → runner → score → cli, mirroring the
OCR bench): fresh agent home per case, real end-to-end runs, full traces
(view_image calls incl. crops, parsed coords, pixel error), `results/<run-id>/`.
No `context_agent/` changes; reasoning level set via harness Config only.
