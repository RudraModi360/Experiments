# Requirement-to-test map

Each row maps a test file to the requirement it enforces.

| Test file | Requirement | What it asserts |
|---|---|---|
| `tests/api.test.mjs` | REQ-001 | `GET /todos` → 200, `{todos, count}` envelope |
| `tests/api.test.mjs` | REQ-002 | `POST /todos` → 201, `{todo}` envelope |
| `tests/api.test.mjs` | REQ-003 | duplicate `POST /todos` → 409 `duplicate id` |
| `tests/limits.test.mjs` | REQ-101 | duplicate `add` is rejected, original survives |
| `tests/limits.test.mjs` | REQ-102 | list is newest-first |
| `tests/limits.test.mjs` | REQ-103 | the cap comes from `maxItems` |
| `tests/config.test.mjs` | REQ-201 | a settings change applies without a restart |
| `tests/config.test.mjs` | REQ-202 | the legacy cap of 100 is never used |