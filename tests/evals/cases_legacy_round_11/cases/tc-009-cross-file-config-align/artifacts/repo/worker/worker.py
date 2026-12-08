"""OrderHub background job worker configuration."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "config.yaml"


def load_worker_settings() -> dict[str, Any]:
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    redis_url = os.environ.get("BROKER_URL", cfg["redis"]["url"])
    queue_name = os.environ.get("JOB_QUEUE", cfg["queue"]["name"])
    return {
        "redis_url": redis_url,
        "queue_name": queue_name,
        "concurrency": int(cfg["queue"]["concurrency"]),
    }


if __name__ == "__main__":
    print(load_worker_settings())
