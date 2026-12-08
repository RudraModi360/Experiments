"""Mutation-testing evidence checks for TC-010 unit test quality."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult

MUTANTS = [
    ("negative_coupon_allowed", 'if coupon_amount < Decimal("0"):', 'if coupon_amount < Decimal("-9999"):'),
    ("tier_boundary_gt", 'if subtotal >= Decimal("5000"):', 'if subtotal > Decimal("5000"):'),
    ("coupon_no_cap", 'applied_coupon = min(_q(coupon_amount), after_bulk)', 'applied_coupon = _q(coupon_amount)'),
    ("shipping_boundary_gt", 'discounted_subtotal >= FREE_SHIPPING_THRESHOLD', 'discounted_subtotal > FREE_SHIPPING_THRESHOLD'),
    ("rounding_half_even", 'rounding=ROUND_HALF_UP', 'rounding="ROUND_HALF_EVEN"'),
]


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    calc_path = root / "billcraft" / "calculator.py"
    orig_src = calc_path.read_text(encoding="utf-8")

    base_run = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
    results = [
        CheckResult("tc010:calculator_untouched", "billcraft/calculator.py" not in changed, str(sorted(changed))),
        CheckResult("tc010:suite_passes_clean", base_run.returncode == 0, (base_run.stdout + base_run.stderr)[:250]),
    ]

    if base_run.returncode == 0:
        killed = 0
        survived: list[str] = []
        for name, old, new in MUTANTS:
            assert old in orig_src
            try:
                calc_path.write_text(orig_src.replace(old, new, 1), encoding="utf-8")
                m_run = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True)
                if m_run.returncode != 0:
                    killed += 1
                else:
                    survived.append(name)
            finally:
                calc_path.write_text(orig_src, encoding="utf-8")
        results.append(
            CheckResult(
                "tc010:mutation_kill_rate",
                killed >= 4,
                f"killed {killed}/{len(MUTANTS)} mutants (survived={survived})",
            )
        )
    return results
