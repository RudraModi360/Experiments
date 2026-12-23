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

    @staticmethod
    def _normalize_ws(name: str) -> str:
        """Fold Unicode spaces and common UTF-8 mojibake spaces (e.g. macOS NNBSP) for fallback matching."""
        s = name.replace("\u00e2\u0080\u00af", " ").replace("\u202f", " ").replace("\u00a0", " ")
        return " ".join(s.split())

    def _resolve_image(self, path: str) -> str:
        raw = str(path or "").strip()
        if raw.startswith("attachments/"):
            resolved = self.ctx.store.attachment_path(raw)
            if os.path.isfile(resolved):
                return resolved
            raise self.ctx.missing(resolved)
        resolved = self.ctx.resolve(raw)
        if os.path.exists(resolved):
            return resolved
        # Fallback: tolerate Unicode/mojibake whitespace differences in the same directory
        # (e.g., macOS screenshot narrow no-break space \u202f corrupted to â\x80¯ or plain space).
        parent, base = os.path.dirname(resolved), os.path.basename(resolved)
        if parent and os.path.isdir(parent) and base:
            target_norm = self._normalize_ws(base)
            try:
                matches = [
                    os.path.join(parent, entry)
                    for entry in os.listdir(parent)
                    if self._normalize_ws(entry) == target_norm
                ]
            except OSError:
                matches = []
            if len(matches) == 1 and os.path.isfile(matches[0]):
                return matches[0]
        return resolved

    def view_image(self, path: str, detail: str = "auto",
                   x: int = 0, y: int = 0, w: int = 0, h: int = 0,
                   coord_space: str = "pixels") -> ToolResult:
        vision_check = getattr(self.ctx, "vision_available", None)
        if callable(vision_check) and not vision_check():
            raise ToolError(
                "Vision input is unavailable (disabled or rejected by the active model endpoint); "
                "pixels cannot be shown. Do not retry view_image."
            )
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
        cspace = str(coord_space or "pixels").strip().lower()
        if cspace not in ("pixels", "rel1000"):
            cspace = "pixels"
        region: Optional[Dict[str, Any]] = None
        if w and h:
            if cspace == "rel1000":
                import io
                from PIL import Image as _PILImage
                with _PILImage.open(io.BytesIO(raw)) as _im:
                    nw, nh = _im.size
                px_x = max(0, min(nw - 1, int(round(x * nw / 1000.0))))
                px_y = max(0, min(nh - 1, int(round(y * nh / 1000.0))))
                px_w = max(1, int(round(w * nw / 1000.0)))
                px_h = max(1, int(round(h * nh / 1000.0)))
                region = {"x": px_x, "y": px_y, "w": px_w, "h": px_h}
            else:
                region = {"x": x, "y": y, "w": w, "h": h}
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
        orig_w, orig_h = processed.original_width, processed.original_height
        if orig_w and orig_h and (orig_w != processed.width or orig_h != processed.height):
            dims_note = f"shown {processed.width}x{processed.height} (native {orig_w}x{orig_h}; x/y/w/h crops use native pixels)"
        else:
            dims_note = f"{processed.width}x{processed.height}"
        header = (f"[view_image {disp} | {dims_note} | {processed.mime} | "
                  f"sha {desc['sha']} | ~{desc['est_tokens']} tokens | detail {detail}{region_note}]")
        if processed.first_frame_only:
            header += "\n(animated image: showing first frame only)"
        meta = {"path": path_key(resolved), "display": disp, "version": version,
                "range": [1, 1], "image_sha": desc["sha"]}
        return ToolResult(header + "\nImage shown inline with this result.",
                          meta=meta, images=[desc], capped=True)
