"""The extraction pipeline: load, classify, extract, ground, validate, normalise.

``Extractor.extract(path)`` returns an ``EvidenceDocument``: the dossier's
evidence record, holding the file hash, every field with its page, box and
confidence, the checks that failed, and the CBAM activity records built from
the document. Anything a verifier would question is marked ``needs_review``.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from . import __version__
from .documents import CHUNKABLE, REQUIRED_FIELDS, Classification, DocType
from .fields import Legibility
from .grounding import ground
from .llm import Backend, CallInfo, ClaudeBackend, ExtractionError
from .loaders import LoadedDocument, load_documents, split_for_extraction
from .records import AnyRecord, FieldResult, build_records
from .validation import Issue, validate, walk_fields

GROUNDING_WEIGHT = {
    "exact_quote": 1.0,
    "cell": 1.0,
    "value_only": 0.9,
    "model_box": 0.85,  # scans: nothing independent to check the box against
    "ungrounded": 0.5,
    "absent": 1.0,
}
LEGIBILITY_WEIGHT = {
    Legibility.printed: 1.0,
    Legibility.faint_or_blurred: 0.9,
    Legibility.handwritten: 0.9,
    Legibility.ditto: 0.85,
    Legibility.stamped_over: 0.8,
    Legibility.corrected: 0.6,  # an overwritten figure always gets a human look
}
TRANSLITERATION_WEIGHT = 0.95  # Hindi / Punjabi text rendered in English cannot be checked letter by letter
POOR_PHOTO_WEIGHT = 0.85  # page flagged blurred, dark or low contrast
DEFAULT_REVIEW_THRESHOLD = 0.8


class ClassificationInfo(BaseModel):
    doc_type: DocType
    confidence: float
    language: Optional[str] = None
    reason: Optional[str] = None
    printed_page_total: Optional[int] = None
    source: Literal["model", "user"]


class EvidenceDocument(BaseModel):
    document_id: str
    file_name: str
    sha256: str
    mime_type: str
    page_count: int
    file_names: list[str] = Field(default_factory=list)
    classification: Optional[ClassificationInfo] = None
    status: Literal["auto_accepted", "needs_review", "duplicate", "unsupported", "failed"]
    review_reasons: list[str] = Field(default_factory=list)
    fields: list[FieldResult] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    records: list[AnyRecord] = Field(default_factory=list)
    extraction: Optional[dict[str, Any]] = None
    duplicate_of: Optional[str] = None
    error: Optional[str] = None
    model_calls: list[dict[str, Any]] = Field(default_factory=list)
    input_warnings: list[str] = Field(default_factory=list)
    review_threshold: float
    extractor_version: str = __version__
    extracted_at: str
    reviewer: Optional[str] = None

    @property
    def fields_needing_review(self) -> list[FieldResult]:
        return [f for f in self.fields if f.needs_review]


class DuplicateIndex:
    """Spots re-uploads: same file bytes, or same invoice / bill under another file."""

    def __init__(self) -> None:
        self._by_hash: dict[str, str] = {}
        self._by_key: dict[tuple, str] = {}

    def check_file(self, sha256: str) -> Optional[str]:
        return self._by_hash.get(sha256)

    @staticmethod
    def business_key(doc_type: DocType, extraction: BaseModel) -> Optional[tuple]:
        def norm(s: Optional[str]) -> str:
            return re.sub(r"[^0-9a-z]", "", (s or "").lower())

        if doc_type in (DocType.fuel_invoice, DocType.precursor_invoice):
            p = extraction.parties
            party = norm(p.supplier_gstin.value) or norm(p.supplier_name.value)
            number = norm(p.invoice_number.value)
            return (doc_type.value, party, number) if party and number else None
        if doc_type == DocType.weighbridge_slip:
            slip, veh = norm(extraction.slip_number.value), norm(extraction.vehicle_number.value)
            return (doc_type.value, slip, veh, extraction.slip_date.value) if slip and veh else None
        if doc_type == DocType.electricity_bill:
            consumer, end = norm(extraction.consumer_number.value), extraction.billing_period_end.value
            return (doc_type.value, consumer, end) if consumer and end else None
        return None

    def check_key(self, key: Optional[tuple]) -> Optional[str]:
        return self._by_key.get(key) if key else None

    def add(self, sha256: str, key: Optional[tuple], document_id: str) -> None:
        self._by_hash.setdefault(sha256, document_id)
        if key:
            self._by_key.setdefault(key, document_id)


class Extractor:
    def __init__(
        self,
        backend: Optional[Backend] = None,
        review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
        min_classification_confidence: float = 0.7,
        duplicates: Optional[DuplicateIndex] = None,
    ):
        self.backend = backend or ClaudeBackend()
        self.review_threshold = review_threshold
        self.min_classification_confidence = min_classification_confidence
        self.duplicates = duplicates if duplicates is not None else DuplicateIndex()

    # ------------------------------------------------------------------ public

    def extract(self, path: str | Path | list[str | Path], doc_type: Optional[DocType | str] = None) -> EvidenceDocument:
        """Extract one document. Pass a list of paths for one document photographed in several pictures."""
        doc = load_documents(path if isinstance(path, (list, tuple)) else [path])
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result = EvidenceDocument(
            document_id=doc.document_id,
            file_name=doc.name,
            file_names=doc.file_names,
            sha256=doc.sha256,
            mime_type=doc.mime_type,
            page_count=len(doc.pages),
            status="failed",
            review_threshold=self.review_threshold,
            extracted_at=now,
        )
        dup = self.duplicates.check_file(doc.sha256)
        if dup:
            result.status, result.duplicate_of = "duplicate", dup
            result.review_reasons.append(f"Same file already extracted as {dup}")
            return result

        calls: list[CallInfo] = []
        try:
            classification = self._classify(doc, doc_type, calls)
            result.classification = classification
            if classification.doc_type == DocType.unknown:
                result.status = "unsupported"
                result.review_reasons.append(f"Not a supported document type: {classification.reason}")
                return result
            extraction = self._extract(doc, classification.doc_type, calls)
        except ExtractionError as exc:
            result.error = str(exc)
            result.review_reasons.append(str(exc))
            return result
        finally:
            result.model_calls = [c.__dict__ for c in calls]

        self._finish(result, doc, classification, extraction)
        return result

    # ------------------------------------------------------------------ steps

    def _classify(self, doc: LoadedDocument, doc_type, calls: list[CallInfo]) -> ClassificationInfo:
        if doc_type is not None:
            return ClassificationInfo(doc_type=DocType(doc_type), confidence=1.0, source="user")
        c, info = self.backend.classify(doc)
        calls.append(info)
        return ClassificationInfo(doc_type=c.doc_type, confidence=c.confidence, language=c.language,
                                  reason=c.reason, printed_page_total=c.printed_page_total or None, source="model")

    def _extract(self, doc: LoadedDocument, doc_type: DocType, calls: list[CallInfo]) -> BaseModel:
        """One call for ordinary documents; one call per chunk for long registers, entries concatenated."""
        chunks = split_for_extraction(doc) if doc_type in CHUNKABLE else [doc]
        merged: Optional[BaseModel] = None
        list_name = CHUNKABLE.get(doc_type)
        for chunk in chunks:
            part, info = self.backend.extract(chunk, doc_type)
            calls.append(info)
            if merged is None:
                merged = part
                continue
            getattr(merged, list_name).extend(getattr(part, list_name))
            # Header fields (plant, company, period) come from the first chunk that has them.
            for name in type(part).model_fields:
                if name == list_name:
                    continue
                mine, theirs = getattr(merged, name), getattr(part, name)
                if getattr(mine, "value", 0) is None and getattr(theirs, "value", None) is not None:
                    setattr(merged, name, theirs)
        return merged

    def _finish(self, result: EvidenceDocument, doc: LoadedDocument, cls: ClassificationInfo,
                extraction: BaseModel) -> None:
        doc_type = cls.doc_type
        issues = validate(doc_type, extraction)
        error_fields = {f for i in issues if i.severity == "error" for f in i.fields}
        warn_fields = {f for i in issues if i.severity == "warning" for f in i.fields}
        required = set(REQUIRED_FIELDS.get(doc_type, []))

        leaves = list(walk_fields(extraction))
        groundings = {path: ground(doc, f.value, f.evidence if f.value is not None else None) for path, f in leaves}
        # A text layer that matches almost nothing Claude read from the image is not the page's real text
        # (legacy Hindi fonts, scanner OCR): ground that page like a photo instead.
        by_page: dict[int, list[str]] = {}
        for path, f in leaves:
            if f.value is not None and f.evidence.page:
                by_page.setdefault(f.evidence.page, []).append(path)
        for page in doc.pages:
            paths = by_page.get(page.number, [])
            if page.kind == "sheet" or not page.has_text_layer or len(paths) < 4:
                continue
            missed = sum(groundings[p].method == "ungrounded" for p in paths)
            if missed / len(paths) > 0.5:
                page.words, page.text_layer_ok = [], False
                page.warnings.append(f"page {page.number}: text layer does not match the image ({missed} of "
                                     f"{len(paths)} values not found in it); used the image only")
                for p in paths:
                    f = dict(leaves)[p]
                    groundings[p] = ground(doc, f.value, f.evidence)
        poor_pages = {p.number for p in doc.pages if p.warnings and p.kind != "sheet"
                      and any(k in w for w in p.warnings for k in ("blurred", "too dark", "faded"))}

        fields: dict[str, FieldResult] = {}
        for path, f in leaves:
            g = groundings[path]
            model_conf = max(0.0, min(1.0, float(f.confidence)))
            notes: list[str] = []
            conf = model_conf * GROUNDING_WEIGHT[g.method]
            if f.value is not None:
                conf *= LEGIBILITY_WEIGHT[f.legibility]
                if f.legibility != Legibility.printed:
                    notes.append(f"Read from {f.legibility.value.replace('_', ' ')} text")
                if g.page in poor_pages:
                    conf *= POOR_PHOTO_WEIGHT
                    notes.append("Page photo is of poor quality")
                if g.transliterated:
                    conf *= TRANSLITERATION_WEIGHT
                    notes.append("Transliterated from Hindi / Punjabi; check the spelling")
            if g.method == "ungrounded":
                notes.append(g.note or "Value could not be located on the page")
            if not g.value_in_quote:
                conf *= 0.6
                notes.append("Value does not appear in the quoted source text")
            if path in error_fields:
                conf *= 0.5
                notes += [i.message for i in issues if path in i.fields and i.severity == "error"]
            elif path in warn_fields:
                conf *= 0.85
                notes += [i.message for i in issues if path in i.fields and i.severity == "warning"]

            if f.value is None:
                needs_review = path in required
                if needs_review:
                    notes.append("Required field is missing")
                conf = 0.0 if needs_review else model_conf
            else:
                needs_review = (conf < self.review_threshold or path in error_fields
                                or f.legibility == Legibility.corrected)

            ev = f.evidence if f.value is not None else None
            fields[path] = FieldResult(
                path=path,
                value=f.value,
                unit=getattr(f, "unit", None),
                legibility=f.legibility.value if f.value is not None else None,
                source_text=ev.source_text if ev else None,
                page=g.page,
                box=g.box,
                cell=g.cell,
                grounding=g.method,
                grounding_note=g.note,
                model_confidence=round(model_conf, 3),
                confidence=round(conf, 3),
                issues=notes,
                needs_review=needs_review,
            )

        result.fields = list(fields.values())
        result.issues = issues
        result.extraction = extraction.model_dump(mode="json")
        result.records = build_records(doc_type, extraction, doc.document_id, fields)

        reasons = []
        result.input_warnings = doc.warnings
        reasons += [f"Input: {w}" for w in doc.warnings]
        if cls.printed_page_total and cls.printed_page_total > len(doc.pages):
            reasons.append(f"Document says it has {cls.printed_page_total} pages but {len(doc.pages)} were "
                           "uploaded; upload the missing pages")
        if cls.source == "model" and cls.confidence < self.min_classification_confidence:
            reasons.append(f"Document type {doc_type.value} guessed with confidence {cls.confidence:.2f}")
        reasons += [f"{i.code}: {i.message}" for i in issues if i.severity == "error"]
        flagged = [f.path for f in result.fields if f.needs_review]
        if flagged:
            reasons.append(f"{len(flagged)} field(s) below confidence {self.review_threshold} or failing checks: "
                           + ", ".join(flagged[:10]) + (" ..." if len(flagged) > 10 else ""))
        if not result.records:
            reasons.append("No activity data could be built from this document")

        key = DuplicateIndex.business_key(doc_type, extraction)
        dup = self.duplicates.check_key(key)
        if dup:
            result.duplicate_of = dup
            result.status = "duplicate"
            reasons.insert(0, f"Same invoice or bill already extracted as {dup}")
        else:
            result.status = "needs_review" if reasons else "auto_accepted"
        result.review_reasons = reasons
        self.duplicates.add(doc.sha256, key, doc.document_id)
