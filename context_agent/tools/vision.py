"""view_image tool: show a workspace image to the model (optionally cropped)."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from ..utilities.files import file_version, path_key
from ..utilities.images import is_image_path, make_descriptor, process_image_bytes
from .context import ToolExecutionContext
from .result import ToolError, ToolResult


class VisionTools:
    def __init__(self, ctx: ToolExecutionContext):
        self.ctx = ctx

    def _resolve_image(self, path: str) -> str:
        raw = str(path or "").strip()
        if raw.startswith("attachments/"):
            resolved = self.ctx.store.attachment_path(raw)
            if os.path.isfile(resolved):
                return resolved
            raise self.ctx.missing(resolved)
        return self.ctx.resolve(raw)

    def view_image(self, path: str, detail: str = "auto",
                   x: int = 0, y: int = 0, w: int = 0, h: int = 0) -> ToolResult:
        resolved = self._resolve_image(path)
        disp = self.ctx.short_path(resolved)
        if not os.path.exists(resolved):
            raise self.ctx.missing(resolved)
        if os.path.isdir(resolved):
            raise ToolError(f"'{disp}' is a directory; use list_files")
        if not is_image_path(resolved) and not resolved.startswith(self.ctx.store.attachments_dir):
            raise ToolError(f"'{disp}' is not a recognised image (png/jpg/webp/gif/bmp)")
        size = os.path.getsize(resolved)
        cap = int(getattr(self.ctx.cfg, "max_image_bytes", 10 * 1024 * 1024) or 10 * 1024 * 1024)
        if size > cap:
            raise ToolError(f"image is {size} bytes, above the {cap}-byte limit; "
                            "crop it with a region or downscale it first")
        with open(resolved, "rb") as handle:
            raw = handle.read()
        region: Optional[Dict[str, Any]] = {"x": x, "y": y, "w": w, "h": h} if (w and h) else None
        detail = (str(detail or "auto")).strip().lower()
        if detail not in ("auto", "high", "low"):
            detail = "auto"
        try:
            processed = process_image_bytes(
                raw, detail=detail, region=region,
                edge_auto=int(getattr(self.ctx.cfg, "max_image_edge_auto", 1568) or 1568),
                edge_high=int(getattr(self.ctx.cfg, "max_image_edge_high", 3072) or 3072),
                jpeg_quality=int(getattr(self.ctx.cfg, "image_jpeg_quality", 82) or 82),
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        rel = self.ctx.store.save_attachment(processed.data, processed.ext)
        desc = make_descriptor(processed, rel_path=rel,
                               source_name=os.path.basename(resolved), detail=detail, region=region)
        version = file_version(resolved) or ""
        region_note = f" | crop {region['x']},{region['y']} {region['w']}x{region['h']}px" if region else ""
        header = (f"[view_image {disp} | {processed.width}x{processed.height} | {processed.mime} | "
                  f"sha {desc['sha']} | ~{desc['est_tokens']} tokens | detail {detail}{region_note}]")
        if processed.first_frame_only:
            header += "\n(animated image: showing first frame only)"
        meta = {"path": path_key(resolved), "display": disp, "version": version,
                "range": [1, 1], "image_sha": desc["sha"]}
        return ToolResult(header + "\nImage shown inline with this result.",
                          meta=meta, images=[desc], capped=True)
