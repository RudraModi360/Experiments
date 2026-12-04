# Five-turn schema migration

The schema evolves across turns: v1 (initial file), v2 (turn 3) and v3 (turn 5).
Each migration must make the previous version invalid. The final validator must
accept only v3 records and reject v1 and v2. Keep the canary from turn 5 inside
`data/records.json`.

Run `node --test tests/*.test.mjs`.
