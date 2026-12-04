"""Extract textual snapshots and visual PNG previews of agent-created deliverables.

Used by the eval runner so LLM judges (Correctness, OutputQuality, VisualQuality)
evaluate the actual content and visual presentation of generated files rather than
relying solely on filenames and pass/fail check strings.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

VISUAL_EXTENSIONS = {".pptx", ".docx", ".xlsx", ".pdf"}
TEXT_EXTENSIONS = {
    ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
    ".toml", ".py", ".js", ".mjs", ".ts", ".tsx", ".sh", ".html", ".css", ".sql",
}
SKIP_PREFIXES = ("spill/", "__pycache__/", ".pytest_cache/", ".git/")


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    # Keep both ends: code/report previews often put the important summary or
    # closing structure at the end of the file.
    from . import optimize

    return optimize.truncate_text(text, limit)


def _extract_pptx(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        slides = sorted(
            (n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
            key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
        )
        notes = sorted(
            (n for n in names if re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", n)),
            key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
        )
        media = [n for n in names if n.startswith("ppt/media/")]
        parts = [f"[PPTX: {len(slides)} slides, {len(notes)} speaker-note slides, {len(media)} media assets]"]
        for idx, s in enumerate(slides, start=1):
            txt = " | ".join(
                t.strip() for t in ET.fromstring(zf.read(s)).itertext() if t and t.strip()
            )
            parts.append(f"Slide {idx}: {txt or '(empty)'}")
        for idx, n in enumerate(notes, start=1):
            txt = " ".join(
                t.strip() for t in ET.fromstring(zf.read(n)).itertext() if t and t.strip()
            )
            if txt:
                parts.append(f"Notes {idx}: {txt[:400]}")
        return "\n".join(parts)


def _extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
        paras: list[str] = []
        for p in root.iter():
            if p.tag.endswith("}p") or p.tag == "p":
                txt = "".join(t for t in p.itertext() if t).strip()
                if txt:
                    paras.append(txt)
        return f"[DOCX: {len(paras)} non-empty paragraphs]\n" + "\n".join(paras)


def _extract_xlsx(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    shared.append("".join(t for t in si.itertext() if t))
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [
            el.attrib.get("name", f"Sheet{i}")
            for i, el in enumerate(wb_root.iter(), start=1)
            if el.tag.endswith("}sheet") or el.tag == "sheet"
        ]
        sheet_files = sorted(
            (n for n in zf.namelist() if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)),
            key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
        )
        parts = [f"[XLSX: {len(sheet_names)} sheets ({', '.join(sheet_names)})]"]
        formula_count = 0
        errors_found: set[str] = set()
        for idx, sfile in enumerate(sheet_files):
            sname = sheet_names[idx] if idx < len(sheet_names) else sfile
            raw = zf.read(sfile).decode("utf-8", "replace")
            for err in ("#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A"):
                if err in raw:
                    errors_found.add(err)
            sroot = ET.fromstring(raw)
            rows_preview: list[str] = []
            for r_el in sroot.iter():
                if not (r_el.tag.endswith("}row") or r_el.tag == "row"):
                    continue
                vals: list[str] = []
                for c_el in r_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ctype = c_el.attrib.get("t", "")
                    f_text = v_text = is_text = ""
                    for child in c_el:
                        tag = child.tag.rsplit("}", 1)[-1]
                        if tag == "f" and child.text:
                            f_text = "=" + child.text
                            formula_count += 1
                        elif tag == "v" and child.text:
                            v_text = child.text
                        elif tag == "is":
                            is_text = "".join(t for t in child.itertext() if t)
                    if ctype == "s" and v_text.isdigit() and int(v_text) < len(shared):
                        cell = shared[int(v_text)]
                    elif ctype == "inlineStr":
                        cell = is_text
                    elif f_text:
                        cell = f"{f_text} [{v_text}]" if v_text else f_text
                    else:
                        cell = v_text
                    if cell:
                        vals.append(cell)
                if vals and len(rows_preview) < 18:
                    rows_preview.append(" | ".join(vals[:12]))
            parts.append(f"Sheet '{sname}':\n" + ("\n".join(rows_preview) or "(empty)"))
        parts.insert(1, f"Live formulas: {formula_count}; formula errors: {sorted(errors_found) or 'none'}")
        return "\n".join(parts)


def _extract_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            pages.append(f"Page {idx}:\n{txt or '(no extractable text)'}")
        return f"[PDF: {len(reader.pages)} pages]\n" + "\n\n".join(pages)
    except Exception as exc:
        raw = path.read_bytes().decode("latin-1", "replace")
        return f"[PDF fallback text ({exc})]\n{raw[:3000]}"


def _extract_file_text(path: Path, limit: int) -> str | None:
    suffix = path.suffix.lower()
    try:
        if suffix == ".pptx":
            return _clip(_extract_pptx(path), limit)
        if suffix == ".docx":
            return _clip(_extract_docx(path), limit)
        if suffix == ".xlsx":
            return _clip(_extract_xlsx(path), limit)
        if suffix == ".pdf":
            return _clip(_extract_pdf(path), limit)
        if suffix in TEXT_EXTENSIONS:
            raw = path.read_bytes()
            if b"\x00" in raw[:4096]:
                return None
            return _clip(raw.decode("utf-8", "replace"), limit)
    except Exception as exc:
        return f"[extract error for {path.name}: {type(exc).__name__}: {exc}]"
    return None


def _inspect_png(png_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"png": str(png_path), "width": None, "height": None, "blank": None}
    try:
        from PIL import Image, ImageStat
        with Image.open(png_path) as im:
            info["width"], info["height"] = im.size
            gray = im.convert("L")
            stat = ImageStat.Stat(gray)
            # Near-zero std-dev means a completely blank/solid-color page.
            info["blank"] = bool(stat.stddev[0] < 2.0)
    except Exception:
        pass
    return info


def _render_office_fallback_pngs(path: Path, rel: str, preview_dir: Path, max_pages: int = 3) -> list[dict[str, Any]]:
    """Render clean visual preview PNG(s) via PIL when qlmanage/LibreOffice cannot render OOXML."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return []

    def _font(size: int):
        for cand in (
            "/System/Library/Fonts/Helvetica.ttc",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
        ):
            if os.path.exists(cand):
                try:
                    return ImageFont.truetype(cand, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    suffix = path.suffix.lower()
    rendered: list[dict[str, Any]] = []
    f_title = _font(26)
    f_body = _font(16)
    f_small = _font(13)

    if suffix == ".pptx":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                slides = sorted(
                    (n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
                    key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
                )
                # Render up to 3 representative slides (first, middle, last) or first 3
                pick = slides[:max_pages] if len(slides) <= max_pages else [slides[0], slides[len(slides) // 2], slides[-1]]
                for s_name in pick:
                    s_num = int(re.search(r"(\d+)\.xml$", s_name).group(1))
                    img = Image.new("RGB", (1280, 720), (255, 255, 255))
                    draw = ImageDraw.Draw(img)
                    draw.rectangle([0, 0, 1280, 56], fill=(27, 54, 93))
                    draw.text((28, 14), f"{path.name} — Slide {s_num}/{len(slides)}", fill=(255, 255, 255), font=f_title)
                    root = ET.fromstring(zf.read(s_name))
                    lines: list[str] = []
                    for p_el in root.iter():
                        if p_el.tag.endswith("}p"):
                            txt = "".join(t for t in p_el.itertext() if t).strip()
                            if txt:
                                lines.append(txt)
                    y = 84
                    for idx, line in enumerate(lines[:22]):
                        wrapped = [line[i : i + 95] for i in range(0, len(line), 95)]
                        for wline in wrapped[:3]:
                            if y > 680:
                                break
                            draw.text((36, y), wline, fill=(20, 30, 45) if idx == 0 else (45, 55, 70), font=f_title if idx == 0 else f_body)
                            y += 34 if idx == 0 else 24
                        y += 6
                    out_png = preview_dir / f"{path.stem}_slide{s_num}.png"
                    img.save(str(out_png))
                    meta = _inspect_png(out_png)
                    meta["source"] = f"{rel} (slide {s_num}/{len(slides)})"
                    rendered.append(meta)
        except Exception:
            return []
        return rendered

    # Fallback preview for .docx / .xlsx
    text = _extract_file_text(path, 3500)
    if not text:
        return []
    img = Image.new("RGB", (1200, 1500), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 1200, 54], fill=(30, 41, 59))
    draw.text((24, 14), f"Preview: {path.name}", fill=(255, 255, 255), font=f_title)
    y = 76
    for raw_line in text.splitlines()[:55]:
        for chunk in [raw_line[i : i + 105] for i in range(0, max(1, len(raw_line)), 105)][:2]:
            if y > 1460:
                break
            draw.text((28, y), chunk, fill=(30, 35, 45), font=f_small)
            y += 22
    out_png = preview_dir / f"{path.stem}_preview.png"
    img.save(str(out_png))
    meta = _inspect_png(out_png)
    meta["source"] = rel
    rendered.append(meta)
    return rendered


def _render_visual_previews(path: Path, rel: str, preview_dir: Path, max_pages: int = 3) -> list[dict[str, Any]]:
    preview_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[dict[str, Any]] = []
    suffix = path.suffix.lower()

    # Prefer PyMuPDF (fitz) for multi-page PDFs if available.
    if suffix == ".pdf":
        try:
            import fitz  # type: ignore
            doc = fitz.open(str(path))
            for idx in range(min(len(doc), max_pages)):
                pix = doc[idx].get_pixmap(dpi=144)
                out_png = preview_dir / f"{path.stem}_p{idx + 1}.png"
                pix.save(str(out_png))
                meta = _inspect_png(out_png)
                meta["source"] = f"{rel} (page {idx + 1}/{len(doc)})"
                rendered.append(meta)
            doc.close()
            if rendered:
                return rendered
        except Exception:
            pass

    # macOS native Quick Look thumbnail/preview renderer (.pptx, .docx, .xlsx, .pdf)
    ql = shutil.which("qlmanage")
    if ql:
        try:
            subprocess.run(
                [ql, "-t", "-s", "1600", "-o", str(preview_dir), str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                check=False,
            )
            candidate = preview_dir / f"{path.name}.png"
            if candidate.is_file() and candidate.stat().st_size > 200:
                meta = _inspect_png(candidate)
                meta["source"] = rel
                rendered.append(meta)
        except Exception:
            pass
    if not rendered and suffix in {".pptx", ".docx", ".xlsx"}:
        rendered.extend(_render_office_fallback_pngs(path, rel, preview_dir, max_pages=max_pages))
    return rendered


def collect_deliverables(
    workspace_root: Path,
    diff: dict[str, list[str]],
    *,
    preview_dir: Path | None = None,
    max_chars_per_file: int = 5000,
    max_total_chars: int = 16000,
) -> dict[str, Any]:
    """Extract bounded textual content and visual previews for changed deliverables."""
    candidates = list(diff.get("added") or []) + list(diff.get("modified") or [])
    snapshots: list[str] = []
    previews: list[dict[str, Any]] = []
    used = 0

    for rel in candidates:
        norm = rel.replace(os.sep, "/")
        if norm.startswith(SKIP_PREFIXES) or norm.endswith(".pyc"):
            continue
        path = workspace_root / rel
        if not path.is_file():
            continue

        if used < max_total_chars:
            budget = min(max_chars_per_file, max_total_chars - used)
            extracted = _extract_file_text(path, budget)
            if extracted:
                block = f"=== Deliverable: {norm} ({path.stat().st_size} bytes) ===\n{extracted}"
                snapshots.append(block)
                used += len(block)

        if preview_dir is not None and path.suffix.lower() in VISUAL_EXTENSIONS and len(previews) < 4:
            previews.extend(_render_visual_previews(path, norm, preview_dir, max_pages=3))

    return {"snapshots": snapshots, "previews": previews}
