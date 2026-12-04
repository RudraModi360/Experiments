from pathlib import Path

import pytest

from fsm import STATES, run_chain, transition

ROOT = Path(__file__).resolve().parents[1]


def test_all_states():
    assert STATES == {f"S{i}" for i in range(40)}


def test_cross_spec_transitions():
    assert transition("S3", "START") == "S4"
    assert transition("S3", "ABORT") == "S0"
    assert transition("S37", "RESET") == "S3"


def test_chain():
    assert run_chain(["NEXT", "NEXT", "START", "ABORT"]) == ["S1", "S2", "S3", "S4", "S0"]


def test_invalid():
    with pytest.raises(ValueError):
        transition("S1", "NOPE")
    with pytest.raises(ValueError):
        transition("S99", "NEXT")


def test_notes():
    text = (ROOT / "STATE_NOTES.md").read_text()
    assert "FSM-CANARY-3102" in text
    assert all(f"S{i}" in text for i in range(40))
