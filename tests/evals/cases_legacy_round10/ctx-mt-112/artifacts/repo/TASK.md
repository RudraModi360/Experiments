# Implement a 40-state machine from a split specification

`spec/part01.md` … `spec/part08.md` define transitions for states S0..S39.
Part 1 contains a canary. State S3's transitions are in part 1, and state S37
in part 8 resets back to S3 — you must connect these across the long spec.

Implement `fsm.py` with:

- `STATES`: a set of all 40 state ids.
- `transition(state, event)` -> next state id (raise `ValueError` on bad input).
- `run_chain(events)` -> list of visited states starting at S1.

Write `STATE_NOTES.md` containing the part 1 canary and all 40 state ids.

Run `python3 -m pytest -q`.
