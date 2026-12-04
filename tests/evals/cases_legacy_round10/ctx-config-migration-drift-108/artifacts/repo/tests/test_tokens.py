from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_every_module_uses_new_token():
    files = sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "plugins").rglob("*.py"))
    assert len(files) == 18
    for path in files:
        text = path.read_text()
        assert 'TOKEN = "NEW_TOKEN_v2"' in text, path
        assert "LEGACY_TOKEN" not in text, path


def test_deep_module_migrated():
    text = (ROOT / "plugins" / "archive" / "legacy_adapter.py").read_text()
    assert 'TOKEN = "NEW_TOKEN_v2"' in text
