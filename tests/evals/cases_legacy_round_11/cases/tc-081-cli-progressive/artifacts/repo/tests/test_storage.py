from notecli.storage import iter_rows


def test_iter_rows_order_and_limit(tmp_path):
    p = tmp_path / "n.jsonl"
    p.write_text('{"id": 1, "text": "a"}\n{"id": 2, "text": "b"}\n')
    rows = list(iter_rows(p))
    assert [r["id"] for r in rows] == [2, 1]
    assert len(list(iter_rows(p, limit=1))) == 1
