"""A month's (or a year's) paperwork at once: extract every file, then look for what is missing.

Single documents can be read perfectly and the emissions report still be wrong
because a bill never got uploaded. ``extract_batch`` runs the extractor over a
set of files and returns a ``BatchReport`` listing the gaps a verifier would
find: months without an electricity bill, production without fuel, fuel
without a calorific value, precursors without a supplier emission value,
records that belong to no known plant, weighbridge slips that disagree with
invoices, and documents that still need a person. It flags; it never fills in.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Literal, Optional, Sequence

from pydantic import BaseModel, Field

from .documents import DocType
from .pipeline import EvidenceDocument, Extractor
from .records import ActivityRecord, AnyRecord, ElectricityRecord, GoodOutput, PrecursorInput, WeighmentRecord


class Installation(BaseModel):
    """How to recognise one plant on its paperwork."""

    installation_id: str
    name: str
    electricity_consumer_numbers: list[str] = Field(default_factory=list)
    address_keywords: list[str] = Field(default_factory=list, description="e.g. 'Focal Point Phase VIII', 'Unit-II'")
    plant_name_keywords: list[str] = Field(default_factory=list)


class Gap(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    message: str
    period: Optional[str] = None
    installation_id: Optional[str] = None
    documents: list[str] = Field(default_factory=list)


class BatchReport(BaseModel):
    documents: list[EvidenceDocument]
    gaps: list[Gap]
    period_from: Optional[str] = None
    period_to: Optional[str] = None

    @property
    def records(self) -> list[AnyRecord]:
        return [r for d in self.documents for r in d.records]

    def summary(self) -> str:
        by_status: dict[str, int] = defaultdict(int)
        for d in self.documents:
            by_status[d.status] += 1
        lines = [f"{len(self.documents)} documents: " + ", ".join(f"{n} {s}" for s, n in sorted(by_status.items()))]
        for g in self.gaps:
            lines.append(f"[{g.severity}] {g.code}: {g.message}")
        return "\n".join(lines)


def _norm(s: Optional[str]) -> str:
    return re.sub(r"[^0-9a-z]", "", (s or "").lower())


def _months(first: str, last: str) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def assign_installations(records: Iterable[AnyRecord], installations: Sequence[Installation]) -> None:
    """Set installation_id on each record whose consumer number, ship-to address or plant name is known."""
    for rec in records:
        for inst in installations:
            if isinstance(rec, ElectricityRecord):
                hit = _norm(rec.consumer_number) in {_norm(c) for c in inst.electricity_consumer_numbers}
            elif isinstance(rec, (ActivityRecord, PrecursorInput)):
                hay = (rec.ship_to_address or "").lower()
                hit = any(k.lower() in hay for k in inst.address_keywords)
            elif isinstance(rec, GoodOutput):
                hay = (rec.plant_name or "").lower()
                hit = any(k.lower() in hay for k in inst.plant_name_keywords)
            else:
                hit = False
            if hit:
                rec.installation_id = inst.installation_id
                break
        # One plant only: everything without a contrary sign belongs to it.
        if rec.installation_id is None and len(installations) == 1 and not (
                isinstance(rec, (ActivityRecord, PrecursorInput)) and rec.ship_to_address):
            rec.installation_id = installations[0].installation_id


def find_gaps(docs: list[EvidenceDocument], installations: Sequence[Installation] = (),
              period: Optional[tuple[str, str]] = None) -> tuple[list[Gap], Optional[str], Optional[str]]:
    gaps: list[Gap] = []
    recs = [(d, r) for d in docs if d.status != "duplicate" for r in d.records]
    months = sorted({r.period for _, r in recs if getattr(r, "period", None)})
    first, last = period if period else ((months[0], months[-1]) if months else (None, None))
    span = _months(first, last) if first and last else []

    # Documents that still need a person.
    for d in docs:
        if d.status in ("needs_review", "failed", "unsupported"):
            gaps.append(Gap(code=f"document_{d.status}", severity="warning" if d.status == "needs_review" else "error",
                            message=f"{d.file_name}: {d.review_reasons[0] if d.review_reasons else d.status}",
                            documents=[d.document_id]))

    # Electricity: every consumer number needs every month of the period.
    elec = [(d, r) for d, r in recs if isinstance(r, ElectricityRecord) and r.source == "grid"]
    by_consumer: dict[str, set[str]] = defaultdict(set)
    for _, r in elec:
        if r.consumer_number and r.period:
            by_consumer[r.consumer_number].add(r.period)
    for consumer, have in sorted(by_consumer.items()):
        missing = [m for m in span if m not in have]
        if missing:
            gaps.append(Gap(code="electricity_bill_missing", severity="error",
                            message=f"No electricity bill for consumer {consumer} covering {', '.join(missing)}",
                            period=missing[0]))
    for inst in installations:
        for c in inst.electricity_consumer_numbers:
            if _norm(c) not in {_norm(k) for k in by_consumer}:
                gaps.append(Gap(code="electricity_bill_missing", severity="error", installation_id=inst.installation_id,
                                message=f"No electricity bill at all for {inst.name} consumer {c}"))

    # Production needs energy behind it.
    prod_months = {r.period for _, r in recs if isinstance(r, GoodOutput) and r.period}
    elec_months = {r.period for _, r in elec}
    fuel_months = {r.period for _, r in recs if isinstance(r, ActivityRecord) and r.period}
    for m in sorted(prod_months - elec_months):
        gaps.append(Gap(code="production_without_electricity", severity="error", period=m,
                        message=f"Production is logged for {m} but no electricity bill covers it"))
    for m in sorted(prod_months - fuel_months):
        gaps.append(Gap(code="production_without_fuel", severity="warning", period=m,
                        message=f"Production is logged for {m} but no fuel invoice is dated in it; "
                                "upload the invoices or a stock statement showing fuel drawn from stock"))

    # Values the calculation needs that paperwork rarely carries.
    no_ncv = [(d, r) for d, r in recs if isinstance(r, ActivityRecord) and r.ncv is None and r.quantity > 0]
    if no_ncv:
        streams = sorted({r.source_stream for _, r in no_ncv})
        gaps.append(Gap(code="ncv_missing", severity="warning",
                        message=f"{len(no_ncv)} fuel purchase(s) ({', '.join(streams)}) carry no net calorific value: "
                                "ask suppliers for lab reports, or default values will be used",
                        documents=sorted({d.document_id for d, _ in no_ncv})))
    pending = [(d, r) for d, r in recs if isinstance(r, PrecursorInput) and r.value_type == "pending" and r.quantity_t > 0]
    if pending:
        suppliers = sorted({r.supplier_name or r.supplier_gstin or "unknown" for _, r in pending})
        tonnes = sum(r.quantity_t for _, r in pending)
        gaps.append(Gap(code="see_pending", severity="warning",
                        message=f"{tonnes:,.1f} t of precursors from {len(suppliers)} supplier(s) ({'; '.join(suppliers)}) "
                                "have no specific embedded emissions yet: send them the supplier template",
                        documents=sorted({d.document_id for d, _ in pending})))

    # Plants.
    if installations:
        unassigned = [(d, r) for d, r in recs if r.installation_id is None and not isinstance(r, WeighmentRecord)]
        if unassigned:
            gaps.append(Gap(code="installation_unassigned", severity="error",
                            message=f"{len(unassigned)} record(s) match no known plant (consumer number, ship-to address "
                                    "or plant name); assign them by hand",
                            documents=sorted({d.document_id for d, _ in unassigned})))
    else:
        consumers = set(by_consumer)
        ship_tos = {_norm(r.ship_to_address) for _, r in recs
                    if isinstance(r, (ActivityRecord, PrecursorInput)) and r.ship_to_address}
        if len(consumers) > 1 or len(ship_tos) > 1:
            gaps.append(Gap(code="several_plants", severity="warning",
                            message=f"The paperwork names {len(consumers)} electricity connection(s) and "
                                    f"{len(ship_tos)} delivery address(es): if these are separate plants, set up "
                                    "the installation map so each record is reported against the right one"))

    gaps += reconcile_weighments(recs)
    return gaps, first, last


def reconcile_weighments(recs: list[tuple[EvidenceDocument, AnyRecord]], days: int = 2,
                         tolerance: float = 0.01) -> list[Gap]:
    """Match each weighbridge slip to an invoice by vehicle number and date, and compare tonnes."""
    gaps = []
    invoices = [(d, r) for d, r in recs if isinstance(r, (ActivityRecord, PrecursorInput)) and r.vehicle_number
                and not r.reference_invoice_number]
    for d, w in recs:
        if not isinstance(w, WeighmentRecord) or not w.vehicle_number or not w.date:
            continue
        wd = date.fromisoformat(w.date)
        matches = []
        for di, r in invoices:
            if _norm(r.vehicle_number) != _norm(w.vehicle_number) or not r.invoice_date:
                continue
            if abs(date.fromisoformat(r.invoice_date) - wd) <= timedelta(days=days):
                matches.append((di, r))
        if not matches:
            gaps.append(Gap(code="weighment_unmatched", severity="info", period=w.period,
                            message=f"Weighbridge slip {w.slip_number or ''} ({w.vehicle_number}, {w.date}, "
                                    f"{w.net_t:.3f} t) matches no invoice", documents=[d.document_id]))
            continue
        # Credit and debit notes against the matched invoices (weight shortages) count too.
        numbers = {_norm(r.invoice_number) for _, r in matches if r.invoice_number}
        matches += [(dn, n) for dn, n in recs if isinstance(n, (ActivityRecord, PrecursorInput))
                    and n.reference_invoice_number and _norm(n.reference_invoice_number) in numbers]
        invoiced = sum(r.quantity if isinstance(r, ActivityRecord) else r.quantity_t for _, r in matches)
        if abs(invoiced - w.net_t) > tolerance * max(invoiced, w.net_t):
            gaps.append(Gap(code="weighment_mismatch", severity="warning", period=w.period,
                            message=f"Vehicle {w.vehicle_number} on {w.date}: weighbridge net {w.net_t:.3f} t, "
                                    f"invoiced {invoiced:.3f} t ({(w.net_t - invoiced) / invoiced:+.1%}); "
                                    "CBAM uses what was received, so check for a shortage credit note",
                            documents=[d.document_id] + [di.document_id for di, _ in matches]))
    return gaps


def extract_batch(extractor: Extractor, items: Sequence[str | Path | Sequence[str | Path]],
                  installations: Sequence[Installation] = (), period: Optional[tuple[str, str]] = None,
                  doc_type: Optional[DocType | str] = None) -> BatchReport:
    """Extract every item (a path, or a list of paths for a document in several photos) and find the gaps."""
    docs = []
    for item in items:
        paths = list(item) if isinstance(item, (list, tuple)) else item
        docs.append(extractor.extract(paths, doc_type=doc_type))
    assign_installations([r for d in docs for r in d.records], installations)
    gaps, first, last = find_gaps(docs, installations, period)
    return BatchReport(documents=docs, gaps=gaps, period_from=first, period_to=last)
