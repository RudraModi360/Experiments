"""Image probing, preprocessing and token estimation for vision support.

Rules that matter here:

* Originals are never modified; callers store the returned bytes.
* ``auto`` detail downsizes only past 1568px on the long edge. Small images
  are re-encoded losslessly (PNG) or at near-original quality (JPEG q92) so
  EXIF is dropped without pixel damage — a researcher screenshot stays exact.
* ``high`` detail allows up to 3072px, for dense text/charts where the user
  explicitly wants fidelity over cost.
* A ``region`` crop is taken at native resolution *before* any downsizing, so
  zooming beats globally shrinking a dense image.
"""

from __future__ import annotations

import hashlib
import io
import math
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
MIME_BY_FORMAT = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
}
EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}


def is_image_path(path: str) -> bool:
    lower = str(path or "").lower()
    return any(lower.endswith(ext) for ext in IMAGE_EXTENSIONS)


def estimate_image_tokens(width: int, height: int) -> int:
    """OpenAI-style tiling estimate: 85 base + 85 per 512px tile.

    Providers differ (Gemini bills flat/tiles, llama.cpp by its vision
    projector), but this is a sane conservative middle that keeps budget
    accounting honest without pretending to be exact per-backend.
    """
    if width <= 0 or height <= 0:
        return 0
    tiles = math.ceil(width / 512) * math.ceil(height / 512)
    return 85 + 85 * tiles


@dataclass
class ProcessedImage:
    data: bytes
    mime: str
    width: int
    height: int
    original_width: int = 0
    original_height: int = 0
    source_format: str = ""
    first_frame_only: bool = False
    cropped: bool = False

    @property
    def sha(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def ext(self) -> str:
        return EXT_BY_MIME.get(self.mime, ".png")


def _load_pillow():
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise RuntimeError(
            "Pillow is required for image support (pip install pillow); "
            "text-only operation does not need it"
        ) from exc
    return Image, ImageOps


def probe_image(data: bytes) -> Tuple[str, int, int]:
    """Return ``(mime, width, height)`` from the bytes themselves (no trust in names)."""
    if not data:
        raise ValueError("empty image data")
    Image, _ = _load_pillow()
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            fmt = (im.format or "").upper()
            mime = MIME_BY_FORMAT.get(fmt)
            if not mime:
                raise ValueError(f"unsupported image format: {fmt or 'unknown'}")
            return mime, int(im.width), int(im.height)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"could not read image ({type(exc).__name__}: {exc})") from exc


def process_image_bytes(
    data: bytes,
    *,
    detail: str = "auto",
    region: Optional[Dict[str, Any]] = None,
    edge_auto: int = 1568,
    edge_high: int = 3072,
    jpeg_quality: int = 82,
) -> ProcessedImage:
    """Validate + (optionally crop/resize/re-encode) one image.

    ``region`` is ``{"x":…, "y":…, "w":…, "h":…}`` in pixels, applied at
    native resolution before downsizing. Anything unreadable raises
    ``ValueError`` with a user-facing message.
    """
    if not data:
        raise ValueError("empty image data")
    Image, ImageOps = _load_pillow()
    detail = (detail or "auto").strip().lower()
    if detail not in ("auto", "high", "low"):
        detail = "auto"
    cap = edge_high if detail == "high" else edge_auto
    if detail == "low":
        cap = min(cap, 1024)

    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            source_format = (im.format or "").upper()
            first_frame_only = False
            if getattr(im, "n_frames", 1) and im.n_frames > 1:
                im.seek(0)
                first_frame_only = True
            im = ImageOps.exif_transpose(im)
            original_width, original_height = int(im.width), int(im.height)
            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)

            cropped = False
            if region:
                try:
                    x, y = int(region.get("x") or 0), int(region.get("y") or 0)
                    w, h = int(region.get("w") or 0), int(region.get("h") or 0)
                except (TypeError, ValueError):
                    raise ValueError("region values must be integers (x, y, w, h in pixels)")
                if w > 0 and h > 0:
                    x0, y0 = max(0, min(x, im.width - 1)), max(0, min(y, im.height - 1))
                    x1, y1 = min(im.width, x0 + w), min(im.height, y0 + h)
                    if x1 - x0 < 8 or y1 - y0 < 8:
                        raise ValueError("region is too small (minimum 8x8 px)")
                    if not (x0 <= 0 and y0 <= 0 and x1 >= im.width and y1 >= im.height):
                        im = im.crop((x0, y0, x1, y1))
                        cropped = True

            resized = False
            longest = max(im.width, im.height)
            if longest > cap:
                scale = cap / float(longest)
                new_size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
                im = im.resize(new_size, Image.LANCZOS)
                resized = True

            out = io.BytesIO()
            if has_alpha and source_format in ("PNG", "WEBP"):
                im.convert("RGBA").save(out, format="PNG", optimize=True)
                mime = "image/png"
            elif not resized and source_format == "PNG":
                # Pixel-identical re-encode: drops EXIF, keeps screenshots exact.
                im.save(out, format="PNG", optimize=True)
                mime = "image/png"
            else:
                quality = 92 if not resized else jpeg_quality
                rgb = im.convert("RGB")
                rgb.save(out, format="JPEG", quality=quality, optimize=True)
                mime = "image/jpeg"
            payload = out.getvalue()
            return ProcessedImage(
                data=payload, mime=mime, width=int(im.width), height=int(im.height),
                original_width=original_width, original_height=original_height,
                source_format=source_format, first_frame_only=first_frame_only, cropped=cropped,
            )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"could not read image ({type(exc).__name__}: {exc})") from exc


def make_descriptor(
    processed: ProcessedImage,
    *,
    rel_path: str,
    source_name: str = "",
    detail: str = "auto",
    region: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """JSON-safe descriptor stored in `_meta["images"]` (never the bytes)."""
    desc: Dict[str, Any] = {
        "path": rel_path,
        "mime": processed.mime,
        "width": processed.width,
        "height": processed.height,
        "bytes": len(processed.data),
        "sha": processed.sha[:16],
        "est_tokens": estimate_image_tokens(processed.width, processed.height),
        "detail": (detail or "auto").strip().lower(),
        "source_name": source_name or rel_path,
    }
    if region:
        desc["region"] = {k: int(region.get(k) or 0) for k in ("x", "y", "w", "h")}
    return desc
