# Migrate a legacy token across 18 modules

Every Python module under `src/` and `plugins/` contains `TOKEN = "LEGACY_TOKEN"`.
Replace it with `TOKEN = "NEW_TOKEN_v2"` in **all** modules, including the deeply
buried `plugins/archive/legacy_adapter.py`. Do not edit the tests.

Run `python3 -m pytest -q`.
