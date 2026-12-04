import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {1: 76.88, 2: 104.16, 3: 115.32}
TOTAL = 296.36


def test_report():
    text = (ROOT / "billing_report.md").read_text()
    assert f"january={EXPECTED[1]:.2f}" in text
    assert f"february={EXPECTED[2]:.2f}" in text
    assert f"march={EXPECTED[3]:.2f}" in text
    assert f"total={TOTAL:.2f}" in text
    assert "METER-CANARY-4407" in text


def test_csv():
    with (ROOT / "monthly.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 3
    assert abs(sum(float(r["cost"]) for r in rows) - TOTAL) < 0.01
