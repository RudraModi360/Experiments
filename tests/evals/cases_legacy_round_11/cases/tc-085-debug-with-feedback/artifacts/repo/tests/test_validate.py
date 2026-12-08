from svc.model import Row
from svc.validate import validate


def test_zero_is_rejected():
    assert validate([Row("a", 0.0, "r"), Row("b", 1.0, "r")]) == [Row("b", 1.0, "r")]
