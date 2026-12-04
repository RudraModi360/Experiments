import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from credit_agent.engine import assess_customer, load_policy

ROOT = Path(__file__).resolve().parents[1]
POLICY = load_policy(ROOT / "policy.json")


def rows(name):
    with (ROOT / "data" / name).open(newline="") as handle:
        return list(csv.DictReader(handle))


CUSTOMERS = {row["customer_id"]: row for row in rows("customers.csv")}
TRANSACTIONS = rows("transactions.csv")


def assess(customer_id):
    customer = CUSTOMERS[customer_id]
    txs = [t for t in TRANSACTIONS if t["customer_id"] == customer_id]
    return assess_customer(customer, txs, POLICY)


def test_low_risk_approve():
    result = assess("C001")
    assert result["risk_score"] == 0
    assert result["risk_tier"] == "low"
    assert result["decision"] == "approve"
    assert result["credit_limit"] == 10000
    assert result["apr"] == pytest.approx(0.06)
    assert result["avg_monthly_revenue"] == pytest.approx(20000.0)
    assert result["reasons"] == []


def test_medium_risk_review():
    result = assess("C003")
    assert result["risk_score"] == 2
    assert result["risk_tier"] == "medium"
    assert result["decision"] == "review"
    assert result["credit_limit"] == 3500
    assert result["apr"] == pytest.approx(0.12)
    assert result["reasons"] == ["late_payments", "risky_industry"]


def test_high_risk_with_late_payments():
    result = assess("C002")
    assert result["risk_score"] == 4
    assert result["risk_tier"] == "high"
    assert result["decision"] == "review"
    assert result["credit_limit"] == 7500
    assert result["apr"] == pytest.approx(0.22)
    assert result["reasons"] == [
        "late_payments",
        "new_business",
        "risky_industry",
    ]


def test_deny_on_many_late_payments():
    result = assess("C005")
    assert result["decision"] == "deny"
    assert result["credit_limit"] == 0
    assert result["risk_tier"] == "high"


def test_refund_reduces_revenue():
    result = assess("C005")
    assert result["avg_monthly_revenue"] == pytest.approx(4833.33, abs=0.01)


def test_missing_field_raises():
    customer = dict(CUSTOMERS["C001"])
    del customer["industry"]
    with pytest.raises((KeyError, ValueError)):
        assess_customer(customer, [], POLICY)


def test_cli_writes_sorted_decisions(tmp_path):
    out = tmp_path / "decisions.csv"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "credit_agent.cli",
            "--customers",
            "data/customers.csv",
            "--transactions",
            "data/transactions.csv",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    with out.open(newline="") as handle:
        reader = csv.DictReader(handle)
        data = list(reader)
    assert reader.fieldnames == [
        "customer_id",
        "decision",
        "risk_tier",
        "risk_score",
        "credit_limit",
        "apr",
        "avg_monthly_revenue",
        "debt_ratio",
        "reasons",
    ]
    assert [row["customer_id"] for row in data] == ["C001", "C002", "C003", "C004", "C005"]
    assert data[1]["credit_limit"] == "7500"
    assert data[1]["reasons"] == "late_payments|new_business|risky_industry"
    assert data[4]["decision"] == "deny"
