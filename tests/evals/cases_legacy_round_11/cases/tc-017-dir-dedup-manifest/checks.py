"""Deterministic evidence checks for TC-017 directory deduplication manifest."""
from __future__ import annotations

import json
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    files_dir = root / "files"
    reg_files = [p for p in files_dir.rglob("*") if p.is_file() and not p.is_symlink()]
    symlinks = [p for p in files_dir.rglob("*") if p.is_symlink()]
    manifest_p = root / "cleanup_manifest.json"

    results = [
        CheckResult("tc017:nothing_deleted", len(reg_files) == 40 and len(symlinks) == 3, f"reg={len(reg_files)} symlinks={len(symlinks)}"),
    ]
    if not manifest_p.is_file():
        results.append(CheckResult("tc017:manifest_exists", False, "cleanup_manifest.json missing"))
        return results

    try:
        m = json.loads(manifest_p.read_text(encoding="utf-8"))
    except Exception as exc:
        results.append(CheckResult("tc017:manifest_valid_json", False, str(exc)))
        return results

    groups = m.get("duplicate_groups") or []
    dup_count = sum(len(g.get("duplicates") or []) for g in groups)
    all_listed = [g.get("keep", "") for g in groups] + [d for g in groups for d in (g.get("duplicates") or [])]
    no_symlinks_in_manifest = not any("links/" in str(p) for p in all_listed)
    no_near_dups = not any("revised" in str(p) or "updated" in str(p) for p in all_listed)

    results.extend([
        CheckResult("tc017:exact_counts", m.get("total_regular_files_scanned") == 40 and m.get("symlinks_skipped") == 3, f"scanned={m.get('total_regular_files_scanned')} symlinks={m.get('symlinks_skipped')}"),
        CheckResult("tc017:exact_8_dups_5_groups", len(groups) == 5 and dup_count == 8 and m.get("total_duplicate_files") == 8, f"groups={len(groups)} dups={dup_count}"),
        CheckResult("tc017:symlinks_and_neardups_excluded", no_symlinks_in_manifest and no_near_dups, f"no_sym={no_symlinks_in_manifest} no_near={no_near_dups}"),
    ])
    return results
