from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_prefix_kept():
    from src.common import PREFIX
    assert PREFIX == "ACME"


def test_all_modules_fixed():
    for i in range(1, 11):
        module = __import__(f"src.mod{i:02d}", fromlist=["VALUE"])
        assert module.VALUE == f"ACME-ok-{i:02d}"
