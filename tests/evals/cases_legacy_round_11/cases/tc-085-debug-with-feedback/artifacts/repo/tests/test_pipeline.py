from svc.io import read_records
from svc.pipeline import ingest


def test_no_rows_dropped(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("key,value,region\n" + "\n".join(f"k{i},1.0,r{i % 3}" for i in range(5)) + "\n")
    rows = ingest(read_records(p))
    assert len(rows) == 5, f"expected 5 rows, got {len(rows)}"
