"""Turn an uploaded file into pages Claude can read and we can ground against.

* PDFs are rasterised ourselves (so pixel boxes Claude returns map back to the
  page) and their text layer is kept with word positions for grounding.
* Photos and scans are resized to the size Claude processes them at.
* Excel and CSV files become a cell-addressed text grid; provenance is a cell
  reference instead of a box.
* Several photos of one bill can be loaded as one document (``load_documents``).
* Photos get a quality check (blur, darkness, contrast, resolution) and PDF text
  layers a sanity check (old Hindi fonts and scanner OCR often produce garbage),
  so bad inputs are flagged instead of silently trusted.
* Long registers are split into chunks for extraction (``split_for_extraction``).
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

from PIL import Image, ImageFilter, ImageOps, ImageStat

# Claude 4.7 and later models (Opus 5.5, Haiku 5.5 ...) process images up to
# 2576 px on the long edge and 4784 visual tokens.
MAX_EDGE = 2576
MAX_VISUAL_TOKENS = 4784
MAX_SHEET_ROWS = 20000
CHUNK_ROWS = 300  # sheet rows per extraction call for long registers
CHUNK_PAGES = 6  # PDF / photo pages per extraction call for long registers
HEADER_ROWS = 6  # first rows of a sheet repeated in every chunk, for column headings

# Photo quality thresholds, measured on the photo scaled to 1000 px wide (see assess_image).
MIN_SHARPNESS = 0.25  # Laplacian variance over grey-level variance: ~0.9 sharp, ~0.2 at a 1.5 px blur
MIN_PAPER_LEVEL = 100  # 90th-percentile grey level: below this the photo is too dark
MIN_INK_CONTRAST = 70  # paper level minus darkest-0.1% level: below this the print is faded
MIN_SHORT_EDGE = 900  # pixels of the original photo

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
    row_lines: list[tuple[int, str]] = field(default_factory=list)  # sheets: (row number, rendered row)
    source_file: str | None = None  # set when several files form one document
    text_layer_ok: bool = True
    quality: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def has_text_layer(self) -> bool:
        return bool(self.words)


@dataclass
class LoadedDocument:
    path: Path
    sha256: str
    mime_type: str
    pages: list[Page]
    file_names: list[str] = field(default_factory=list)
    chunk_note: str | None = None  # set on chunks: which rows or pages to extract

    @property
    def document_id(self) -> str:
        return f"doc_{self.sha256[:16]}"

    @property
    def name(self) -> str:
        return " + ".join(self.file_names) if self.file_names else self.path.name

    @property
    def warnings(self) -> list[str]:
        return [w for p in self.pages for w in p.warnings]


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
    return LoadedDocument(path=path, sha256=sha, mime_type=mime, pages=pages, file_names=[path.name])


def load_documents(paths: list[str | Path]) -> LoadedDocument:
    """Load several files (say, two phone photos of one bill) as one document, pages in the given order."""
    paths = [Path(p) for p in paths]
    if len(paths) == 1:
        return load_document(paths[0])
    parts = [load_document(p) for p in paths]
    kinds = {pg.kind for d in parts for pg in d.pages}
    if "sheet" in kinds and len(kinds) > 1:
        raise UnsupportedDocument("Cannot combine spreadsheets with PDFs or photos in one document")
    pages: list[Page] = []
    for d in parts:
        for pg in d.pages:
            pg.number = len(pages) + 1
            pg.source_file = d.path.name
            pg.warnings = [f"{d.path.name}: {w}" for w in pg.warnings]
            pages.append(pg)
    sha = hashlib.sha256("".join(d.sha256 for d in parts).encode()).hexdigest()
    mimes = {d.mime_type for d in parts}
    return LoadedDocument(path=paths[0], sha256=sha, mime_type=mimes.pop() if len(mimes) == 1 else "multipart/mixed",
                          pages=pages, file_names=[p.name for p in paths])


# --------------------------------------------------------------------------- quality checks


def _percentile(hist: list[int], q: float) -> int:
    total, seen = sum(hist), 0
    for level, n in enumerate(hist):
        seen += n
        if seen >= total * q:
            return level
    return 255


def assess_image(img: Image.Image, original_size: tuple[int, int] | None = None) -> tuple[dict[str, float], list[str]]:
    """Blur, exposure, contrast and resolution of a photo or scan, with warnings for a reviewer.

    Documents are mostly blank paper, so exposure and contrast use percentiles (paper = 90th, ink = darkest
    0.1%) rather than the mean, and sharpness is the Laplacian variance relative to the image's own variance,
    so dense and sparse pages score alike.
    """
    grey = img.convert("L")
    grey = grey.resize((1000, max(1, round(grey.height * 1000 / grey.width))), Image.BILINEAR)
    lap = grey.filter(ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=128))
    hist = grey.histogram()
    paper, ink = _percentile(hist, 0.90), _percentile(hist, 0.001)
    w, h = original_size or img.size
    q = {
        "sharpness": round(ImageStat.Stat(lap).var[0] / max(1.0, ImageStat.Stat(grey).var[0]), 3),
        "paper_level": float(paper),
        "ink_contrast": float(paper - ink),
        "short_edge_px": float(min(w, h)),
    }
    warnings = []
    if q["paper_level"] < MIN_PAPER_LEVEL:
        warnings.append(f"is too dark (paper grey level {paper}); retake in better light")
    elif q["ink_contrast"] < MIN_INK_CONTRAST:
        warnings.append(f"has faded or low-contrast print (contrast {paper - ink}); carbon copy or washed-out photo?")
    if q["sharpness"] < MIN_SHARPNESS:
        warnings.append(f"looks blurred (sharpness {q['sharpness']:.2f}, want {MIN_SHARPNESS}+); retake if possible")
    if q["short_edge_px"] < MIN_SHORT_EDGE:
        warnings.append(f"is low resolution ({w}x{h} px); small print may be unreadable")
    return q, warnings


def text_layer_is_garbled(text: str) -> bool:
    """True for text layers that do not hold real characters (unmapped font glyphs, legacy Hindi fonts)."""
    if not text.strip():
        return False
    if "(cid:" in text:
        return True
    chars = [c for c in text if not c.isspace()]
    bad = sum(1 for c in chars if c == "\ufffd" or "\ue000" <= c <= "\uf8ff" or (ord(c) < 32))
    return bad / max(1, len(chars)) > 0.02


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
            page = Page(number=i + 1, kind="pdf", text=text, image_png=_png(img), image_size=img.size,
                        page_size=(width_pt, height_pt), words=words)
            if text_layer_is_garbled(text + " ".join(w.text for w in words)):
                page.words, page.text_layer_ok = [], False
                page.warnings.append(f"page {i + 1}: text layer is unreadable (unmapped or legacy font); "
                                     "values are read from the image only")
            if not page.words:
                page.quality, warns = assess_image(img)
                page.warnings += [f"page {i + 1} {w}" for w in warns if "resolution" not in w]
            pages.append(page)
    pdf.close()
    return pages


# --------------------------------------------------------------------------- images


def _load_image(data: bytes) -> list[Page]:
    pages = []
    with Image.open(io.BytesIO(data)) as raw:
        for idx in range(getattr(raw, "n_frames", 1)):
            raw.seek(idx)
            original = ImageOps.exif_transpose(raw.copy())
            fitted = _fit_for_claude(original)
            quality, warns = assess_image(fitted, original.size)
            n = idx + 1
            pages.append(Page(number=n, kind="image", image_png=_png(fitted), image_size=fitted.size,
                              quality=quality, warnings=[f"photo page {n} {w}" for w in warns]))
    return pages


# --------------------------------------------------------------------------- spreadsheets


def column_letter(idx: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while idx:
        idx, rem = divmod(idx - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sheet_header(name: str, n_rows: int, hidden: bool = False) -> str:
    state = " (hidden sheet)" if hidden else ""
    return f"Sheet '{name}'{state} ({n_rows} rows). Each line is one row; cells are written as REF=value."


def _sheet_page(number: int, name: str, rows: list[list[Any]], hidden: bool = False) -> Page:
    if len(rows) > MAX_SHEET_ROWS:
        raise UnsupportedDocument(
            f"Sheet '{name}' has {len(rows)} rows; split it into files of at most {MAX_SHEET_ROWS} rows."
        )
    cells: dict[str, Any] = {}
    lines = [_sheet_header(name, len(rows), hidden)]
    row_lines: list[tuple[int, str]] = []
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
            row_lines.append((r, lines[-1]))
    page = Page(number=number, kind="sheet", text="\n".join(lines), sheet_name=name, cells=cells,
                row_lines=row_lines)
    if hidden:
        page.warnings.append(f"sheet '{name}' is hidden in the workbook; check whether its rows belong in the data")
    return page


def _load_xlsx(data: bytes) -> list[Page]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    formulas = openpyxl.load_workbook(io.BytesIO(data), data_only=False, read_only=True)
    pages = []
    for i, ws in enumerate(wb.worksheets, start=1):
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        page = _sheet_page(i, ws.title, rows, hidden=ws.sheet_state != "visible")
        # Files written by tools other than Excel (some ERP exports, scripts) keep formulas without the
        # computed values, so totals and quantities would silently read as empty.
        missing = 0
        for r, frow in enumerate(formulas.worksheets[i - 1].iter_rows(values_only=True)):
            for c, fval in enumerate(frow):
                if isinstance(fval, str) and fval.startswith("=") and (r >= len(rows) or c >= len(rows[r])
                                                                       or rows[r][c] is None):
                    missing += 1
        if missing:
            page.warnings.append(f"sheet '{ws.title}': {missing} formula cell(s) have no saved value; open the file "
                                 "in Excel and save it again, or export it again from the ERP")
        pages.append(page)
    wb.close()
    formulas.close()
    return pages


def _load_csv(data: bytes, name: str) -> list[Page]:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    return [_sheet_page(1, name, rows)]


# --------------------------------------------------------------------------- chunking


def split_for_extraction(doc: LoadedDocument, max_rows: int = CHUNK_ROWS,
                         max_pages: int = CHUNK_PAGES) -> list[LoadedDocument]:
    """Split a long register into pieces small enough for one extraction call each.

    Sheet chunks repeat the sheet's first rows so Claude sees the column headings, and say which rows to
    extract. Cell references and page numbers stay those of the whole document, so grounding still works
    against the original. Short documents come back unchanged, as a one-item list.
    """
    if doc.pages[0].kind == "sheet":
        total = sum(len(p.row_lines) for p in doc.pages)
        if total <= max_rows:
            return [doc]
        chunks = []
        for p in doc.pages:
            head = p.row_lines[:HEADER_ROWS]
            for i in range(0, len(p.row_lines), max_rows):
                part = p.row_lines[i:i + max_rows]
                first, last = part[0][0], part[-1][0]
                lines = [_sheet_header(p.sheet_name, len(p.row_lines))]
                if i:  # later chunks: repeat the top of the sheet so the column headings are known
                    lines.append(f"(rows {head[0][0]}-{head[-1][0]}: top of the sheet, shown for headings only)")
                    lines += [t for _, t in head]
                    lines.append(f"(rows {first}-{last}: extract from these)")
                lines += [t for _, t in part]
                page = Page(number=p.number, kind="sheet", text="\n".join(lines), sheet_name=p.sheet_name,
                            cells=p.cells, source_file=p.source_file)
                note = (f"This is part of a long sheet. Extract entries only from rows {first} to {last} of sheet "
                        f"'{p.sheet_name}'" + ("; the top rows are repeated for the column headings only." if i else "."))
                chunks.append(LoadedDocument(path=doc.path, sha256=doc.sha256, mime_type=doc.mime_type, pages=[page],
                                             file_names=doc.file_names, chunk_note=note))
        return chunks
    if len(doc.pages) <= max_pages:
        return [doc]
    chunks = []
    for i in range(0, len(doc.pages), max_pages):
        part = doc.pages[i:i + max_pages]
        note = (f"This is pages {part[0].number} to {part[-1].number} of a {len(doc.pages)}-page register. Use the "
                "printed page numbers above for evidence. Header fields may be on another part: mark them not "
                "found if they are not on these pages.")
        chunks.append(LoadedDocument(path=doc.path, sha256=doc.sha256, mime_type=doc.mime_type, pages=part,
                                     file_names=doc.file_names, chunk_note=note))
    return chunks
