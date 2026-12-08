"""Layered configuration resolver for Syncer CLI.

Expected precedence (highest -> lowest):
  1. CLI flags (explicitly provided, including falsy values like 0, False, "")
  2. Environment variables (SYNCER_ENDPOINT, SYNCER_TIMEOUT_SECONDS, SYNCER_MAX_RETRIES,
     SYNCER_DRY_RUN, SYNCER_LOG_LEVEL, SYNCER_BATCH_SIZE)
  3. user.yaml (optional)
  4. defaults.yaml

BUGS planted:
1. Applies defaults.yaml AFTER CLI args, clobbering CLI overrides!
2. Uses truthiness `if val:` instead of `if val is not None:`, breaking `--max-retries 0` and `--no-dry-run` (False)!
3. Parses `SYNCER_DRY_RUN="false"` with `bool("false")` which evaluates to True!
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any
import yaml

ENV_MAP = {
    "endpoint": ("SYNCER_ENDPOINT", str),
    "timeout_seconds": ("SYNCER_TIMEOUT_SECONDS", int),
    "max_retries": ("SYNCER_MAX_RETRIES", int),
    "dry_run": ("SYNCER_DRY_RUN", bool),
    "log_level": ("SYNCER_LOG_LEVEL", str),
    "batch_size": ("SYNCER_BATCH_SIZE", int),
}


def load_config(
    defaults_path: str | Path,
    *,
    user_path: str | Path | None = None,
    env: dict[str, str] | None = None,
    cli_args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    environ = env if env is not None else dict(os.environ)
    merged: dict[str, Any] = {}

    # BUG 1: starts with CLI args, then overwrites with env, user.yaml, and defaults.yaml!
    if cli_args:
        for k, v in cli_args.items():
            if v:  # BUG 2: drops 0 and False!
                merged[k] = v

    for key, (env_name, caster) in ENV_MAP.items():
        if env_name in environ and environ[env_name]:
            # BUG 3: bool("false") == True!
            merged[key] = caster(environ[env_name])

    if user_path and Path(user_path).is_file():
        user_data = yaml.safe_load(Path(user_path).read_text(encoding="utf-8")) or {}
        merged.update(user_data)

    defaults_data = yaml.safe_load(Path(defaults_path).read_text(encoding="utf-8")) or {}
    merged.update(defaults_data)

    return merged
