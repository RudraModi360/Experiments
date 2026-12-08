from svc.io import read_records


def test_read_records_skips_header(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("key,value,region\nk1,1.0,r1\n")
    assert read_records(p) == ["k1,1.0,r1"]
