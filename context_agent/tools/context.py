"""Shared execution context for tool implementations: paths, spilling and limits."""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import threading
from typing import Iterator

from ..config import Config
from ..state.file_tracker import FileTracker
from ..state.working_state import WorkingState
from ..storage.session_store import SessionStore
from .constants import SKIP_DIRS
from .result import ToolError


class ToolExecutionContext:
    def __init__(self, cfg: Config, files: FileTracker, state: WorkingState, store: SessionStore):
        self.cfg = cfg
        self.files = files
        self.state = state
        self.store = store
        self._default_cap = cfg.max_tool_chars
        self._local = threading.local()
        self._spill_lock = threading.Lock()
        # Optional callable() -> bool wired by IntelligentAgent so view_image
        # fails honestly when vision is disabled or rejected by the endpoint.
        self.vision_available = None

    @property
    def cap(self) -> int:
        val = getattr(self._local, "cap", None)
        return self._default_cap if val is None else val

    @cap.setter
    def cap(self, value: int) -> None:
        # Thread-local only: writing the shared default here lets a parallel
        # worker's per-call cap leak into every other thread that has not set
        # its own value yet.
        self._local.cap = value

    @property
    def spill_dir(self) -> str:
        return self.store.spill_dir

    def resolve(self, path: str) -> str:
        if not path or not path.strip():
            raise ToolError("empty path")
        raw = path.strip()
        # Handle relative 'spill/...', './spill/...', or hallucinated '/workspace/spill/...' paths
        norm = raw.replace("\\", "/")
        for prefix in ("spill/", "./spill/", "/workspace/spill/"):
            if norm.startswith(prefix):
                rel = norm[len(prefix):].lstrip("/")
                if not norm.startswith("/workspace/"):
                    local = os.path.abspath(norm)
                    if os.path.exists(local):
                        return local
                if rel and ".." not in rel.split("/"):
                    return os.path.abspath(os.path.join(self.store.spill_dir, rel))
        return os.path.abspath(os.path.expanduser(raw))

    def is_spill(self, path: str) -> bool:
        spill = os.path.normcase(os.path.abspath(self.store.spill_dir)) + os.sep
        return os.path.normcase(os.path.abspath(path)).startswith(spill)

    def short_path(self, path: str) -> str:
        abs_p = os.path.abspath(path)
        if self.is_spill(abs_p):
            return "spill/" + os.path.basename(abs_p)
        try:
            rel = os.path.relpath(abs_p, os.getcwd())
            if rel == ".":
                return "."
            if not rel.startswith("..") and not os.path.isabs(rel):
                return rel
        except ValueError:
            pass
        return abs_p

    @staticmethod
    def display_path(path: str, base: str) -> str:
        try:
            return os.path.relpath(path, base)
        except ValueError:
            return path

    @staticmethod
    def walk_files(root: str, max_files: int = 5000) -> Iterator[str]:
        count = 0
        for cur, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                count += 1
                if count > max_files:
                    return
                yield os.path.join(cur, name)

    def missing(self, p: str) -> ToolError:
        hint = ""
        parent = os.path.dirname(p) or "."
        if os.path.isdir(parent):
            close = difflib.get_close_matches(os.path.basename(p), os.listdir(parent), n=3, cutoff=0.5)
            if close:
                hint = " Did you mean: " + ", ".join(close) + "?"
        return ToolError(f"'{self.short_path(p)}' does not exist.{hint}")

    def save_spill(self, tag: str, text: str) -> str:
        digest = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:10]
        with self._spill_lock:
            os.makedirs(self.store.spill_dir, exist_ok=True)
            path = os.path.join(self.store.spill_dir, f"{re.sub(r'[^A-Za-z0-9_]', '_', tag)}_{digest}.txt")
            with open(path, "w", encoding="utf-8", errors="replace") as handle:
                handle.write(text)
        return path
