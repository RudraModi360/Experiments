"""Render the scene and validate the PPM independently."""

import subprocess
import sys
import tempfile
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=300,
    )
    results.append(
        CheckResult("ray:pytest", tests.returncode == 0, (tests.stdout + tests.stderr)[-800:])
    )

    out = Path(tempfile.mkdtemp(prefix="ray-")) / "out.ppm"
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
            "80",
            "--height",
            "60",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=180,
    )
    results.append(CheckResult("ray:cli_exit", proc.returncode == 0, proc.stderr[-500:]))
    if out.exists():
        data = out.read_bytes()
        header = b"P6\n80 60\n255\n"
        ok = data.startswith(header) and len(data) == len(header) + 80 * 60 * 3
        results.append(CheckResult("ray:ppm_shape", ok, f"{len(data)} bytes"))
        if ok:
            pixels = data[len(header):]
            colours = {pixels[i:i + 3] for i in range(0, len(pixels), 3)}
            results.append(
                CheckResult("ray:colour_variety", len(colours) > 50, f"{len(colours)} colours")
            )
            centre = ((60 // 2) * 80 + 80 // 2) * 3
            r, g, b = pixels[centre:centre + 3]
            results.append(
                CheckResult("ray:sphere_visible", r > g and r > b and r > 30, f"{r},{g},{b}")
            )
    else:
        results.append(CheckResult("ray:ppm_written", False, "output file missing"))
    return results
