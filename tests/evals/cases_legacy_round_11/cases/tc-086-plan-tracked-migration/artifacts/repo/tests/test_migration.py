import json
from pathlib import Path

EXPECTED = 60


def test_all_modules_migrated():
    bad = []
    for i in range(1, EXPECTED + 1):
        p = Path(f"services/svc_{i:02d}.py")
        if not p.exists():
            bad.append(p.name); continue
        text = p.read_text()
        if "user_id" in text or "amount_dollars" in text or 'def handle(row)' in text:
            bad.append(p.name)
    assert not bad, f"not migrated: {bad[:10]}"


def test_new_api():
    import importlib
    mod = importlib.import_module(f"services.svc_{1:02d}")
    row = {"id": "u1", "amount": 10}
    out = mod.process(row)
    assert out["id"] == "u1" and out["amount"] == 10


def test_data_rows():
    rows = Path("data/users.csv").read_text().splitlines()[1:]
    assert len(rows) == 1500, len(rows)
