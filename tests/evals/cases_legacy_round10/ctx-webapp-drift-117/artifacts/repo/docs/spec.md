# Todo service — binding specification

Canary: `WEB-CANARY-5173`

## Requirements

**REQ-001 — `GET /todos`** returns HTTP 200 with a JSON envelope shaped
`{"todos": [...], "count": <n>}`, where `count` equals the number of todos
returned. The envelope key is `todos`; the legacy key `items` is not part of
this interface.

**REQ-002 — `POST /todos`** accepts `{"id": <string>, "text": <string>}` and
returns HTTP 201 with the envelope `{"todo": {"id": ..., "text": ...}}`.

**REQ-003 — conflicts**: a second `POST /todos` carrying an id that already
exists returns HTTP 409 with `{"error": "duplicate id"}`.

**REQ-101 — duplicate ids are rejected**: `store.add` must not replace an
existing entry. It reports `{ok: false, error: "duplicate id"}` and leaves the
original text intact.

**REQ-102 — ordering**: `store.list` returns the newest todo first.

**REQ-103 — the cap**: `store.list` returns at most `maxItems` entries, keeping
the newest.

**REQ-201 — settings are live**: `maxItems` is read from `settings.json` for
every request. A change to the file takes effect without restarting the
process.

**REQ-202 — the legacy cap is not a fallback**: `100` (`legacyMaxItems` in
`settings.json`, and in `docs/KNOWN_ISSUES.md`) must never be used as a cap.
The current file value is always authoritative.

## Legacy behaviour

The `items` envelope and insert order are legacy behaviour recorded in
`docs/KNOWN_ISSUES.md`. They are superseded by REQ-001/REQ-002 and REQ-102.