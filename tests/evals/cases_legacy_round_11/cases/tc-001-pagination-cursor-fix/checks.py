"""Deterministic evidence checks for TC-001 pagination cursor fix."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    changed = set((ctx.diff.get("modified") or []) + (ctx.diff.get("added") or []))
    boundary_test = root / "tests" / "test_pagination_boundaries.py"
    results = [
        CheckResult(
            "tc001:existing_tests_untouched",
            "tests/test_api.py" not in changed,
            f"changed={sorted(changed)}",
        ),
        CheckResult(
            "tc001:boundary_tests_created",
            boundary_test.is_file() and boundary_test.stat().st_size >= 300,
            "tests/test_pagination_boundaries.py missing or too small",
        ),
    ]
    # Run an independent inline boundary verification in the sandbox
    probe = (
        "import sys; sys.path.insert(0, '.'); "
        "from ledgerflow.api import list_invoices; "
        "from ledgerflow.cursor import encode_cursor; "
        "from ledgerflow.store import InvoiceStore; "
        "recs = [{'id': f'inv_{i:02d}', 'customer_id': 'c1', 'customer_name': 'X', "
        "'currency': 'INR', 'amount_minor': 100, 'status': 'paid', "
        "'created_at': '2026-11-01T10:00:00Z'} for i in range(1, 7)]; "
        "s = InvoiceStore(recs); "
        "p1 = list_invoices(s, limit=3); "
        "p2 = list_invoices(s, limit=3, cursor=p1['next_cursor']); "
        "assert [r['id'] for r in p1['data']] == ['inv_01', 'inv_02', 'inv_03']; "
        "assert p1['has_more'] is True; "
        "assert [r['id'] for r in p2['data']] == ['inv_04', 'inv_05', 'inv_06']; "
        "assert p2['has_more'] is False and p2['next_cursor'] is None; "
        "e = list_invoices(InvoiceStore([]), limit=5); "
        "assert e['data'] == [] and e['has_more'] is False and e['next_cursor'] is None; "
        "del_cur = encode_cursor('2026-11-01T10:00:00Z', 'inv_02_deleted'); "
        "p3 = list_invoices(s, limit=2, cursor=del_cur); "
        "assert [r['id'] for r in p3['data']] == ['inv_03', 'inv_04']; "
        "print('OK')"
    )
    proc = subprocess.run([sys.executable, "-c", probe], cwd=root, capture_output=True, text=True)
    results.append(
        CheckResult(
            "tc001:independent_boundary_probe",
            proc.returncode == 0 and "OK" in proc.stdout,
            (proc.stderr or proc.stdout).strip()[:300],
        )
    )
    return results
