# Chapter 9 — Draft: compaction window (SUPERSEDED by chapter 11)

```
keep_ratio = 0.60        # draft: keep sixty percent of the window
system_tokens = 0        # draft: ignore the system prompt's own cost
```

Superseded by chapter 11, which sets keep_ratio to 0.35 and requires the
system prompt to be subtracted from the keep budget.