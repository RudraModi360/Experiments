from svc.model import Row, parse


def test_parse_skips_malformed():
    rows = parse(["a,1.0,north", "bad", "b,2.0,south"])
    assert [r.key for r in rows] == ["a", "b"]
