"""Materialize per-instance repo checkouts at base_commit (shared clone cache)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from . import REPOS_DIR
from .dataset import Case


def _run(cmd: list, cwd: Path | None = None) -> None:
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd)}\n{(r.stderr or r.stdout)[:600]}")


def ensure_cache(repo: str) -> Path:
    slug = repo.replace("/", "__")
    cache = REPOS_DIR / slug
    if not (cache / ".git").exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        _run(["git", "clone", "--quiet", f"https://github.com/{repo}.git", str(cache)])
    return cache


def materialize(case: Case, dest: Path) -> Path:
    cache = ensure_cache(case.repo)
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(cache), str(dest)])
    _run(["git", "checkout", "--quiet", case.base_commit], cwd=dest)
    return dest
