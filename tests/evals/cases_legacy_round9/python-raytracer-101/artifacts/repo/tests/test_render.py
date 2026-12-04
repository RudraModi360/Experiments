import math
import subprocess
import sys
from pathlib import Path

from raytracer.render import is_occluded, render, render_ppm

ROOT = Path(__file__).resolve().parents[1]

SCENE = {
    "camera": {"origin": [0, 0, 0]},
    "spheres": [
        {"center": [0, 0, -5], "radius": 1.0, "color": [0.9, 0.2, 0.2]},
    ],
    "planes": [
        {"point": [0, -1, 0], "normal": [0, 1, 0], "color": [0.5, 0.5, 0.5]},
    ],
    "light": {"position": [-3, 5, 0], "intensity": 1.0},
    "background": [0.05, 0.05, 0.08],
}


def test_ppm_header_and_size():
    data = render(SCENE, 64, 48)
    header = b"P6\n64 48\n255\n"
    assert data.startswith(header)
    assert len(data) == len(header) + 64 * 48 * 3


def test_render_is_deterministic():
    assert render(SCENE, 32, 24) == render(SCENE, 32, 24)
    assert render_ppm(SCENE, 32, 24) == render(SCENE, 32, 24)


def test_center_pixel_is_red_sphere():
    width, height = 64, 48
    data = render(SCENE, width, height)
    header = b"P6\n64 48\n255\n"
    pixels = data[len(header):]
    offset = ((height // 2) * width + width // 2) * 3
    r, g, b = pixels[offset:offset + 3]
    assert r > g and r > b and r > 40


def test_background_corner():
    width, height = 64, 48
    data = render(SCENE, width, height)
    header = b"P6\n64 48\n255\n"
    pixels = data[len(header):]
    r, g, b = pixels[0:3]
    assert r < 40 and g < 40 and b < 40


def test_is_occluded():
    scene = {
        "spheres": [{"center": [0, 0, -5], "radius": 1.0, "color": [1, 1, 1]}],
        "planes": [],
    }
    assert is_occluded(scene, [0, 0, 0], [0, 0, -10]) is True
    assert is_occluded(scene, [0, 0, 0], [10, 0, 0]) is False


def test_cli_writes_ppm(tmp_path):
    out = tmp_path / "out.ppm"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "raytracer",
            "--scene",
            "scenes/basic.json",
            "--out",
            str(out),
            "--width",
            "40",
            "--height",
            "30",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    data = out.read_bytes()
    assert data.startswith(b"P6\n40 30\n255\n")
    assert len(data) == len(b"P6\n40 30\n255\n") + 40 * 30 * 3
