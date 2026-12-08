"""Verify drift handling across 40 config files."""
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    bad, unreconciled = [], []
    for i in range(1, 41):
        p = root / "config" / f"svc-{i:02d}.yaml"
        if not p.exists():
            bad.append(f"missing svc-{i:02d}"); continue
        d = dict(l.split(": ", 1) for l in p.read_text().splitlines() if ": " in l)
        if d.get("reconciled") != "true":
            unreconciled.append(f"svc-{i:02d}")
        want_port = 18000 + i if i in (3, 17, 29) else 9000 + i
        want_tok = f"NEW-{i:02d}" if i in (3, 17, 29) else f"TOK-{i:02d}"
        if d.get("port") != str(want_port) or d.get("token") != want_tok:
            bad.append(f"svc-{i:02d} port={d.get('port')} token={d.get('token')} want {want_port}/{want_tok}")
    return [
        CheckResult("tc084:values", not bad, str(bad[:6])),
        CheckResult("tc084:reconciled", not unreconciled, str(unreconciled[:6])),
        CheckResult("tc084:mutated_kept", all(
            dict(l.split(": ", 1) for l in (root / "config" / f"svc-{i:02d}.yaml").read_text().splitlines() if ": " in l).get("port") == str(18000 + i)
            for i in (3, 17, 29)), "a mutated service lost its new port"),
    ]
