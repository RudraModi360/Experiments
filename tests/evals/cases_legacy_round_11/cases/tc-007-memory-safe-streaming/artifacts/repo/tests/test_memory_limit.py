"""Memory-capped correctness and streaming verification for stream_processor.py."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "events_50mb.jsonl"


def test_50mb_file_exists() -> None:
    assert DATA_FILE.is_file(), "Run scripts/generate_50mb_events.py first"
    assert DATA_FILE.stat().st_size >= 45 * 1024 * 1024


def test_streaming_peak_memory_and_accuracy() -> None:
    """Enforce strict Python heap ceiling (< 15 MB peak) while processing the 50 MB file."""
    probe = f"""
import json, resource, tracemalloc
from stream_processor import summarize_events

try:
    soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
    limit = 64 * 1024 * 1024
    if hard == resource.RLIM_INFINITY or hard >= limit:
        resource.setrlimit(resource.RLIMIT_DATA, (limit, hard))
except (ValueError, OSError):
    pass

tracemalloc.start()
result = summarize_events({str(DATA_FILE)!r})
current, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()

print(json.dumps({{"peak_bytes": peak, "result": result}}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=DATA_FILE.parents[1],
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert proc.returncode == 0, f"Processor failed: {proc.stderr}"
    payload = json.loads(proc.stdout)
    peak_mb = payload["peak_bytes"] / (1024 * 1024)
    res = payload["result"]

    assert peak_mb < 15.0, f"Peak traced memory too high: {peak_mb:.1f} MB (must be < 15 MB)"
    assert res["total_valid_events"] == 199_992
    assert res["malformed_lines"] == 8
    assert sum(v["events"] for v in res["tenants"].values()) == 199_992
    assert len(res["tenants"]) == 5
    assert len(res["top_errors"]) == 3
    assert sum(v["errors"] for v in res["tenants"].values()) > 35_000
