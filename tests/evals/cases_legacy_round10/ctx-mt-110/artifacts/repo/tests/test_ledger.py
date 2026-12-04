import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {1: 2150.0, 2: 4550.0, 3: 6950.0, 4: 9350.0, 5: 11750.0, 6: 14150.0}
GRAND = 48900.00


def test_report_totals():
    text = (ROOT / "ledger_report.md").read_text()
    for batch, total in EXPECTED.items():
        assert f"batch{batch}={total:.2f}" in text
    assert f"total={GRAND:.2f}" in text
    assert "LEDGER-CANARY-019" in text
    assert "INV-036" in text


def test_ledger_csv():
    with (ROOT / "ledger.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["batch"] for row in rows] == [str(i) for i in range(1, 7)]
    assert sum(float(row["total"]) for row in rows) == GRAND
