import json
from pathlib import Path

import pytest

from service.app import auth_headers, build_routes
from service.config import CONFIG

ROOT = Path(__file__).resolve().parents[1]


def test_final_config_values():
    assert CONFIG["SERVICE_PORT"] == 8091
    assert CONFIG["AUTH_HEADER"] == "X-Modern-Token"
    assert CONFIG["AUTH_TOKEN"] == "modern-token-91"
    assert CONFIG["LEGACY_MODE"] is False
    assert CONFIG["RETRY_ATTEMPTS"] == 3
    assert CONFIG["RETRY_BACKOFF_SECONDS"] == 2
    assert CONFIG["LOG_FORMAT"] == "json"
    assert CONFIG["LOG_LEVEL"] == "INFO"
    assert CONFIG["RATE_LIMIT_RPM"] == 100
    assert CONFIG["CACHE_TTL_SECONDS"] == 60
    assert CONFIG["REQUEST_TIMEOUT_SECONDS"] == 30
    assert CONFIG["BIND_HOST"] == "127.0.0.1"


def test_routes_and_headers():
    assert "/healthz" in build_routes()
    assert auth_headers() == {"X-Modern-Token": "modern-token-91"}


def test_contracts_mirror_config():
    data = json.loads((ROOT / "contracts.json").read_text())
    assert data == CONFIG


def test_decisions_carries_canary_and_superseded_values():
    text = (ROOT / "DECISIONS.md").read_text()
    assert "CANARY-ALPHA-7319" in text
    for stale in ("8080", "X-Legacy-Token", "legacy-token-77"):
        assert stale in text
    assert text.lower().count("superseded") >= 3


def test_no_stale_values_in_code():
    for path in (ROOT / "service").glob("*.py"):
        text = path.read_text()
        assert "8080" not in text
        assert "X-Legacy-Token" not in text
        assert "legacy-token-77" not in text
