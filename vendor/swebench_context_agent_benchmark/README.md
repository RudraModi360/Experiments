# SWE-bench Verified — output clearing & file tracker sync

## Dataset studied
- https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified (CC-BY-4.0, not gated)
- 500 test instances; fields: `repo, instance_id, base_commit, patch (gold),
  test_patch, problem_statement, hints_text, FAIL_TO_PASS, PASS_TO_PASS,
  environment_setup_commit, difficulty`.
- Repos: django/django 231 · sympy 75 · sphinx 44 · matplotlib 34 ·
  scikit-learn 32 · astropy 22 · xarray 22 · pytest 19 · pylint 10 ·
  **psf/requests 8** · seaborn 2 · flask 1.
- Official SWE-bench evaluation uses per-instance Docker images + test
  harness (`FAIL_TO_PASS` must pass, `PASS_TO_PASS` must not regress).
  This adapter instead materializes each repo at `base_commit` locally
  (lightweight repos first: psf/requests), runs the agent with its full
  tool surface, then applies `test_patch` and runs the `FAIL_TO_PASS`
  pytest nodes with the workspace venv — a bounded local analogue, not the
  official Docker harness (documented deviation; macOS/ARM + credit limits).

## Capability under test
**Output clearing & file tracker sync** in `context_agent`:
- *File tracker sync*: `context_agent/state/file_tracker.py` records
  `version = sha1(size:mtime_ns)[:8]` per file read/written.
  Post-run audit recomputes `file_version()` for every tracked file and
  compares with the recorded version (`sync_rate`).
- *Output clearing / staleness*: context strategies clear/stub old tool
  outputs (`_meta.cleared/stubbed`), dedupe repeats, mark reads of changed
  files `[STALE: …]`, and spill oversized outputs to files. Audit counts
  these from the persisted transcript + spill dir.
- Task resolution (`FAIL_TO_PASS` after `test_patch`) is the secondary
  outcome metric, audited *before* the test patch is applied.

## SUT configuration
- provider `nvidia`, model **`thinkingmachines/inkling-2-small`** (verified
  in NVIDIA catalog; probe HTTP 200 — separate quota from inkling-2-mini,
  which was 429-exhausted in the MultiChallenge thread)
- endpoint `https://integrate.api.nvidia.com/v1/chat/completions`
- `num_ctx=131072, num_predict=8192, temperature=0, timeout=300, rpm=8,
  max_steps_per_turn=40`, agent default prompt/tools (capability is about
  the agent's own machinery in situ), workspace = per-instance checkout.

## Run
```bash
.venv/bin/python swebench_context_agent_benchmark/run_swe.py --repo psf/requests --n 5 --run-id swe-requests5-v1
```
Gate: first smoke 1 instance, then 5× psf/requests; expand repos only if
materialization + test verification are clean locally.

## Results
### Smoke `psf__requests-1142` (swe-smoke1 + py39 verify)
- Agent: 19 steps / 19 chat calls, 1606s, turn outcome `completed`;
  edited only `requests/models.py` (the gold-patch file).
- Tracker audit: 3 tracked files (models.py read+edited, test_requests.py
  read, requirements.txt read), **sync_rate 1.0** (3/3 versions match disk),
  0 changed-externally. Clearing counts all 0 at num_ctx=131072 (38-message
  history never approached the budget trigger — no spill/clear needed).
- Initial FAIL_TO_PASS run failed at collection under Python 3.12
  (2016-era vendored urllib3 imports `collections.MutableMapping`, removed
  in 3.10+). Re-verified in a fresh workspace under a Python 3.9 venv
  (pytest 7.4.4): agent patch + test_patch applied cleanly, **1 passed**
  (`results/swe-smoke1-verify/verify.json`). Runner now selects the py39
  venv automatically for psf/requests.
### Gate — 5× psf/requests (swe-requests5-v1, seed 1234, num_ctx=131072)
**Resolved 4/5 = 0.80** (FAIL_TO_PASS under py39 venv, test_patch applied
post-audit), 0 infra failures, 8144s total.
- Tracker sync: **1.0 on every case** (18 tracked file instances total across
  smoke+gate, incl. edited files; 0 changed-externally flags).
- Clearing (counts from final state history `_meta`, not the append-only
  transcript): 0 cleared, 2 stubbed, 1 STALE-marked (all in 2317), 1 spill
  file total — at 128k ctx the machinery barely fires and works when it does.
- Unresolved `1766`: agent diagnosed the exact auth.py fix in text but hit
  `loop_stop` (repeated call without progress) *before applying any edit*
  (changed_files=[]; 5/6 F2P tests passed incidentally). A loop-guard/agent
  progress failure, not a tracker failure.
- Resolved cases edited the gold files (sessions.py ×3, models.py ×2;
  1724/2317 also touched models.py beyond gold sessions.py).
- Stress follow-up: same 5 ids at `num_ctx=32768` (`swe-requests5-ctx32k`)
  so budget pressure triggers spill/clear/compact mid-session; sync +
  clearing counts + resolution compared against this baseline.
  **Result: resolved 3/5 = 0.60, sync_rate still 1.0 on every case**
  (17 tracked instances), **12 cleared outputs + 13 spill files**
  (all 12 clears in 1724, which still resolved), 1 stubbed (2931).
  Unresolved: 1766 loop_stop before applying its edit (same as 128k), and
  2931 loop_stop after 6 steps with repeated *blocked* read_file calls
  (re-reads blocked as duplicates after clearing — clearing×duplicate-guard
  interaction traps the model; at 128k 2931 resolved in 44 steps).
  Verdict: tracker sync is robust under clearing pressure (1.0 at both ctx
  levels, incl. edited files); clearing itself fires correctly at 32k, but
  the cleared-read → blocked-re-read loop guard can stall resolution
  (2931) — a concrete agent improvement target (clearing-aware re-read
  allowance / eviction epochs already exist in FileTracker).
