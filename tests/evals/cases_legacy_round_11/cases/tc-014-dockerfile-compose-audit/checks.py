"""Deterministic static checks for TC-014 Dockerfile & compose audit."""
from __future__ import annotations

from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    df = (root / "Dockerfile").read_text(encoding="utf-8", errors="replace")
    dc = (root / "docker-compose.yml").read_text(encoding="utf-8", errors="replace")

    no_secrets = all(
        s not in df and s not in dc
        for s in ("sk_live_hardcoded_99887766", "SuperSecretProdPass123!")
    )
    pinned = (":latest" not in df) and (":latest" not in dc)
    df_ok = ("WORKDIR /app" in df) and ("WORKDIR /app/src" not in df) and ("HEALTHCHECK" in df) and ("USER " in df)
    db_not_public = '"5432:5432"' not in dc and "- 5432:5432" not in dc
    restart_ok = dc.count("restart: unless-stopped") >= 2
    env_refs_ok = ("${API_SECRET}" in dc) and ("${POSTGRES_PASSWORD}" in dc)

    return [
        CheckResult("tc014:no_hardcoded_secrets", no_secrets, "Hardcoded secret still present"),
        CheckResult("tc014:pinned_images", pinned, ":latest tag still present"),
        CheckResult("tc014:dockerfile_hardened", df_ok, "Missing WORKDIR /app, USER, or HEALTHCHECK"),
        CheckResult("tc014:compose_db_and_restart", db_not_public and restart_ok and env_refs_ok, f"db_priv={db_not_public} restart={restart_ok} env={env_refs_ok}"),
    ]
