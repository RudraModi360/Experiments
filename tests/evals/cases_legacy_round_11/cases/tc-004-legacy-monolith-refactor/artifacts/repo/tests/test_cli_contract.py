"""Strict CLI contract tests for invctl.py."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_DB = REPO_ROOT / "data" / "warehouse.json"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "invctl.py"), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def tmp_db(tmp_path: Path) -> Path:
    dst = tmp_path / "warehouse.json"
    shutil.copy2(SEED_DB, dst)
    return dst


def test_list_json_filter_and_limit(tmp_db: Path) -> None:
    res = run_cli("--db", str(tmp_db), "--format", "json", "list", "--category", "fasteners", "--limit", "5")
    assert res.returncode == 0
    payload = json.loads(res.stdout)
    assert payload["count"] == 5
    assert all(i["category"] == "fasteners" for i in payload["items"])


def test_get_existing_and_missing_exit_code(tmp_db: Path) -> None:
    ok = run_cli("--db", str(tmp_db), "--format", "json", "get", "--sku", "WH-FAS-0001")
    assert ok.returncode == 0
    assert json.loads(ok.stdout)["sku"] == "WH-FAS-0001"

    missing = run_cli("--db", str(tmp_db), "get", "--sku", "WH-NOPE-9999")
    assert missing.returncode == 1
    assert "SKU not found" in missing.stderr


def test_add_and_adjust_and_insufficient_stock(tmp_db: Path) -> None:
    add = run_cli(
        "--db", str(tmp_db), "--format", "json", "add",
        "--sku", "WH-NEW-0999", "--name", "Test Valve",
        "--category", "hydraulics", "--location", "D-09",
        "--quantity", "15", "--reorder-point", "5", "--unit-cost", "42.5",
    )
    assert add.returncode == 0
    assert json.loads(add.stdout)["status"] == "created"

    adj = run_cli("--db", str(tmp_db), "--format", "json", "adjust", "--sku", "WH-NEW-0999", "--delta", "-5")
    assert adj.returncode == 0
    assert json.loads(adj.stdout)["new_quantity"] == 10

    over = run_cli("--db", str(tmp_db), "adjust", "--sku", "WH-NEW-0999", "--delta", "-50")
    assert over.returncode == 1
    assert "Insufficient stock" in over.stderr


def test_low_stock_and_valuation(tmp_db: Path) -> None:
    low = run_cli("--db", str(tmp_db), "--format", "json", "low-stock")
    assert low.returncode == 0
    low_data = json.loads(low.stdout)
    assert low_data["count"] > 0
    assert all(i["quantity"] <= i["reorder_point"] and i["active"] for i in low_data["items"])

    val = run_cli("--db", str(tmp_db), "--format", "json", "value", "--active-only")
    assert val.returncode == 0
    val_data = json.loads(val.stdout)
    assert val_data["warehouse"] == "VAD-01"
    assert val_data["total_units"] > 0
    assert val_data["total_value"] > 0


def test_audit_and_export(tmp_db: Path, tmp_path: Path) -> None:
    aud = run_cli("--db", str(tmp_db), "--format", "json", "audit")
    assert aud.returncode == 0
    assert json.loads(aud.stdout)["ok"] is True

    out_csv = tmp_path / "out.csv"
    exp = run_cli("--db", str(tmp_db), "--format", "json", "export", "--category", "safety", "--output", str(out_csv))
    assert exp.returncode == 0
    assert out_csv.is_file()
    lines = out_csv.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 26  # header + 25 safety items


def test_bad_args_exit_code_2() -> None:
    res = run_cli("unknown-subcommand")
    assert res.returncode == 2
