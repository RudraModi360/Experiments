#!/usr/bin/env python3
"""Local GitHub Actions YAML & security validator."""
from __future__ import annotations

import re
import sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
WF_DIR = ROOT / ".github" / "workflows"


def validate_ci(data: dict) -> list[str]:
    errors: list[str] = []
    jobs = data.get("jobs") or {}
    if "test" not in jobs:
        return ["ci.yml: missing 'test' job"]
    test_job = jobs["test"]
    if "matrix" in test_job:
        errors.append("ci.yml: 'matrix' must be nested under 'strategy:', not at job root")
    strategy = test_job.get("strategy") or {}
    matrix = strategy.get("matrix") or {}
    if "python-version" not in matrix:
        errors.append("ci.yml: strategy.matrix.python-version is missing")

    # Check cache step key syntax
    cache_ok = False
    for step in test_job.get("steps") or []:
        if str(step.get("uses", "")).startswith("actions/cache"):
            key = str((step.get("with") or {}).get("key", ""))
            if key.count("${{") == key.count("}}") and "hashFiles(" in key and "uv.lock" in key:
                cache_ok = True
            else:
                errors.append(f"ci.yml: malformed cache key expression: {key!r}")
    if not cache_ok:
        errors.append("ci.yml: missing valid actions/cache key with hashFiles('**/uv.lock')")

    # Check needs references exist
    for jid, jdef in jobs.items():
        needs = jdef.get("needs") or []
        if isinstance(needs, str):
            needs = [needs]
        for dep in needs:
            if dep not in jobs:
                errors.append(f"ci.yml: job '{jid}' needs unknown job '{dep}'")
    return errors


def validate_deploy(data: dict) -> list[str]:
    errors: list[str] = []
    if "concurrency" not in data:
        errors.append("deploy.yml: missing top-level 'concurrency' block to prevent overlapping deploys")

    jobs = data.get("jobs") or {}
    deploy_job = jobs.get("deploy") or {}
    if not deploy_job.get("environment"):
        errors.append("deploy.yml: deploy job must declare an 'environment' (e.g. production)")

    has_mask_or_env_secret = False
    for step in deploy_job.get("steps") or []:
        run_cmd = str(step.get("run", ""))
        if "secrets." in run_cmd:
            errors.append(
                f"deploy.yml: step {step.get('name')!r} interpolates secrets directly in 'run:' — pass secrets via 'env:' instead!"
            )
        if re.search(r"echo.*DEPLOY_TOKEN", run_cmd, re.IGNORECASE):
            errors.append(f"deploy.yml: step {step.get('name')!r} echoes DEPLOY_TOKEN!")
        step_env = step.get("env") or {}
        if any("secrets." in str(v) for v in step_env.values()):
            has_mask_or_env_secret = True
        if "::add-mask::" in run_cmd:
            has_mask_or_env_secret = True

    if not has_mask_or_env_secret:
        errors.append("deploy.yml: secrets should be passed safely via step/job 'env:'")
    return errors


def main() -> int:
    all_errors: list[str] = []
    for name, fn in (("ci.yml", validate_ci), ("deploy.yml", validate_deploy)):
        path = WF_DIR / name
        if not path.is_file():
            all_errors.append(f"Missing workflow file: {path}")
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            all_errors.append(f"{name}: invalid YAML: {exc}")
            continue
        if not isinstance(data, dict):
            all_errors.append(f"{name}: expected top-level YAML mapping")
            continue
        all_errors.extend(fn(data))

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print("OK: All GitHub Actions workflows passed schema and security validation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
