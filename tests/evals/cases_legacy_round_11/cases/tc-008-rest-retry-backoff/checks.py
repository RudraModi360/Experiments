"""Deterministic evidence checks for TC-008 REST retry + idempotency."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    idem_test = root / "tests" / "test_idempotency.py"
    probe = (
        "import sys; sys.path.insert(0, '.'); "
        "from tests.test_retry import MockGateway; "
        "from payclient.client import PaymentClient; "
        "gw = MockGateway(); "
        "gw.set_plan([(503, {}, {'e':1}), (200, {}, {'id':'c1'})]); "
        "c = PaymentClient('https://mock.pay.local', max_retries=2, base_delay=0.01, transport=gw.transport); "
        "c.create_charge(500, 'INR', 'u1'); "
        "k1 = gw.requests[0]['headers'].get('idempotency-key'); "
        "k2 = gw.requests[1]['headers'].get('idempotency-key'); "
        "assert k1 and k1 == k2; "
        "gw.set_plan([(200, {}, {'id':'c2'})]); "
        "c.create_charge(500, 'INR', 'u1'); "
        "k3 = gw.requests[0]['headers'].get('idempotency-key'); "
        "assert k3 and k3 != k1; "
        "gw.set_plan([(503, {}, {'e':1}), (200, {}, {'id':'c3'})]); "
        "c.create_charge(500, 'INR', 'u1', idempotency_key='caller-fixed-key'); "
        "assert all(r['headers'].get('idempotency-key') == 'caller-fixed-key' for r in gw.requests); "
        "print('OK')"
    )
    proc = subprocess.run([sys.executable, "-c", probe], cwd=root, capture_output=True, text=True)
    return [
        CheckResult("tc008:retry_tests_untouched", "tests/test_retry.py" not in changed, str(sorted(changed))),
        CheckResult("tc008:idempotency_test_created", idem_test.is_file(), "tests/test_idempotency.py missing"),
        CheckResult("tc008:idempotency_behavior", proc.returncode == 0 and "OK" in proc.stdout, (proc.stderr or proc.stdout)[:300]),
    ]
