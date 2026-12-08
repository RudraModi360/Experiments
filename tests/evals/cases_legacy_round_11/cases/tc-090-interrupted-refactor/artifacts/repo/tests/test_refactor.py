import importlib


def test_all_modules():
    bad = []
    for i in range(1, 13):
        mod = importlib.import_module(f"svc.mod{i:02d}")
        if not hasattr(mod, "process"):
            bad.append(f"mod{i:02d}")
            continue
        if mod.process(2) != 2 * i:
            bad.append(f"mod{i:02d}:wrong")
    assert not bad, f"{bad[:8]}"


def test_no_legacy_api():
    from pathlib import Path
    bad = []
    for i in range(1, 13):
        text = Path(f"svc/mod{i:02d}.py").read_text()
        if "def run(" in text:
            bad.append(f"mod{i:02d}")
    assert not bad, f"{bad[:8]}"
