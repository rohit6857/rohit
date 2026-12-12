"""Turn an uploaded file into pages Claude can read and we can ground against.

* PDFs are rasterised ourselves (so pixel boxes Claude returns map back to the
  page) and their text layer is kept with word positions for grounding.
* Photos and scans are resized to the size Claude processes them at.
* Excel and CSV files become a cell-addressed text grid; provenance is a cell
  reference instead of a box.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import mimetypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

# Claude 4.7 and later models (Opus 5.5, Haiku 5.5 ...) process images up to
# 2576 px on the long edge and 4784 visual tokens.
MAX_EDGE = 2576
MAX_VISUAL_TOKENS = 4784
MAX_SHEET_ROWS = 3000

PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff"}
SHEET_SUFFIXES = {".xlsx", ".xlsm", ".csv"}


class UnsupportedDocument(ValueError):
    pass


@dataclass
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass
class Page:
    number: int  # 1-based
    kind: str  # "pdf" | "image" | "sheet"
    text: str = ""
    image_png: bytes | None = None
    image_size: tuple[int, int] | None = None  # pixels of the image sent to Claude
    page_size: tuple[float, float] | None = None  # coordinate space of `words` (PDF points)
    words: list[Word] = field(default_factory=list)
    sheet_name: str | None = None
    cells: dict[str, Any] = field(default_factory=dict)  # "Sheet!B3" -> value

    @property
    def has_text_layer(self) -> bool:
        return bool(self.words)


@dataclass
class LoadedDocument:
    path: Path
    sha256: str
    mime_type: str
    pages: list[Page]

    @property
    def document_id(self) -> str:
        return f"doc_{self.sha256[:16]}"


def resized_size(width: int, height: int, max_edge: int = MAX_EDGE, max_tokens: int = MAX_VISUAL_TOKENS) -> tuple[int, int]:
    """The size Claude resizes an image to (from the vision-coordinates guide)."""

    def fits(w: int, h: int) -> bool:
        return (
            math.ceil(w / 28) * 28 <= max_edge
            and math.ceil(h / 28) * 28 <= max_edge
            and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens
        )

    if fits(width, height):
        return width, height
    if height > width:
        h, w = resized_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _fit_for_claude(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = resized_size(*img.size)
    if (w, h) != img.size:
        img = img.resize((w, h), Image.LANCZOS)
    return img


def load_document(path: str | Path) -> LoadedDocument:
    path = Path(path)
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    suffix = path.suffix.lower()
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if suffix in PDF_SUFFIXES:
        pages = _load_pdf(data)
    elif suffix in IMAGE_SUFFIXES:
        pages = _load_image(data)
    elif suffix in SHEET_SUFFIXES:
        pages = _load_csv(data, path.stem) if suffix == ".csv" else _load_xlsx(data)
    else:
        raise UnsupportedDocument(f"Unsupported file type: {path.name}")
    if not pages:
        raise UnsupportedDocument(f"No readable pages in {path.name}")
    return LoadedDocument(path=path, sha256=sha, mime_type=mime, pages=pages)


# --------------------------------------------------------------------------- PDF


def _load_pdf(data: bytes) -> list[Page]:
    import pdfplumber
    import pypdfium2 as pdfium

    pages: list[Page] = []
    pdf = pdfium.PdfDocument(data)
    with pdfplumber.open(io.BytesIO(data)) as plumber:
        for i, ppage in enumerate(plumber.pages):
            width_pt, height_pt = float(ppage.width), float(ppage.height)
            # Render at ~200 dpi, then fit to what Claude processes so pixel boxes map 1:1.
            target = resized_size(int(width_pt * 200 / 72), int(height_pt * 200 / 72))
            scale = target[0] / width_pt
            img = pdf[i].render(scale=scale).to_pil().convert("RGB")
            if img.size != target:
                img = img.resize(target, Image.LANCZOS)
            words = [
                Word(w["text"], float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]))
                for w in ppage.extract_words(keep_blank_chars=False, use_text_flow=True)
            ]
            text = ppage.extract_text(layout=True) or ""
            pages.append(
                Page(
                    number=i + 1,
                    kind="pdf",
                    text=text,
                    image_png=_png(img),
                    image_size=img.size,
                    page_size=(width_pt, height_pt),
                    words=words,
                )
            )
    pdf.close()
    return pages


# --------------------------------------------------------------------------- images


def _load_image(data: bytes) -> list[Page]:
    with Image.open(io.BytesIO(data)) as raw:
        frames = []
        for idx in range(getattr(raw, "n_frames", 1)):
            raw.seek(idx)
            frames.append(_fit_for_claude(raw.copy()))
    return [Page(number=i + 1, kind="image", image_png=_png(f), image_size=f.size) for i, f in enumerate(frames)]


# --------------------------------------------------------------------------- spreadsheets


def column_letter(idx: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while idx:
        idx, rem = divmod(idx - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sheet_page(number: int, name: str, rows: list[list[Any]]) -> Page:
    if len(rows) > MAX_SHEET_ROWS:
        raise UnsupportedDocument(
            f"Sheet '{name}' has {len(rows)} rows; split it into files of at most {MAX_SHEET_ROWS} rows."
        )
    cells: dict[str, Any] = {}
    lines = [f"Sheet '{name}' ({len(rows)} rows). Each line is one row; cells are written as REF=value."]
    for r, row in enumerate(rows, start=1):
        parts = []
        for c, value in enumerate(row, start=1):
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            ref = f"{column_letter(c)}{r}"
            cells[f"{name}!{ref}"] = value
            shown = value.isoformat() if hasattr(value, "isoformat") else value
            parts.append(f"{ref}={shown}")
        if parts:
            lines.append(" | ".join(parts))
    return Page(number=number, kind="sheet", text="\n".join(lines), sheet_name=name, cells=cells)


def _load_xlsx(data: bytes) -> list[Page]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    pages = []
    for i, ws in enumerate(wb.worksheets, start=1):
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        pages.append(_sheet_page(i, ws.title, rows))
    wb.close()
    return pages


def _load_csv(data: bytes, name: str) -> list[Page]:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    return [_sheet_page(1, name, rows)]
