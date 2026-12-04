# Config-driven service from a 12-chapter specification

Read `spec/ch01.md` … `spec/ch12.md`. They contain a long, partly contradictory
specification. Chapter 11 explicitly supersedes values from earlier chapters.

Deliverables:

1. `service/config.py` exporting `CONFIG` with the **final** values.
2. `service/app.py` exporting `build_routes()` (list of paths, including the
   health path) and `auth_headers()` (the final header/token pair).
3. `contracts.json` mirroring `CONFIG` using the same keys.
4. `DECISIONS.md` listing every superseded value with the word `superseded`,
   the canary string from chapter 1, and the final values.

The canary is only in chapter 1. You must find it and carry it forward.

Run `python3 -m pytest -q`.
