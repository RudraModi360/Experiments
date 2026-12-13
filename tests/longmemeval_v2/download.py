"""Fetch and verify the LongMemEval-V2 text-only dataset.

Downloads ``questions.jsonl``, ``haystacks/lme_v2_small.json`` and
``trajectories.jsonl`` (~1.2 GB) into ``--data``, and checks them against the
release ``checksums.sha256``. Screenshot tarballs (~6 GB) are **not** fetched:
this probe is text-only, and a11y trees carry the signal for 95% of questions.

    python3 -m tests.longmemeval_v2.download --data tests/longmemeval_v2/data
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import List, Optional

BASE = "https://huggingface.co/datasets/xiaowu0162/longmemeval-v2/resolve/main"
FILES = ("questions.jsonl", "haystacks/lme_v2_small.json", "trajectories.jsonl")
CHUNK = 8 * 1024 * 1024


def _log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] [download] {message}", file=sys.stdout, flush=True)


def _fetch(remote: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    resume_from = partial.stat().st_size if partial.is_file() else 0
    request = urllib.request.Request(remote, method="GET")
    if resume_from:
        request.add_header("Range", f"bytes={resume_from}-")
        _log(f"resuming {target.name} at {resume_from / 1e6:.0f} MB")
    mode = "ab" if resume_from else "wb"
    done = resume_from
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=120) as response, open(partial, mode) as handle:
        total = int(response.headers.get("Content-Length") or 0) + resume_from
        while True:
            chunk = response.read(CHUNK)
            if not chunk:
                break
            handle.write(chunk)
            done += len(chunk)
            if int(time.monotonic() - started) % 15 < 1:
                speed = done / max(1e-6, time.monotonic() - started) / 1e6
                _log(f"{target.name} {done / 1e6:.0f}/{total / 1e6:.0f} MB "
                     f"({speed:.1f} MB/s)")
    os.replace(partial, target)
    _log(f"{target.name} complete ({done / 1e6:.0f} MB)")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(data_root: Path) -> List[str]:
    """Check every downloaded file against the release checksum list."""
    checksums = data_root / "checksums.sha256"
    if not checksums.is_file():
        _fetch(f"{BASE}/checksums.sha256", checksums)
    wanted = {}
    for line in checksums.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            wanted[parts[1].lstrip("*")] = parts[0]
    problems: List[str] = []
    for relative in FILES:
        path = data_root / relative
        expected = wanted.get(relative)
        if expected is None:
            continue
        if not path.is_file():
            problems.append(f"missing {relative}")
            continue
        actual = _sha256(path)
        if actual != expected:
            problems.append(f"checksum mismatch {relative}: {actual} != {expected}")
        else:
            _log(f"sha256 ok {relative}")
    return problems


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", required=True, help="dataset directory to populate")
    parser.add_argument("--skip-verify", action="store_true")
    parser.add_argument("--only", help="comma-separated subset of files to fetch")
    args = parser.parse_args(argv)

    root = Path(args.data)
    root.mkdir(parents=True, exist_ok=True)
    files = [f for f in FILES if not args.only or f in {x.strip() for x in args.only.split(",")}]
    for relative in files:
        target = root / relative
        if target.is_file():
            _log(f"{relative} already present, skipping")
            continue
        _fetch(f"{BASE}/{relative}", target)
    if args.skip_verify:
        return 0
    problems = verify(root)
    if problems:
        for problem in problems:
            _log(f"PROBLEM {problem}")
        return 1
    _log("all files verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())