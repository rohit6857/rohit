"""Run the document extractor on an uploaded file and store its data points.

Backends, chosen by ``CBAM_EXTRACTOR``:

* ``claude`` (default when ANTHROPIC_API_KEY is set): the real extractor, Claude reads the document.
* ``replay:<folder>``: replays recorded model outputs (``<file stem>.json``) from a folder, e.g. the
  extractor's ``samples/model_outputs``. For demos and tests without an API key.
* ``off``: no extraction; documents are stored and values are typed in on the data page.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from ..ingest import data_points_from_document
from .db import DataPoint, Document, Store, audit

_PREFIX_TYPES = [
    ("electricity", "electricity_bill"), ("coal", "fuel_invoice"), ("furnace", "fuel_invoice"), ("coke", "fuel_invoice"),
    ("lpg", "fuel_invoice"), ("billet", "precursor_invoice"), ("scrap", "precursor_invoice"),
    ("production", "production_log"), ("tally", "sales_register"), ("sales", "sales_register"),
    ("weighbridge", "weighbridge_slip"),
]


class ReplayBackend:
    """Replays recorded ideal extractions by file stem (no API call)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def _type(self, name: str):
        from cbam_extractor.documents import DocType
        low = name.split("__", 1)[-1].lower()
        for prefix, t in _PREFIX_TYPES:
            if low.startswith(prefix):
                return DocType(t)
        return DocType.unknown

    def classify(self, doc):
        from cbam_extractor.documents import Classification
        from cbam_extractor.llm import CallInfo
        c = Classification(doc_type=self._type(doc.path.name), confidence=0.97, language="en", reason="replayed",
                           printed_page_total=0)
        return c, CallInfo("classify", "replay", "replay", "end_turn")

    def extract(self, doc, doc_type):
        from cbam_extractor.documents import SCHEMA_BY_TYPE
        from cbam_extractor.llm import CallInfo
        stem = doc.path.stem.split("__", 1)[-1]
        data = json.loads((self.folder / f"{stem}.json").read_text())
        model = SCHEMA_BY_TYPE[doc_type].model_validate(copy.deepcopy(data))
        return model, CallInfo(f"extract:{doc_type.value}", "replay", "replay", "end_turn", 0, 0)


def extractor_mode() -> str:
    mode = os.environ.get("CBAM_EXTRACTOR")
    if mode:
        return mode
    return "claude" if os.environ.get("ANTHROPIC_API_KEY") else "off"


def make_extractor():
    mode = extractor_mode()
    if mode == "off":
        return None
    try:
        from cbam_extractor import Extractor
    except ImportError:  # extractor not installed
        return None
    if mode.startswith("replay:"):
        return Extractor(backend=ReplayBackend(Path(mode.split(":", 1)[1])))
    return Extractor()


def run_extraction(store: Store, document_id: int, extractor=None) -> None:
    """Extract one stored document and replace its data points. Safe to run in a background task."""
    with store.session() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            return
        ext = extractor or make_extractor()
        if ext is None:
            doc.status = "manual"
            doc.error = "Automatic reading is off. Type the values from this document on the data page."
            db.commit()
            return
        doc.status = "extracting"
        db.commit()
        try:
            path = Path(doc.stored_path)
            res = ext.extract(path if path.is_absolute() else store.storage / path)
            dump = res.model_dump(mode="json")
            dump["file_name"] = doc.file_name
        except Exception as e:  # noqa: BLE001 - shown to the user, never swallowed silently
            doc.status = "failed"
            doc.error = f"{type(e).__name__}: {e}"
            db.commit()
            return
        _store_result(db, doc, dump)
        db.commit()


def _store_result(db: Session, doc: Document, dump: dict) -> None:
    doc.extraction = dump
    doc.doc_type = ((dump.get("classification") or {}).get("doc_type")) or ""
    doc.review_reasons = dump.get("review_reasons") or []
    doc.error = dump.get("error") or ""
    status = dump.get("status")
    doc.status = {"auto_accepted": "accepted", "needs_review": "needs_review", "duplicate": "duplicate",
                  "unsupported": "unsupported", "failed": "failed"}.get(status, "needs_review")
    for old in db.query(DataPoint).filter(DataPoint.document_id == doc.id).all():
        db.delete(old)
    for dp in data_points_from_document(dump):
        db.add(DataPoint(
            factory_id=doc.factory_id, year=doc.year, category=dp["category"], kind=dp["kind"], name=dp["name"],
            label=dp.get("label") or "", period=dp.get("period"), value=float(dp["value"]), unit=dp["unit"],
            basis="document", document_id=doc.id, document_title=doc.file_name, sha256=doc.sha256,
            field=dp.get("field") or "", page=dp.get("page"), cell=dp.get("cell") or "", quote=dp.get("quote") or "",
            confidence=dp.get("confidence"), needs_review=bool(dp.get("needs_review")), note=dp.get("note") or "",
            extra=dp.get("extra") or {}))
    audit(db, doc.factory_id, None, "extracted", "document", doc.id, after={"status": doc.status})


def store_extraction_json(db: Session, doc: Document, dump: dict) -> None:
    """Attach an already-made extraction (e.g. from the CLI) to a document."""
    _store_result(db, doc, dump)
