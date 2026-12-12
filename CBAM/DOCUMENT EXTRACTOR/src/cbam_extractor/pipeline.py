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
from .documents import REQUIRED_FIELDS, Classification, DocType
from .grounding import ground
from .llm import Backend, CallInfo, ClaudeBackend, ExtractionError
from .loaders import LoadedDocument, load_document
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
DEFAULT_REVIEW_THRESHOLD = 0.8


class ClassificationInfo(BaseModel):
    doc_type: DocType
    confidence: float
    language: Optional[str] = None
    reason: Optional[str] = None
    source: Literal["model", "user"]


class EvidenceDocument(BaseModel):
    document_id: str
    file_name: str
    sha256: str
    mime_type: str
    page_count: int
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

    def extract(self, path: str | Path, doc_type: Optional[DocType | str] = None) -> EvidenceDocument:
        doc = load_document(path)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result = EvidenceDocument(
            document_id=doc.document_id,
            file_name=doc.path.name,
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
            extraction, info = self.backend.extract(doc, classification.doc_type)
            calls.append(info)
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
                                  reason=c.reason, source="model")

    def _finish(self, result: EvidenceDocument, doc: LoadedDocument, cls: ClassificationInfo,
                extraction: BaseModel) -> None:
        doc_type = cls.doc_type
        issues = validate(doc_type, extraction)
        error_fields = {f for i in issues if i.severity == "error" for f in i.fields}
        warn_fields = {f for i in issues if i.severity == "warning" for f in i.fields}
        required = set(REQUIRED_FIELDS.get(doc_type, []))

        fields: dict[str, FieldResult] = {}
        for path, f in walk_fields(extraction):
            g = ground(doc, f.value, f.evidence if f.value is not None else None)
            model_conf = max(0.0, min(1.0, float(f.confidence)))
            notes: list[str] = []
            conf = model_conf * GROUNDING_WEIGHT[g.method]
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
                needs_review = conf < self.review_threshold or path in error_fields

            ev = f.evidence if f.value is not None else None
            fields[path] = FieldResult(
                path=path,
                value=f.value,
                unit=getattr(f, "unit", None),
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
