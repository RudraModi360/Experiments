"""Strategy 3: shrink old large tool outputs and call arguments to stubs."""

from __future__ import annotations

import copy
from typing import Any, Callable, Dict, List, Optional

from ..message import message_units


class OutputClearStrategy:
    def __init__(self, emit: Callable[..., None], save_full: Callable[[str, str], str],
                 on_clear_file: Optional[Callable[[str], None]] = None,
                 arg_limit: int = 600):
        self.emit = emit
        self.save_full = save_full
        self.on_clear_file = on_clear_file
        self.arg_limit = arg_limit

    def _shrink_args(self, m: Dict[str, Any]) -> bool:
        meta = m.setdefault("_meta", {})
        if meta.get("args_shrunk"):
            return False
        changed = False
        limit = max(300, int(self.arg_limit))
        keep = max(200, limit // 3)
        full_args = meta.setdefault("full_args", {})
        for idx, call in enumerate(m.get("tool_calls") or []):
            args = call["function"].get("arguments")
            if isinstance(args, dict):
                has_long = any(isinstance(v, str) and len(v) > limit for v in args.values())
                if has_long and idx not in full_args:
                    full_args[idx] = copy.deepcopy(args)
                for key, value in list(args.items()):
                    if isinstance(value, str) and len(value) > limit:
                        args[key] = value[:keep] + f"...[{len(value) - keep} more chars omitted from history]"
                        changed = True
        if not full_args:
            meta.pop("full_args", None)
        meta["args_shrunk"] = True
        return changed

    def clear_images(self, m: Dict[str, Any]) -> bool:
        """Drop a message's image pixels (descriptor kept for re-viewing)."""
        meta = m.setdefault("_meta", {})
        imgs = meta.get("images") or []
        if not imgs:
            return False
        meta["images_cleared"] = list(imgs)
        meta["images"] = []
        meta.pop("images", None)
        meta["image_cleared"] = True
        notes = "; ".join(
            f"{i.get('source_name') or i.get('path')} ({i.get('width')}x{i.get('height')}, "
            f"re-view: view_image('{i.get('path')}'))" for i in imgs if isinstance(i, dict)
        )
        text = m.get("content") or ""
        if isinstance(text, str) and "[image cleared" not in text:
            m["content"] = (text.rstrip() + f"\n[image cleared to save context: {notes}]").strip()
        return True

    def _clear_tool_message(self, m: Dict[str, Any]) -> bool:
        meta = m.setdefault("_meta", {})
        if meta.get("cleared") or meta.get("stubbed"):
            return False
        text = m.get("content") or ""
        tool = meta.get("tool") or m.get("tool_name") or "tool"
        if tool == "read_file" and meta.get("path"):
            rng = meta.get("range") or ["?", "?"]
            stub = (f"[CLEARED to save context: read_file {meta.get('display', meta['path'])} lines {rng[0]}-{rng[1]} "
                    f"(v{meta.get('version')}) - re-read it if you need the content]")
            if self.on_clear_file is not None:
                self.on_clear_file(meta["path"])
        else:
            path = meta.get("spill") or self.save_full(tool, text)
            start = " ".join(text[:200].split())
            stub = (f"[CLEARED to save context: {tool}({meta.get('args', '')}) -> {len(text)} chars. "
                    f"Starts: {start!r}. Full copy: {path}]")
            meta["spill"] = path
        meta["full"], meta["cleared"] = text, True
        m["content"] = stub
        return True

    def apply(self, history: List[Dict[str, Any]], target: int, keep_units: int,
              count_tokens: Callable[[List[Dict[str, Any]]], int], min_len: int = 500) -> int:
        units = message_units(history)
        n = 0
        for start, end in units[: max(0, len(units) - keep_units)]:
            for k in range(start, end):
                m = history[k]
                # Images cost hundreds of tokens regardless of text length:
                # clear pixels (text note + descriptor remain) before text.
                if (m.get("_meta") or {}).get("images"):
                    n += int(self.clear_images(m))
                if m["role"] == "assistant":
                    n += int(self._shrink_args(m))
                elif m["role"] == "tool" and isinstance(m.get("content"), str) and len(m.get("content") or "") > min_len:
                    n += int(self._clear_tool_message(m))
            if target and count_tokens(history) <= target:
                break
        return n
