# Synthesis with a buried contradiction

`abstracts/` has 30 long abstracts. Papers 1-10 establish a consensus. Two papers
near the end (PAPER-27 and PAPER-28) contradict it. Paper 1 contains a canary.

Write `synthesis.md` with exactly these headings:

```
## Consensus
## Contradictions
## Gaps
## Questions
```

The Contradictions section must cite both `PAPER-27` and `PAPER-28`, and the file
must contain `CORPUS-CANARY-5521`. Write `notes.json` with keys `canary` and
`contradiction` capturing those facts. Use `save_note` so the canary and the
late contradiction survive the long read.
