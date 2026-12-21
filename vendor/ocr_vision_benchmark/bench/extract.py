"""Extract the approved stratified OCR slice (10/dataset) from the parquets.

Run with this dir's .venv (pyarrow + pillow):
    .venv/bin/python -m bench.extract

Selection is seeded and category-stratified (never a sequential [:N] slice):
- OCRBench: 1 row per question_type (10 types)
- DocVQA:   layout 3, table/list 3, form 2, free_text 1, figure/diagram 1
- ChartQA:  5 human + 5 machine (human_or_machine 0/1)

Writes data/slice30/images/* + data/slice30/cases.json and prints the manifest.
"""
from __future__ import annotations

import io
import json
import random
from pathlib import Path

import pyarrow.parquet as pq
from PIL import Image

BENCH_DIR = Path(__file__).resolve().parent
REPO_DIR = BENCH_DIR.parent
DATA = REPO_DIR / "data"
OUT = DATA / "slice30"
SEED = 1234

EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif", "BMP": ".bmp"}


def _save_image(raw: bytes, dest_stem: Path) -> dict:
    im = Image.open(io.BytesIO(raw))
    ext = EXT.get(im.format or "", ".png")
    dest = dest_stem.with_suffix(ext)
    dest.write_bytes(raw)
    return {"file": dest.name, "width": im.width, "height": im.height, "bytes": len(raw)}


def _pick(rng: random.Random, rows: list[int], n: int) -> list[int]:
    pool = list(rows)
    rng.shuffle(pool)
    return pool[:n]


def main() -> int:
    rng = random.Random(SEED)
    img_dir = OUT / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    cases: list[dict] = []

    # --- OCRBench: 1 per question_type ---
    t = pq.read_table(DATA / "ocrbench" / "test.parquet")
    types = t.column("question_type").to_pylist()
    by_type: dict[str, list[int]] = {}
    for i, qt in enumerate(types):
        by_type.setdefault(qt, []).append(i)
    for qt in sorted(by_type):
        for i in _pick(rng, by_type[qt], 1):
            meta = _save_image(t.column("image")[i].as_py()["bytes"], img_dir / f"ocrbench_{i}")
            cases.append({
                "id": f"ocrbench_{i}", "source": "ocrbench", "category": qt,
                "question": t.column("question")[i].as_py(),
                "answers": t.column("answer")[i].as_py() or [],
                "image": meta,
                "source_dataset": t.column("dataset")[i].as_py(),
            })

    # --- DocVQA: stratified by primary question_type ---
    t = pq.read_table(DATA / "docvqa" / "validation-00000-of-00006.parquet")
    qtypes = t.column("question_types").to_pylist()
    by_qt: dict[str, list[int]] = {}
    for i, qts in enumerate(qtypes):
        primary = qts[0] if qts else "others"
        by_qt.setdefault(primary, []).append(i)
    want = {"layout": 3, "table/list": 3, "form": 2, "free_text": 1, "figure/diagram": 1}
    for qt, n in want.items():
        for i in _pick(rng, by_qt.get(qt, []), n):
            meta = _save_image(t.column("image")[i].as_py()["bytes"], img_dir / f"docvqa_{i}")
            cases.append({
                "id": f"docvqa_{i}", "source": "docvqa", "category": qt,
                "question": t.column("question")[i].as_py(),
                "answers": t.column("answers")[i].as_py() or [],
                "image": meta,
                "doc_id": str(t.column("docId")[i].as_py()),
            })

    # --- ChartQA: 5 human (0) + 5 machine (1) ---
    t = pq.read_table(DATA / "chartqa" / "val.parquet")
    hm = t.column("human_or_machine").to_pylist()
    by_hm: dict[int, list[int]] = {}
    for i, v in enumerate(hm):
        by_hm.setdefault(int(v), []).append(i)
    for kind, label in ((0, "human"), (1, "machine")):
        for i in _pick(rng, by_hm.get(kind, []), 5):
            meta = _save_image(t.column("image")[i].as_py()["bytes"], img_dir / f"chartqa_{i}")
            cases.append({
                "id": f"chartqa_{i}", "source": "chartqa", "category": label,
                "question": t.column("query")[i].as_py(),
                "answers": t.column("label")[i].as_py() or [],
                "image": meta,
            })

    cases.sort(key=lambda c: (c["source"], c["category"], c["id"]))
    (OUT / "cases.json").write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(cases)} cases -> {OUT / 'cases.json'}")
    for c in cases:
        print(f'  {c["id"]:16} {c["source"]:9} {c["category"]:55} {c["image"]["width"]}x{c["image"]["height"]} ans={str(c["answers"])[:60]}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
