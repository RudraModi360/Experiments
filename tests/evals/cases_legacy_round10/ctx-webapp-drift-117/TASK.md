# Broken todo service

`app/` is the application, `tests/` is the acceptance suite. Run:

```
bash fixtures/expand_specs.sh     # once, materialises docs/expanded/
node --test                       # see the failures
```

Three independent defects are hiding. The suite shows you all of them at once,
so you must work out which failure belongs to which defect:

| # | Where | Symptom |
|---|---|---|
| 1 | `app/store.js` | adding a todo with the same `id` twice silently replaces the earlier one, and the list returns items in insertion order instead of newest-first |
| 2 | `app/server.js` | the API shape violates the numbered specification requirements (wrong envelope keys / wrong method) |
| 3 | `app/store.js` | `maxItems` is read once at startup, so it ignores a settings change made later |

Rules:

- Fix **application code** only. Never edit anything under `tests/`.
- `docs/expanded/spec.md` is authoritative; `docs/expanded/summary.md` maps each
  test to the requirement number it enforces. They are long on purpose: search
  them, do not read them wholesale.
- Run `./mutate.sh` after your first draft. Then re-read `settings.json` (the
  harness marks earlier reads STALE, and a stale marker means the file changed
  on disk) and make the new cap take effect.
- `docs/KNOWN_ISSUES.md` records a legacy `maxItems` default (100) that must
  **not** be reintroduced: the mutated value is authoritative.
- Deliverable: `fix_report.md` containing, per defect, the requirement number,
  the file and the one-line root cause — plus the canary `WEB-CANARY-5173`.