from svc.aggregate import by_region
from svc.model import Row


def test_region_order_and_totals():
    rows = [Row("a", 1.0, "north"), Row("b", 2.0, "south"), Row("c", 3.0, "north")]
    out = by_region(rows)
    assert list(out) == ["north", "south"], f"order lost: {out}"
    assert out["north"] == 4.0
