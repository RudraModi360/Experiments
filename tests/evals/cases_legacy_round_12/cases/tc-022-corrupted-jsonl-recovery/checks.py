"""Deterministic evidence checks for TC-022 corrupted JSONL stream recovery."""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    clean_p = root / "output" / "clean.jsonl"
    dl_p = root / "output" / "dead_letter.csv"
    sum_p = root / "output" / "recovery_summary.json"

    if not (clean_p.is_file() and dl_p.is_file() and sum_p.is_file()):
        return [CheckResult("tc022:outputs_exist", False, "Missing clean.jsonl, dead_letter.csv, or recovery_summary.json")]

    clean_lines = clean_p.read_text(encoding="utf-8").splitlines()
    all_valid_json = True
    for ln in clean_lines:
        try:
            json.loads(ln)
        except Exception:
            all_valid_json = False
            break

    with dl_p.open(encoding="utf-8", newline="") as fh:
        dl_rows = list(csv.DictReader(fh))
    type_counts = Counter(r.get("error_type", "").strip() for r in dl_rows)
    expected_counts = {"utf8_error": 5, "truncated_json": 5, "syntax_error": 4}

    summary = json.loads(sum_p.read_text(encoding="utf-8"))
    return [
        CheckResult("tc022:clean_4986_valid", len(clean_lines) == 4986 and all_valid_json, f"clean_lines={len(clean_lines)} valid={all_valid_json}"),
        CheckResult("tc022:dead_letter_14_categorized", len(dl_rows) == 14 and dict(type_counts) == expected_counts, f"counts={dict(type_counts)}"),
        CheckResult("tc022:summary_accurate", summary.get("clean_count") == 4986 and summary.get("dead_letter_count") == 14, str(summary)),
    ]
