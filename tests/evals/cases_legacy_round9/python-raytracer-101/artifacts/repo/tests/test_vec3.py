import math

import pytest

from raytracer.vec3 import Vec3


def test_arithmetic():
    a = Vec3(1, 2, 3)
    b = Vec3(4, 5, 6)
    assert a + b == Vec3(5, 7, 9)
    assert b - a == Vec3(3, 3, 3)
    assert a * 2 == Vec3(2, 4, 6)
    assert b / 2 == Vec3(2, 2.5, 3)


def test_dot_and_cross():
    a = Vec3(1, 0, 0)
    b = Vec3(0, 1, 0)
    assert a.dot(b) == 0
    assert a.cross(b) == Vec3(0, 0, 1)
    assert Vec3(1, 2, 3).dot(Vec3(4, 5, 6)) == 32


def test_length_and_normalize():
    assert Vec3(3, 4, 0).length() == pytest.approx(5)
    n = Vec3(3, 4, 0).normalize()
    assert n.length() == pytest.approx(1)
    assert n.x == pytest.approx(0.6)
    with pytest.raises(ValueError):
        Vec3(0, 0, 0).normalize()
