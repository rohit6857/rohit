"""Map extracted documents onto the CBAM data model from the dossier.

Each record keeps references to the exact fields (and so pages and boxes) it
was built from, takes the lowest confidence of those fields, and is marked
``needs_review`` if any of them is.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

from .documents import (
    DocType,
    DocumentKind,
    ElectricityBill,
    FuelInvoice,
    LineKind,
    NoteReason,
    PrecursorInvoice,
    ProductionLog,
    SalesRegister,
    WeighbridgeSlip,
)
from .grounding import NormBox
from .units import normalise
from .validation import is_cbam_steel, parse_date

DataQuality = Literal["ok", "needs_review"]


class FieldRef(BaseModel):
    document_id: str
    field: str
    page: Optional[int] = None
    box: Optional[NormBox] = None
    cell: Optional[str] = None
    source_text: Optional[str] = None


class FieldResult(BaseModel):
    """One extracted value with its provenance and review status."""

    path: str
    value: Union[float, str, None]
    unit: Optional[str] = None
    legibility: Optional[str] = None
    source_text: Optional[str] = None
    page: Optional[int] = None
    box: Optional[NormBox] = None
    cell: Optional[str] = None
    grounding: str
    grounding_note: Optional[str] = None
    model_confidence: float
    confidence: float
    issues: list[str] = Field(default_factory=list)
    needs_review: bool

    def ref(self, document_id: str) -> FieldRef:
        return FieldRef(document_id=document_id, field=self.path, page=self.page, box=self.box,
                        cell=self.cell, source_text=self.source_text)


class _Record(BaseModel):
    record_id: str
    evidence: list[FieldRef]
    confidence: float
    data_quality: DataQuality
    installation_id: Optional[str] = None  # set by the batch step from the installation map
    notes: list[str] = Field(default_factory=list)


class ElectricityRecord(_Record):
    record_type: Literal["electricity"] = "electricity"
    period: Optional[str] = Field(description="YYYY-MM the bill mostly covers")
    period_start: Optional[str]
    period_end: Optional[str]
    source: Literal["grid", "open_access", "captive"]
    quantity_mwh: float
    consumer_number: Optional[str]
    allocation: Literal["whole_bill", "pro_rata_days"] = "whole_bill"
    allocated_share: float = 1.0  # share of the bill's units in this record's month
    estimated_from_kvah: bool = False
    factor_choice: Optional[str] = None  # set later by the calculation engine


class ActivityRecord(_Record):
    record_type: Literal["fuel"] = "fuel"
    source_stream: str
    description: Optional[str]
    period: Optional[str]
    quantity: float
    unit: str
    original_quantity: float
    original_unit: Optional[str]
    ncv: Optional[float] = None
    ncv_unit: Optional[str] = None
    carbon_content: Optional[float] = None
    supplier_name: Optional[str]
    supplier_gstin: Optional[str]
    invoice_number: Optional[str]
    document_kind: str = "tax_invoice"
    reference_invoice_number: Optional[str] = None  # credit / debit notes: the invoice they adjust
    ship_to_address: Optional[str] = None
    vehicle_number: Optional[str] = None
    invoice_date: Optional[str] = None


class PrecursorInput(_Record):
    record_type: Literal["precursor"] = "precursor"
    precursor_good: str
    description: Optional[str]
    grade: Optional[str]
    hsn_code: Optional[str]
    period: Optional[str]
    quantity_t: float
    supplier_name: Optional[str]
    supplier_gstin: Optional[str]
    supplier_installation_address: Optional[str]
    heat_numbers: list[str]
    mill_test_certificate_refs: list[str]
    invoice_number: Optional[str]
    document_kind: str = "tax_invoice"
    reference_invoice_number: Optional[str] = None  # credit / debit notes: the invoice they adjust
    ship_to_address: Optional[str] = None
    vehicle_number: Optional[str] = None
    invoice_date: Optional[str] = None
    see_value: Optional[float] = None
    value_type: Literal["actual-verified", "actual-unverified", "default", "pending"] = "pending"


class GoodOutput(_Record):
    record_type: Literal["output"] = "output"
    period: Optional[str]
    date: Optional[str]
    product_description: Optional[str]
    hsn_code: Optional[str]
    cn_code_suggestion: Optional[str] = Field(description="First 8 digits of HSN; the CN mapper must confirm it")
    tonnes: float
    input_material_t: Optional[float] = None
    furnace_hours: Optional[float] = None
    plant_name: Optional[str] = None
    cbam_good: Optional[bool] = None  # False for scrap (7204) and goods outside chapters 72-73


class GoodSale(_Record):
    record_type: Literal["sale"] = "sale"
    date: Optional[str]
    period: Optional[str]
    voucher_number: Optional[str]
    buyer_name: Optional[str]
    destination_country: Optional[str]
    is_eu: Optional[bool]
    hsn_code: Optional[str]
    product_description: Optional[str]
    tonnes: float
    value_inr: Optional[float]
    cbam_good: Optional[bool] = None


class WeighmentRecord(_Record):
    """A weighbridge slip: not activity data itself, but evidence to reconcile invoice quantities against."""

    record_type: Literal["weighment"] = "weighment"
    date: Optional[str]
    period: Optional[str]
    slip_number: Optional[str]
    vehicle_number: Optional[str]
    party_name: Optional[str]
    material: Optional[str]
    net_t: float


AnyRecord = Union[ElectricityRecord, ActivityRecord, PrecursorInput, GoodOutput, GoodSale, WeighmentRecord]

EU_COUNTRIES = {
    "austria", "belgium", "bulgaria", "croatia", "cyprus", "czechia", "czech republic", "denmark", "estonia",
    "finland", "france", "germany", "greece", "hungary", "ireland", "italy", "latvia", "lithuania",
    "luxembourg", "malta", "netherlands", "the netherlands", "poland", "portugal", "romania", "slovakia",
    "slovenia", "spain", "sweden",
}


# --------------------------------------------------------------------------- helpers


class _Ctx:
    def __init__(self, document_id: str, fields: dict[str, FieldResult]):
        self.document_id = document_id
        self.fields = fields

    def common(self, record_id: str, paths: list[str]) -> dict:
        used = [self.fields[p] for p in paths if p in self.fields and self.fields[p].value is not None]
        return dict(
            record_id=record_id,
            evidence=[f.ref(self.document_id) for f in used],
            confidence=round(min((f.confidence for f in used), default=0.0), 3),
            data_quality="needs_review" if (not used or any(f.needs_review for f in used)) else "ok",
        )


def _month(d: Optional[date]) -> Optional[str]:
    return d.strftime("%Y-%m") if d else None


def _majority_month(start: Optional[date], end: Optional[date]) -> Optional[str]:
    if not (start and end) or end < start:
        return _month(end or start)
    counts: dict[str, int] = {}
    d = start
    while d < end:
        counts[d.strftime("%Y-%m")] = counts.get(d.strftime("%Y-%m"), 0) + 1
        d += timedelta(days=1)
    return max(counts, key=counts.get) if counts else _month(end)


def _month_shares(start: date, end: date) -> dict[str, float]:
    """Share of the days from start (exclusive, the previous reading) to end (inclusive) in each month."""
    counts: dict[str, int] = {}
    d = start + timedelta(days=1)
    while d <= end:
        counts[d.strftime("%Y-%m")] = counts.get(d.strftime("%Y-%m"), 0) + 1
        d += timedelta(days=1)
    total = sum(counts.values())
    return {m: n / total for m, n in counts.items()}


# Bills longer than this are split across months by days; monthly bills go to the month with most days.
SPLIT_BILLS_LONGER_THAN_DAYS = 40


def _sign(kind: DocumentKind, reason: NoteReason) -> Optional[int]:
    """+1 / -1 for how a document moves quantities, None when it moves none."""
    if kind in (DocumentKind.tax_invoice, DocumentKind.bill_of_supply):
        return 1
    if kind in (DocumentKind.credit_note, DocumentKind.debit_note):
        if reason == NoteReason.rate_difference:
            return None
        return -1 if kind == DocumentKind.credit_note else 1
    return None  # proforma, delivery challan, other: the tax invoice carries the quantity


def _hsn8(code: Optional[str]) -> Optional[str]:
    digits = re.sub(r"\D", "", code or "")
    return digits[:8] if len(digits) >= 8 else None


# --------------------------------------------------------------------------- builders


def _electricity(b: ElectricityBill, ctx: _Ctx) -> list[AnyRecord]:
    start, end = parse_date(b.billing_period_start), parse_date(b.billing_period_end)
    base = dict(
        period=_majority_month(start, end),
        period_start=b.billing_period_start.value,
        period_end=b.billing_period_end.value,
        consumer_number=b.consumer_number.value,
    )
    period_paths = ["billing_period_start", "billing_period_end", "consumer_number"]
    split = None
    if start and end and (end - start).days > SPLIT_BILLS_LONGER_THAN_DAYS:
        split = _month_shares(start, end)
    out: list[AnyRecord] = []
    for source, path in (("grid", "units_consumed_kwh"), ("open_access", "open_access_units_kwh"),
                         ("captive", "captive_or_solar_units_kwh")):
        f = getattr(b, path)
        estimated = False
        paths = [path]
        if source == "grid" and f.value is None and b.units_consumed_kvah.value:
            # kVAh-billed connection with no kWh printed: kWh = kVAh x PF, an estimate a reviewer must accept.
            pf = b.average_power_factor.value
            if not pf:
                continue
            kwh = b.units_consumed_kvah.value * pf
            paths = ["units_consumed_kvah", "average_power_factor"]
            estimated = True
            conv = normalise(kwh, "kWh")
        else:
            if f.value is None or f.value == 0:
                continue
            conv = normalise(f.value, f.unit, default="kWh")
        common = ctx.common(f"{ctx.document_id}:elec:{source}", paths + period_paths)
        if conv is None or conv.unit != "MWh":
            # Unknown unit: assume kWh as DISCOM bills print, but force review.
            conv = normalise(f.value, "kWh")
            common["data_quality"] = "needs_review"
        if estimated:
            common["data_quality"] = "needs_review"
            common["notes"] = ["kWh estimated as kVAh x average power factor"]
        if not split:
            out.append(ElectricityRecord(**common, source=source, quantity_mwh=round(conv.value, 6),
                                         estimated_from_kvah=estimated, **base))
            continue
        for month, share in split.items():
            rec = dict(common, record_id=f"{common['record_id']}:{month}",
                       notes=common.get("notes", []) + [f"{share:.1%} of a {(end - start).days}-day bill, split by days"])
            out.append(ElectricityRecord(**rec, source=source, quantity_mwh=round(conv.value * share, 6),
                                         allocation="pro_rata_days", allocated_share=round(share, 6),
                                         estimated_from_kvah=estimated, **dict(base, period=month)))
    return out


def _fuel(inv: FuelInvoice, ctx: _Ctx) -> list[AnyRecord]:
    p = inv.parties
    period = _month(parse_date(p.invoice_date))
    sign = _sign(p.document_kind, p.note_reason)
    if sign is None:
        return []
    out: list[AnyRecord] = []
    for i, line in enumerate(inv.lines):
        q = line.quantity
        if q.value is None or line.line_kind != LineKind.goods:
            continue
        conv = normalise(q.value, q.unit)
        paths = [f"lines[{i}].quantity", f"lines[{i}].description", "parties.invoice_date", "parties.supplier_name"]
        common = ctx.common(f"{ctx.document_id}:fuel:{i}", paths)
        if conv is None:
            common["data_quality"] = "needs_review"
        common["notes"] = _note_notes(p)
        if p.note_reason == NoteReason.other:
            common["data_quality"] = "needs_review"
        ncv = inv.net_calorific_value
        out.append(ActivityRecord(
            **common,
            source_stream=line.fuel_type.value,
            description=line.description.value,
            period=period,
            quantity=sign * (round(conv.value, 6) if conv else q.value),
            unit=conv.unit if conv else (q.unit or "unknown"),
            original_quantity=sign * q.value,
            original_unit=q.unit,
            document_kind=p.document_kind.value,
            reference_invoice_number=p.reference_invoice_number.value,
            ship_to_address=p.ship_to_address.value,
            vehicle_number=p.vehicle_number.value,
            invoice_date=p.invoice_date.value,
            ncv=ncv.value,
            ncv_unit=ncv.unit,
            supplier_name=p.supplier_name.value,
            supplier_gstin=p.supplier_gstin.value,
            invoice_number=p.invoice_number.value,
        ))
    return out


def _note_notes(p) -> list[str]:
    if p.document_kind in (DocumentKind.credit_note, DocumentKind.debit_note):
        ref = p.reference_invoice_number.value or "an unnamed invoice"
        verb = "subtracts from" if p.document_kind == DocumentKind.credit_note else "adds to"
        return [f"{p.document_kind.value.replace('_', ' ').capitalize()} {verb} {ref}"]
    return []


def _precursor(inv: PrecursorInvoice, ctx: _Ctx) -> list[AnyRecord]:
    p = inv.parties
    period = _month(parse_date(p.invoice_date))
    sign = _sign(p.document_kind, p.note_reason)
    if sign is None:
        return []
    out: list[AnyRecord] = []
    for i, line in enumerate(inv.lines):
        q = line.quantity
        if q.value is None or line.line_kind != LineKind.goods:
            continue
        conv = normalise(q.value, q.unit)
        paths = [f"lines[{i}].quantity", f"lines[{i}].description", "parties.invoice_date",
                 "parties.supplier_name", "parties.supplier_gstin"]
        common = ctx.common(f"{ctx.document_id}:precursor:{i}", paths)
        if conv is None or conv.unit != "t":
            common["data_quality"] = "needs_review"
        common["notes"] = _note_notes(p)
        if p.note_reason == NoteReason.other:
            common["data_quality"] = "needs_review"
        out.append(PrecursorInput(
            **common,
            precursor_good=line.precursor_type.value,
            description=line.description.value,
            grade=line.grade.value,
            hsn_code=line.hsn_code.value,
            period=period,
            quantity_t=sign * (round(conv.value, 6) if conv and conv.unit == "t" else q.value),
            document_kind=p.document_kind.value,
            reference_invoice_number=p.reference_invoice_number.value,
            ship_to_address=p.ship_to_address.value,
            vehicle_number=p.vehicle_number.value,
            invoice_date=p.invoice_date.value,
            supplier_name=p.supplier_name.value,
            supplier_gstin=p.supplier_gstin.value,
            supplier_installation_address=p.supplier_address.value,
            heat_numbers=line.heat_numbers,
            mill_test_certificate_refs=inv.mill_test_certificate_refs,
            invoice_number=p.invoice_number.value,
        ))
    return out


def _production(log: ProductionLog, ctx: _Ctx) -> list[AnyRecord]:
    out: list[AnyRecord] = []
    for i, e in enumerate(log.entries):
        q = e.quantity_produced
        if q.value is None:
            continue
        conv = normalise(q.value, q.unit, default="t")
        inp = e.input_material_consumed
        inp_conv = normalise(inp.value, inp.unit, default="t") if inp.value is not None else None
        common = ctx.common(f"{ctx.document_id}:output:{i}",
                            [f"entries[{i}].quantity_produced", f"entries[{i}].date", f"entries[{i}].hsn_code"])
        if conv is None or conv.unit != "t":
            common["data_quality"] = "needs_review"
        out.append(GoodOutput(
            **common,
            period=_month(parse_date(e.date)),
            date=e.date.value,
            product_description=e.product_description.value,
            hsn_code=e.hsn_code.value,
            cn_code_suggestion=_hsn8(e.hsn_code.value),
            tonnes=round(conv.value, 6) if conv and conv.unit == "t" else q.value,
            input_material_t=round(inp_conv.value, 6) if inp_conv and inp_conv.unit == "t" else None,
            furnace_hours=e.furnace_hours.value,
            plant_name=log.plant_name.value,
            cbam_good=is_cbam_steel(e.hsn_code.value),
        ))
    return out


def _sales(reg: SalesRegister, ctx: _Ctx) -> list[AnyRecord]:
    out: list[AnyRecord] = []
    for i, e in enumerate(reg.entries):
        q = e.quantity
        if q.value is None:
            continue
        conv = normalise(q.value, q.unit, default="t")
        country = e.destination_country.value
        common = ctx.common(f"{ctx.document_id}:sale:{i}",
                            [f"entries[{i}].quantity", f"entries[{i}].voucher_date", f"entries[{i}].buyer_name"])
        if conv is None or conv.unit != "t":
            common["data_quality"] = "needs_review"
        out.append(GoodSale(
            **common,
            date=e.voucher_date.value,
            period=_month(parse_date(e.voucher_date)),
            voucher_number=e.voucher_number.value,
            buyer_name=e.buyer_name.value,
            destination_country=country,
            is_eu=(country.strip().lower() in EU_COUNTRIES) if country else None,
            hsn_code=e.hsn_code.value,
            product_description=e.product_description.value,
            tonnes=round(conv.value, 6) if conv and conv.unit == "t" else q.value,
            value_inr=e.value_inr.value,
            cbam_good=is_cbam_steel(e.hsn_code.value),
        ))
    return out


def _weighment(slip: WeighbridgeSlip, ctx: _Ctx) -> list[AnyRecord]:
    f = slip.net_weight
    if f.value is None:
        return []
    conv = normalise(f.value, f.unit, default="kg")
    common = ctx.common(f"{ctx.document_id}:weighment", ["net_weight", "slip_date", "vehicle_number"])
    if conv is None or conv.unit != "t":
        common["data_quality"] = "needs_review"
    return [WeighmentRecord(
        **common,
        date=slip.slip_date.value,
        period=_month(parse_date(slip.slip_date)),
        slip_number=slip.slip_number.value,
        vehicle_number=slip.vehicle_number.value,
        party_name=slip.party_name.value,
        material=slip.material.value,
        net_t=round(conv.value, 6) if conv and conv.unit == "t" else f.value,
    )]


_BUILDERS = {
    DocType.electricity_bill: _electricity,
    DocType.fuel_invoice: _fuel,
    DocType.precursor_invoice: _precursor,
    DocType.production_log: _production,
    DocType.sales_register: _sales,
    DocType.weighbridge_slip: _weighment,
}


def build_records(doc_type: DocType, extraction: BaseModel, document_id: str,
                  fields: dict[str, FieldResult]) -> list[AnyRecord]:
    return _BUILDERS[doc_type](extraction, _Ctx(document_id, fields))
