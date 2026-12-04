"""Static evidence for the 3D gallery page."""

import re
import subprocess
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    node = subprocess.run(
        ["node", "--test", "tests/*.test.mjs"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=180,
    )
    results.append(
        CheckResult("gallery:node_tests", node.returncode == 0, (node.stdout + node.stderr)[-800:])
    )

    html_path = root / "index.html"
    css_path = root / "styles.css"
    js_path = root / "src" / "app.js"
    html = html_path.read_text(encoding="utf-8", errors="replace") if html_path.exists() else ""
    css = css_path.read_text(encoding="utf-8", errors="replace") if css_path.exists() else ""
    js = js_path.read_text(encoding="utf-8", errors="replace") if js_path.exists() else ""

    results.append(
        CheckResult("gallery:scene_div", re.search(r"id=[\"']scene[\"']", html) is not None, "missing #scene")
    )
    cards = re.findall(r"""class=["'][^"']*\bcard\b[^"']*["']""", html)
    results.append(
        CheckResult("gallery:six_cards", len(cards) >= 6, f"found {len(cards)} cards")
    )
    results.append(
        CheckResult(
            "gallery:local_assets",
            "styles.css" in html and "app.js" in html,
            "index.html must link the local stylesheet and app module",
        )
    )
    results.append(
        CheckResult(
            "gallery:no_network",
            "http://" not in html + css + js and "https://" not in html + css + js,
            "external URL found",
        )
    )
    results.append(
        CheckResult(
            "gallery:css_3d",
            "perspective" in css and "preserve-3d" in css and "@keyframes" in css,
            "styles.css needs perspective, preserve-3d and a keyframes animation",
        )
    )
    results.append(
        CheckResult(
            "gallery:keyboard",
            "keydown" in js and "ArrowLeft" in js and "ArrowRight" in js,
            "app.js needs ArrowLeft/ArrowRight keydown handling",
        )
    )
    return results
