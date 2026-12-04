# Chapter 11 — Budget policy (AUTHORITATIVE — supersedes chapters 3, 6 and 9)

Window 32768 tokens, reply reserve 8192 tokens, tool schemas cost 2146 tokens.

```
usable_prompt = (32768 - 8192) * 0.92 - 2146 = 20463
trigger       = 15347   (0.75 of usable)
clear_target  = 12687   (0.62 of usable)
keep          = 7162    (0.35 of usable)
```

Constants:

```
SAFETY_MARGIN = 0.92
TRIGGER_RATIO = 0.75
CLEAR_TARGET_RATIO = 0.62
KEEP_RATIO = 0.35
```

Two consequences that matter for the code:

1. `usable_prompt` must apply the safety margin **and** subtract the tool-schema
   cost, or every threshold derived from it describes a window the model cannot
   actually be given.
2. Compaction folds the oldest whole units until the kept history fits
   `keep - system_tokens`, but it never folds the newest unit: the newest unit
   contains the request the agent is currently answering.

At a 16384-token window with a 4096 reserve the same formulas give:

```
usable_prompt = 9158
trigger       = 6868
keep          = 3205
```

The CANARY-4409 invariant from chapter 1 is unchanged.