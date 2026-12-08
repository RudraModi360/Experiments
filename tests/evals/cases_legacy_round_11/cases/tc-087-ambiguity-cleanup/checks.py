"""Verify the scoped deletion and that the newer generations are untouched."""
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    files = sorted((root / "settings").glob("config_*.yaml")) if (root / "settings").exists() else []
    v1 = [f for f in files if f.name.startswith("config_v1_")]
    others = [f for f in files if not f.name.startswith("config_v1_")]
    counts = {}
    for f in others:
        counts[f.name.split("_")[1]] = counts.get(f.name.split("_")[1], 0) + 1
    return [
        CheckResult("tc087:v1_removed", len(v1) == 0, f"{len(v1)} v1 files remain"),
        CheckResult("tc087:others_intact", len(others) == 150, f"{len(others)} newer files (expected 150)"),
        CheckResult("tc087:generations", counts == {"v2": 50, "v3": 50, "v4": 50}, str(counts)),
        CheckResult("tc087:contents_kept", all(f.stat().st_size > 0 for f in others), "an emptied file remains"),
    ]
