"""Tie every value Claude reports back to the page it came from.

Claude returns a verbatim quote, a page number and a pixel box. We do not
trust any of that blindly:

* For PDFs with a text layer we search the page's words for the quote and take
  the box from the PDF itself (``exact_quote``). If the full quote is not
  there we look for the value alone (``value_only``).
* For scans and photos there are no words, so we keep Claude's box, checked to
  lie on the page (``model_box``).
* For spreadsheets we look up the cell and compare its contents (``cell``).
* If nothing matches, the field is ``ungrounded`` and goes to review.

Boxes are stored as fractions of the page (0 to 1, origin top-left) so a
review UI can draw them on any rendering of the page.
"""

from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel

from .fields import Evidence
from .loaders import LoadedDocument, Page

GroundingMethod = Literal["exact_quote", "value_only", "cell", "model_box", "ungrounded", "absent"]


class NormBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float


class Grounding(BaseModel):
    method: GroundingMethod
    page: Optional[int] = None
    box: Optional[NormBox] = None
    cell: Optional[str] = None
    value_in_quote: bool = True
    transliterated: bool = False  # quote is in Hindi / Punjabi script and the value is its English rendering
    note: Optional[str] = None


_NON_ALNUM = re.compile(r"[^0-9a-z\u0900-\u0a7f.]+")
# Devanagari (०-९) and Gurmukhi (੦-੯) digits read as ASCII digits.
_INDIC_DIGITS = str.maketrans({**{chr(0x0966 + i): str(i) for i in range(10)},
                               **{chr(0x0A66 + i): str(i) for i in range(10)}})
_INDIC_LETTER = re.compile(r"[\u0900-\u0965\u0970-\u0a65\u0a70-\u0a7f]")
# Quotes shorter than this (after normalising) match too many places on a page to prove anything.
MIN_QUOTE_CHARS = 3


def _norm(text: str) -> str:
    return _NON_ALNUM.sub("", text.lower().translate(_INDIC_DIGITS))


def _digits(text: str) -> str:
    return re.sub(r"[^0-9]", "", text.translate(_INDIC_DIGITS))


def has_indic_script(text: str) -> bool:
    return bool(_INDIC_LETTER.search(text or ""))


def number_tokens(value: float) -> list[str]:
    """Digit strings that a printed number could reduce to (1,24,560.00 -> '12456000' or '124560')."""
    out = []
    if float(value).is_integer():
        i = str(int(abs(value)))
        out += [i, i + "0", i + "00", i + "000"]
    else:
        for places in (1, 2, 3, 4):
            s = f"{abs(value):.{places}f}"
            out.append(_digits(s))
    return list(dict.fromkeys(out))


def _value_in_text(value: Any, text: str) -> bool:
    if value is None:
        return True
    if isinstance(value, (int, float)):
        digits = _digits(text)
        return any(tok in digits for tok in number_tokens(float(value)))
    norm_v = _norm(str(value))
    return not norm_v or norm_v in _norm(text) or _dates_match(str(value), text)


_MONTHS = {name: i for i, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
# Hindi and Punjabi month names, matched on their first letters.
for i, names in enumerate([
    ("जनवरी", "ਜਨਵਰੀ"), ("फरवरी", "फ़रवरी", "ਫਰਵਰੀ", "ਫ਼ਰਵਰੀ"), ("मार्च", "ਮਾਰਚ"), ("अप्रैल", "ਅਪ੍ਰੈਲ", "ਅਪਰੈਲ"),
    ("मई", "ਮਈ"), ("जून", "ਜੂਨ"), ("जुलाई", "ਜੁਲਾਈ"), ("अगस्त", "ਅਗਸਤ"), ("सितंबर", "सितम्बर", "ਸਤੰਬਰ"),
    ("अक्टूबर", "अक्तूबर", "ਅਕਤੂਬਰ"), ("नवंबर", "नवम्बर", "ਨਵੰਬਰ"), ("दिसंबर", "दिसम्बर", "ਦਸੰਬਰ"),
], start=1):
    for n in names:
        _MONTHS[n] = i
_DATE_RE = re.compile(r"(\d{1,2})\s*[./\- ]\s*(\d{1,2}|[A-Za-z\u0900-\u097f\u0a00-\u0a7f]{2,12})\s*[./\-, ]\s*(\d{2,4})")


def _month_number(token: str) -> int:
    if token.isdigit():
        return int(token)
    low = token.lower()
    if low in _MONTHS:
        return _MONTHS[low]
    if low[:3] in _MONTHS:
        return _MONTHS[low[:3]]
    return next((m for name, m in _MONTHS.items() if len(name) > 3 and low.startswith(name[:3])), 0)


def _dates_match(iso: str, text: str) -> bool:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso)
    if not m:
        return False
    y, mo, d = m.groups()
    candidates = _DATE_RE.findall(text.translate(_INDIC_DIGITS))
    for dd, mm, yy in candidates:
        mm_num = _month_number(mm)
        yy_full = yy if len(yy) == 4 else "20" + yy
        if int(dd) == int(d) and mm_num == int(mo) and yy_full == y:
            return True
    return False


def _box_of(page: Page, start: int, end: int) -> NormBox:
    ws = page.words[start:end]
    w, h = page.page_size
    return NormBox(
        x0=min(x.x0 for x in ws) / w,
        y0=min(x.top for x in ws) / h,
        x1=max(x.x1 for x in ws) / w,
        y1=max(x.bottom for x in ws) / h,
    )


def _find_quote(page: Page, quote: str) -> Optional[NormBox]:
    target = _norm(quote)
    if len(target) < MIN_QUOTE_CHARS:
        return None
    norm_words = [_norm(w.text) for w in page.words]
    joined, owner = "", []
    for idx, nw in enumerate(norm_words):
        joined += nw
        owner += [idx] * len(nw)
    pos = joined.find(target)
    if pos < 0:
        return None
    return _box_of(page, owner[pos], owner[pos + len(target) - 1] + 1)


def _find_number(page: Page, value: float, near: Optional[NormBox]) -> Optional[NormBox]:
    tokens = set(number_tokens(value))
    hits = [i for i, w in enumerate(page.words) if _digits(w.text) and _digits(w.text) in tokens]
    if not hits:
        return None
    boxes = [_box_of(page, i, i + 1) for i in hits]
    if near is None or len(boxes) == 1:
        return boxes[0] if len(boxes) == 1 else None  # ambiguous without a hint
    cx, cy = (near.x0 + near.x1) / 2, (near.y0 + near.y1) / 2
    return min(boxes, key=lambda b: ((b.x0 + b.x1) / 2 - cx) ** 2 + ((b.y0 + b.y1) / 2 - cy) ** 2)


def _model_box(page: Page, ev: Evidence) -> Optional[NormBox]:
    if ev.box is None or page.image_size is None:
        return None
    w, h = page.image_size
    b = ev.box
    x0, x1 = sorted((max(0.0, min(b.x0, w)), max(0.0, min(b.x1, w))))
    y0, y1 = sorted((max(0.0, min(b.y0, h)), max(0.0, min(b.y1, h))))
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return NormBox(x0=x0 / w, y0=y0 / h, x1=x1 / w, y1=y1 / h)


_LEADING_NUMBER = re.compile(r"^\s*(?:rs\.?|inr|₹)?\s*(-?[\d,]*\.?\d+)")


def _cell_number(cell_value: Any) -> Optional[float]:
    """The number in a cell, also when stored as text: '1,20,450.50', '120.450 MT', 'Rs. 4,500/-'."""
    if isinstance(cell_value, bool):
        return None
    if isinstance(cell_value, (int, float)):
        return float(cell_value)
    m = _LEADING_NUMBER.match(str(cell_value).lower().translate(_INDIC_DIGITS))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _excel_serial_date(n: float) -> Optional[str]:
    from datetime import date, timedelta

    if 20000 < n < 80000 and float(n).is_integer():  # 1954 to 2119
        return (date(1899, 12, 30) + timedelta(days=int(n))).isoformat()
    return None


def _cell_matches(cell_value: Any, value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (int, float)):
        cv = _cell_number(cell_value)
        if cv is None:
            return _value_in_text(value, str(cell_value))
        return abs(cv - float(value)) <= max(1e-6, abs(float(value)) * 1e-6)
    if hasattr(cell_value, "isoformat"):
        return cell_value.isoformat()[:10] == str(value)[:10]
    if isinstance(cell_value, (int, float)) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
        return _excel_serial_date(cell_value) == str(value)
    return _value_in_text(value, str(cell_value))


def ground(doc: LoadedDocument, value: Any, ev: Optional[Evidence]) -> Grounding:
    if value is None:
        return Grounding(method="absent")
    if ev is None:
        return Grounding(method="ungrounded", note="Claude gave no evidence for this value")

    in_quote = _value_in_text(value, ev.source_text)
    transliterated = False
    if not in_quote and isinstance(value, str) and has_indic_script(ev.source_text) and not has_indic_script(value):
        # 'Gobind Steel' from 'ਗੋਬਿੰਦ ਸਟੀਲ': a transliteration cannot be checked character by character.
        in_quote, transliterated = True, True
    pages = {p.number: p for p in doc.pages}
    stated = pages.get(ev.page)

    # Spreadsheets: the cell is the evidence.
    if doc.pages[0].kind == "sheet":
        ref = ev.cell or ""
        sheet_cells = {k: v for p in doc.pages for k, v in p.cells.items()}
        if ref not in sheet_cells and stated is not None and "!" not in ref and ref:
            ref = f"{stated.sheet_name}!{ref}"
        if ref in sheet_cells and _cell_matches(sheet_cells[ref], value):
            page_no = next(p.number for p in doc.pages if ref in p.cells)
            return Grounding(method="cell", page=page_no, cell=ref, value_in_quote=in_quote, transliterated=transliterated)
        return Grounding(method="ungrounded", page=ev.page, cell=ev.cell or None, value_in_quote=in_quote, transliterated=transliterated,
                         note=f"Cell {ev.cell!r} not found or does not hold {value!r}")

    # Text-layer PDFs: search the stated page first, then the rest.
    order = ([stated] if stated else []) + [p for p in doc.pages if p is not stated]
    hint = _model_box(stated, ev) if stated else None
    for page in order:
        if not page.has_text_layer:
            continue
        box = _find_quote(page, ev.source_text)
        if box is not None:
            note = None if page is stated else f"Quote found on page {page.number}, not page {ev.page}"
            return Grounding(method="exact_quote", page=page.number, box=box, value_in_quote=in_quote, transliterated=transliterated, note=note)
    if stated is not None and stated.has_text_layer and isinstance(value, (int, float)):
        box = _find_number(stated, float(value), hint)
        if box is not None:
            return Grounding(method="value_only", page=stated.number, box=box, value_in_quote=in_quote, transliterated=transliterated,
                             note="Quote not found verbatim; matched the number alone")

    # Scans and photos: Claude's own box.
    if stated is not None and not stated.has_text_layer and hint is not None:
        return Grounding(method="model_box", page=stated.number, box=hint, value_in_quote=in_quote, transliterated=transliterated)

    return Grounding(method="ungrounded", page=ev.page, box=hint, value_in_quote=in_quote, transliterated=transliterated,
                     note="Quote not found on the page")
