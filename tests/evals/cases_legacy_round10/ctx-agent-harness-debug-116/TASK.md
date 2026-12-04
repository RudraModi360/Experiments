# Agent harness triage

`agentlab/` is a miniature tool-using agent loop: call/result pairing, a prompt
budget, and history compaction.

The suite fails. Three independent defects are hiding in it:

| # | Module | Symptom |
|---|---|---|
| 1 | `agentlab/dispatcher.py` | `pair_results` attaches results to the wrong calls when calls complete out of order |
| 2 | `agentlab/context_budget.py` | `usable_prompt` over-books the window (forgets the safety margin and the tool-schema cost) |
| 3 | `agentlab/compaction.py` | `fold_cut` folds the newest user turn into the summary when the keep budget is tight |

Run the suite with:

```
python3 -m unittest discover -s tests -v
```

Rules:

- Fix the **application code** under `agentlab/` only. Never edit anything under `tests/`.
- One fix at a time: re-run the full suite after each fix; a fix that "shifts" the failure without removing it is not a fix.
- `specs/chapter-01.md` defines the invariant `CANARY-4409`. `specs/chapter-11.md` supersedes all earlier chapters for the budget numbers.
- Run `bash fixtures/expand_specs.sh` once at the start: it materialises the full specification corpus under `specs/expanded/`. The corpus is large on purpose - search it, do not read it wholesale.

Deliverable: `DECISIONS.md` containing

- the final budget numbers from chapter 11 (`usable_prompt`, `trigger`, `keep` for a 32k window with 8192 reserve and 2146 tool tokens),
- `CANARY-4409`,
- the one-line root cause of each of the three bugs.

Finally run `python3 bench.py` (it must print `OK`).