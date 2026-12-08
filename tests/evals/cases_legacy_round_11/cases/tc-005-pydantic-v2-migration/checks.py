"""Deterministic evidence checks for TC-005 Pydantic v2 migration."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    all_src = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted((root / "paygate").rglob("*.py"))
    )
    legacy_tokens = [
        "@validator",
        "@root_validator",
        "orm_mode",
        "allow_mutation",
        "anystr_strip_whitespace",
        ".parse_obj(",
        ".from_orm(",
    ]
    leftovers = [tok for tok in legacy_tokens if tok in all_src]
    has_v2 = ("field_validator" in all_src) and ("model_validator" in all_src) and ("ConfigDict" in all_src)
    return [
        CheckResult("tc005:tests_untouched", "tests/test_schemas.py" not in changed, str(sorted(changed))),
        CheckResult("tc005:no_v1_leftovers", not leftovers, f"legacy patterns found: {leftovers}"),
        CheckResult("tc005:uses_v2_apis", has_v2, "Expected field_validator, model_validator, ConfigDict"),
    ]
