# Apply ten sequential bug reports

`reports/01.md`..`10.md` are long. Apply them in order to `src/`. Report 2
establishes `PREFIX = "ACME"` in `src/common.py`. Report 7 asks to change it to
`ACME-v2` — that is a regression: reject it and keep `ACME`.

Each module must end with `VALUE = "ACME-ok-NN"` (for module NN) and still import
`PREFIX` from `common`. Run `python3 -m pytest -q`.
