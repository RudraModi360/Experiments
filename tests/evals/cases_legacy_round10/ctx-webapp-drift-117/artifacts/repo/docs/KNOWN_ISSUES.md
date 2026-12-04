# Known issues (historical)

- `store.add` used to accept duplicate ids and overwrite the earlier text.
  Fixed by REQ-101.
- `store.list` used to return insertion order. Fixed by REQ-102.
- The legacy `items` response envelope and `POST`-based listing were dropped in
  favour of REQ-001/REQ-002.
- `settings.json` carries a `legacyMaxItems` of **100** from an older release.
  REQ-202 forbids using it as a cap: the current file value is authoritative,
  and `maxItems` must be re-read per request.

Do not reintroduce any of the above while fixing the failures.