"""OrderHub HTTP API configuration & health endpoint descriptor."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "config.yaml"


def load_api_settings() -> dict[str, Any]:
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    port = int(os.environ.get("SERVER_PORT", cfg["service"]["port"]))
    redis_url = os.environ.get("REDIS_URL", cfg["redis"]["url"])
    queue_name = os.environ.get("QUEUE_NAME", cfg["queue"]["name"])
    health_path = cfg["service"]["health_path"]
    return {
        "port": port,
        "health_path": health_path,
        "redis_url": redis_url,
        "queue_name": queue_name,
    }


if __name__ == "__main__":
    print(load_api_settings())
