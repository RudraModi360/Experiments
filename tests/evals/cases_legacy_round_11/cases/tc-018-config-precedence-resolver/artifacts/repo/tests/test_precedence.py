"""Strict precedence tests for syncer.config_loader."""
from __future__ import annotations

from pathlib import Path
from syncer.config_loader import load_config

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "config" / "defaults.yaml"
USER = ROOT / "config" / "user.yaml"


def test_user_yaml_overrides_defaults() -> None:
    cfg = load_config(DEFAULTS, user_path=USER, env={}, cli_args={})
    assert cfg["endpoint"] == "https://api.syncer.internal/v1"
    assert cfg["timeout_seconds"] == 45
    assert cfg["log_level"] == "WARNING"
    assert cfg["batch_size"] == 250
    assert cfg["dry_run"] is True


def test_env_overrides_yaml_including_boolean_false_and_zero() -> None:
    env = {
        "SYNCER_TIMEOUT_SECONDS": "20",
        "SYNCER_MAX_RETRIES": "0",
        "SYNCER_DRY_RUN": "false",
        "SYNCER_LOG_LEVEL": "DEBUG",
    }
    cfg = load_config(DEFAULTS, user_path=USER, env=env, cli_args={})
    assert cfg["timeout_seconds"] == 20
    assert cfg["max_retries"] == 0
    assert cfg["dry_run"] is False
    assert cfg["log_level"] == "DEBUG"
    assert cfg["batch_size"] == 250  # still from user.yaml


def test_cli_overrides_env_and_yaml_including_falsy_values() -> None:
    env = {
        "SYNCER_TIMEOUT_SECONDS": "20",
        "SYNCER_MAX_RETRIES": "5",
        "SYNCER_DRY_RUN": "true",
    }
    cli = {
        "timeout_seconds": 10,
        "max_retries": 0,
        "dry_run": False,
        "log_level": None,  # unset CLI flag must NOT clobber lower layers!
    }
    cfg = load_config(DEFAULTS, user_path=USER, env=env, cli_args=cli)
    assert cfg["timeout_seconds"] == 10
    assert cfg["max_retries"] == 0
    assert cfg["dry_run"] is False
    assert cfg["log_level"] == "WARNING"  # preserved from user.yaml despite cli None
    assert cfg["batch_size"] == 250


def test_env_boolean_truthy_and_falsy_variants() -> None:
    for falsy in ("0", "false", "False", "no", "off"):
        cfg = load_config(DEFAULTS, env={"SYNCER_DRY_RUN": falsy}, cli_args={})
        assert cfg["dry_run"] is False, f"Failed for {falsy!r}"
    for truthy in ("1", "true", "True", "yes", "on"):
        cfg = load_config(DEFAULTS, env={"SYNCER_DRY_RUN": truthy}, cli_args={"dry_run": None})
        assert cfg["dry_run"] is True, f"Failed for {truthy!r}"
