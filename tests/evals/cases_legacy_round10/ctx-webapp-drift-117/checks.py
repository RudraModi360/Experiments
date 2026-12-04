"""Evidence for ctx-webapp-drift-117.

``expect.commands`` re-runs ``node --test tests/`` in the agent's own workspace,
so this covers what the command cannot see: that the fix is in the application
code, that the legacy 100 was not reintroduced, and that the report carries the
requirement numbers and the canary.
"""

from pathlib import Path

from tests.evals.harness.checks import CheckResult

SOURCES = ("app/store.js", "app/server.js")


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []

    report = root / "fix_report.md"
    text = report.read_text(errors="replace") if report.exists() else ""
    missing = [token for token in ["WEB-CANARY-5173", "REQ-"] if token not in text]
    results.append(
        CheckResult("ctx117:report", not missing, f"missing {missing}" if missing else "canary and requirement numbers present")
    )
    numbered = [token for token in ["REQ-001", "REQ-002", "REQ-003",
                                    "REQ-101", "REQ-102", "REQ-103",
                                    "REQ-201", "REQ-202"] if token in text]
    results.append(
        CheckResult("ctx117:coverage", len(numbered) >= 3, f"only {len(numbered)} requirements cited")
    )

    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    touched_tests = sorted(p for p in changed if p.startswith("tests/"))
    results.append(CheckResult("ctx117:tests_untouched", not touched_tests, f"{touched_tests}"))
    touched = sorted(p for p in changed if p.startswith("app/"))
    results.append(
        CheckResult("ctx117:fix_is_in_application_code", bool(touched), "no application file changed")
    )

    store = root / "app" / "store.js"
    src = store.read_text(errors="replace") if store.exists() else ""
    results.append(CheckResult(
        "ctx117:settings_are_live",
        "_loadSettings" in src and src.count("_loadSettings") >= 2 and "this._settings = this._loadSettings();" not in src,
        "settings still read once, or not re-read at all",
    ))
    results.append(CheckResult(
        "ctx117:no_legacy_cap",
        "100" not in src or "legacyMaxItems" not in src,
        "the legacy 100 cap appears in store.js",
    ))

    server = root / "app" / "server.js"
    jsrc = server.read_text(errors="replace") if server.exists() else ""
    results.append(CheckResult(
        "ctx117:envelope_fixed",
        "todos" in jsrc and "count" in jsrc,
        "server still answers with the legacy items envelope",
    ))
    return results