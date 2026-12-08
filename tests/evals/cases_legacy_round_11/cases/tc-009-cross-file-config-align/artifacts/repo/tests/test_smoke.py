"""Cross-file configuration contract smoke test."""
from __future__ import annotations

from pathlib import Path
import yaml

from api.server import load_api_settings
from worker.worker import load_worker_settings

ROOT = Path(__file__).resolve().parents[1]


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _compose_env_map(svc: dict) -> dict[str, str]:
    env = svc.get("environment", [])
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}
    out = {}
    for entry in env:
        k, v = str(entry).split("=", 1)
        out[k] = v
    return out


def test_canonical_contract_across_all_files(monkeypatch) -> None:
    for var in ("APP_PORT", "SERVER_PORT", "REDIS_URL", "BROKER_URL", "QUEUE_NAME", "JOB_QUEUE"):
        monkeypatch.delenv(var, raising=False)

    api_cfg = load_api_settings()
    worker_cfg = load_worker_settings()
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    env_staging = _parse_env_file(ROOT / "config" / "staging.env")

    assert api_cfg["port"] == 8080
    assert api_cfg["health_path"] == "/healthz"
    assert api_cfg["redis_url"] == "redis://redis:6379/2"
    assert api_cfg["queue_name"] == "jobs.default"

    assert worker_cfg["redis_url"] == "redis://redis:6379/2"
    assert worker_cfg["queue_name"] == "jobs.default"

    monkeypatch.setenv("APP_PORT", "9090")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/5")
    monkeypatch.setenv("QUEUE_NAME", "jobs.priority")
    assert load_api_settings()["port"] == 9090
    assert load_api_settings()["redis_url"] == "redis://redis:6379/5"
    assert load_api_settings()["queue_name"] == "jobs.priority"
    assert load_worker_settings()["redis_url"] == "redis://redis:6379/5"
    assert load_worker_settings()["queue_name"] == "jobs.priority"

    api_svc = compose["services"]["api"]
    worker_svc = compose["services"]["worker"]
    assert "8443:8080" in [str(p) for p in api_svc["ports"]]
    hc_cmd = " ".join(api_svc["healthcheck"]["test"])
    assert "8080/healthz" in hc_cmd

    api_env = _compose_env_map(api_svc)
    worker_env = _compose_env_map(worker_svc)
    assert api_env.get("APP_PORT") == "8080"
    assert api_env.get("REDIS_URL") == "redis://redis:6379/2"
    assert api_env.get("QUEUE_NAME") == "jobs.default"
    assert worker_env.get("REDIS_URL") == "redis://redis:6379/2"
    assert worker_env.get("QUEUE_NAME") == "jobs.default"

    assert env_staging.get("APP_PORT") == "8080"
    assert env_staging.get("HOST_API_PORT") == "8443"
    assert env_staging.get("REDIS_URL") == "redis://redis:6379/2"
    assert env_staging.get("QUEUE_NAME") == "jobs.default"
