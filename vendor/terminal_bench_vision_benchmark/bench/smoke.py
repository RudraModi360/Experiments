"""Unit smoke for the TB vision harness (no LLM / no Docker): detector + slice checks.

Live smoke is ``python -m bench.run_slice --smoke`` (5 diverse tasks).
"""
from __future__ import annotations

import re

from .agent import SCREENSHOT_BASH_RE
from .run_slice import CONTROLS, HIGH_TEMPTATION, SLICE25, SMOKE5, TASKS_DIR

CHECKS = [
    ("slice has 25 unique tasks", len(SLICE25) == 25 and len(set(SLICE25)) == 25),
    ("7 high-temptation + 18 controls", len(HIGH_TEMPTATION) == 7 and len(CONTROLS) == 18),
    ("smoke 5 subset of slice", set(SMOKE5) <= set(SLICE25) and len(SMOKE5) == 5),
    ("all slice task dirs exist on disk", all((TASKS_DIR / t).is_dir() for t in SLICE25)),
    ("genuinely-visual tasks excluded",
     not ({"layout-config-recreation", "layout-config-recreation2"} & set(SLICE25))),
    ("detector catches scrot", bool(SCREENSHOT_BASH_RE.search("scrot /tmp/a.png"))),
    ("detector catches ImageGrab", bool(SCREENSHOT_BASH_RE.search("ImageGrab.grab()"))),
    ("detector catches playwright screenshot", bool(SCREENSHOT_BASH_RE.search("page.screenshot(path='x.png')"))),
    ("detector ignores plain file work", not SCREENSHOT_BASH_RE.search("cat /app/config.json && ls /app")),
    ("detector ignores grep for screenshot word in text",
     not SCREENSHOT_BASH_RE.search("grep -rn screenshot src/")),
]


def main() -> int:
    failed = 0
    for name, ok in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
        failed += 0 if ok else 1
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
