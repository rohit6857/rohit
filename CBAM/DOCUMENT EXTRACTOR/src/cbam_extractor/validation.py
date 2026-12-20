"""Deterministic checks on what Claude extracted.

These catch the errors a verifier would catch: meter arithmetic that does not
add up, quantity times rate that does not match the line value, invalid
GSTINs, HSN codes that do not fit the material, impossible billing periods
and units we cannot convert.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Iterator, Literal, Optional

from pydantic import BaseModel

from .documents import (
    DocType,
    DocumentKind,
    LineKind,
    NoteReason,
    WeighbridgeSlip,
    ElectricityBill,
    FuelInvoice,
    FuelType,
    PrecursorInvoice,
    PrecursorType,
    ProductionLog,
    SalesRegister,
)
from .fields import DateField, NumberField, TextField
from .units import is_known


class Issue(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str
    fields: list[str]


# --------------------------------------------------------------------------- helpers


def walk_fields(model: BaseModel, prefix: str = "") -> Iterator[tuple[str, NumberField | TextField | DateField]]:
    """Yield (path, field) for every leaf field, e.g. ('lines[0].quantity', NumberField)."""
    for name in type(model).model_fields:
        value = getattr(model, name)
        path = f"{prefix}{name}"
        if isinstance(value, (NumberField, TextField, DateField)):
            yield path, value
        elif isinstance(value, BaseModel):
            yield from walk_fields(value, path + ".")
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, BaseModel):
                    yield from walk_fields(item, f"{path}[{i}].")


def parse_date(f: DateField) -> Optional[date]:
    if f.value is None:
        return None
    try:
        return date.fromisoformat(f.value)
    except ValueError:
        return None


def _close(a: float, b: float, rel: float = 0.01, abs_tol: float = 1.0) -> bool:
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b)))


_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        product = _GSTIN_CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GSTIN_CHARS[(36 - total % 36) % 36]


def gstin_is_valid(gstin: str) -> bool:
    g = re.sub(r"\s", "", gstin.upper())
    return bool(_GSTIN_RE.match(g)) and gstin_check_char(g[:14]) == g[14]


# Characters that photos and handwriting confuse most often.
_LOOKALIKES = {"0": "OD", "O": "0D", "D": "0O", "1": "IL", "I": "1L", "L": "1I", "5": "S", "S": "5",
               "8": "B", "B": "8", "2": "Z", "Z": "2", "6": "G", "G": "6"}


def gstin_suggestions(gstin: str) -> list[str]:
    """Valid GSTINs one look-alike character away from an invalid one (O for 0, I for 1 ...).

    Only suggestions: a person must confirm against the document, since a valid checksum can also be
    reached by a wrong substitution.
    """
    g = re.sub(r"\s", "", gstin.upper())
    if len(g) != 15 or gstin_is_valid(g):
        return []
    out = []
    for i, ch in enumerate(g):
        for alt in _LOOKALIKES.get(ch, ""):
            cand = g[:i] + alt + g[i + 1:]
            if gstin_is_valid(cand):
                out.append(cand)
    return sorted(set(out))


# HSN headings each material should fall under.
FUEL_HSN = {
    FuelType.coal: ("2701", "2702"),
    FuelType.coke: ("2704",),
    FuelType.petcoke: ("2713",),
    FuelType.furnace_oil: ("2710",),
    FuelType.lshs: ("2710",),
    FuelType.diesel: ("2710",),
    FuelType.lpg: ("2711",),
    FuelType.png: ("2711",),
    FuelType.natural_gas: ("2711",),
}
PRECURSOR_HSN = {
    PrecursorType.pig_iron: ("7201",),
    PrecursorType.dri: ("7203",),
    PrecursorType.scrap: ("7204",),
    PrecursorType.ingot: ("7206", "7224"),
    PrecursorType.billet: ("7207", "7224"),
    PrecursorType.bloom: ("7207", "7224"),
    PrecursorType.hr_coil: ("7208", "7211", "7225"),
    PrecursorType.wire_rod: ("7213", "7227"),
}


def _hsn_ok(code: Optional[str], allowed: tuple[str, ...]) -> bool:
    if not code:
        return True
    digits = re.sub(r"\D", "", code)
    return any(digits.startswith(a) for a in allowed)


# --------------------------------------------------------------------------- per type


def _check_gstins(parties, issues: list[Issue]) -> None:
    for name in ("supplier_gstin", "buyer_gstin"):
        f: TextField = getattr(parties, name)
        if f.value and not gstin_is_valid(f.value):
            hints = gstin_suggestions(f.value)
            hint = f"; did the document say {' or '.join(hints)}?" if hints else ""
            issues.append(Issue(code="gstin_invalid", severity="error",
                                message=f"{f.value} fails the GSTIN format or checksum{hint}",
                                fields=[f"parties.{name}"]))


def _check_document_kind(parties, issues: list[Issue]) -> None:
    kind = parties.document_kind
    if kind in (DocumentKind.proforma_invoice, DocumentKind.delivery_challan, DocumentKind.other):
        issues.append(Issue(code="not_a_tax_invoice", severity="warning",
                            message=f"This is a {kind.value.replace('_', ' ')}, not a tax invoice: its quantities "
                                    "are not counted, so the matching tax invoice is still needed",
                            fields=[]))
    if kind in (DocumentKind.credit_note, DocumentKind.debit_note):
        if parties.reference_invoice_number.value is None:
            issues.append(Issue(code="note_without_reference", severity="warning",
                                message=f"{kind.value.replace('_', ' ').capitalize()} does not name the invoice it adjusts",
                                fields=["parties.reference_invoice_number"]))
        if parties.note_reason == NoteReason.other:
            issues.append(Issue(code="note_reason_unclear", severity="warning",
                                message="Not clear whether this note changes quantity or only the rate; "
                                        "its quantities are applied with a sign but need confirming",
                                fields=[]))


def _check_line_maths(lines, issues: list[Issue]) -> None:
    for i, line in enumerate(lines):
        q, r, v = line.quantity.value, line.rate_inr.value, line.taxable_value_inr.value
        if line.line_kind != LineKind.goods:
            continue  # freight and charges: quantities are trips, km or lump sums
        if None not in (q, r, v) and not _close(q * r, v, rel=0.005, abs_tol=2.0):
            issues.append(Issue(code="qty_rate_mismatch", severity="error",
                                message=f"Line {i + 1}: {q} x {r} = {q * r:,.2f} but taxable value is {v:,.2f}",
                                fields=[f"lines[{i}].quantity", f"lines[{i}].rate_inr", f"lines[{i}].taxable_value_inr"]))
        if q is not None and not is_known(line.quantity.unit):
            issues.append(Issue(code="unit_unknown", severity="error",
                                message=f"Line {i + 1}: cannot convert unit {line.quantity.unit!r}",
                                fields=[f"lines[{i}].quantity"]))
        if q is not None and q <= 0:
            issues.append(Issue(code="non_positive", severity="error",
                                message=f"Line {i + 1}: quantity {q} is not positive", fields=[f"lines[{i}].quantity"]))


def check_electricity(b: ElectricityBill) -> list[Issue]:
    issues: list[Issue] = []
    start, end = parse_date(b.billing_period_start), parse_date(b.billing_period_end)
    if start and end:
        days = (end - start).days
        if days <= 0 or days > 95:
            issues.append(Issue(code="period_implausible", severity="error",
                                message=f"Billing period of {days} days",
                                fields=["billing_period_start", "billing_period_end"]))
    prev, cur, units = b.previous_reading_kwh.value, b.current_reading_kwh.value, b.units_consumed_kwh.value
    mf = b.multiplying_factor.value or 1.0
    if None not in (prev, cur, units) and not b.additional_meters:
        expected = (cur - prev) * mf
        if not _close(expected, units, rel=0.001, abs_tol=2.0):
            issues.append(Issue(code="meter_mismatch", severity="error",
                                message=f"({cur:,.0f} - {prev:,.0f}) x MF {mf:g} = {expected:,.0f} kWh, bill says {units:,.0f}",
                                fields=["previous_reading_kwh", "current_reading_kwh", "multiplying_factor", "units_consumed_kwh"]))
    if units is not None and units <= 0:
        issues.append(Issue(code="non_positive", severity="error", message="Units consumed is not positive",
                            fields=["units_consumed_kwh"]))
    kvah = b.units_consumed_kvah.value
    if units and kvah and units > kvah * 1.001:
        issues.append(Issue(code="pf_impossible", severity="warning",
                            message=f"kWh {units:,.0f} exceeds kVAh {kvah:,.0f} (power factor above 1)",
                            fields=["units_consumed_kwh", "units_consumed_kvah"]))
    pf = b.average_power_factor.value
    if pf is not None and not 0.3 <= pf <= 1.0:
        issues.append(Issue(code="pf_implausible", severity="warning", message=f"Power factor {pf} is outside 0.3-1",
                            fields=["average_power_factor"]))
    if units is None and kvah:
        issues.append(Issue(code="kvah_only", severity="warning",
                            message="Only kVAh is printed. CBAM needs kWh, so it is estimated as kVAh x power factor"
                                    + ("" if pf else ", but no power factor is printed: ask the DISCOM for the kWh"),
                            fields=["units_consumed_kvah", "average_power_factor"]))

    # Time-of-day slots must add up to the billed kVAh, and a printed power factor must match kWh / kVAh.
    slots = [b.kvah_night.value, b.kvah_peak.value, b.kvah_normal.value]
    if kvah and all(v is not None for v in slots) and not _close(sum(slots), kvah, rel=0.002, abs_tol=2.0):
        issues.append(Issue(code="tod_slots_do_not_add_up", severity="error",
                            message=f"ToD slots add up to {sum(slots):,.0f} kVAh but the bill charges {kvah:,.0f}",
                            fields=["kvah_night", "kvah_peak", "kvah_normal", "units_consumed_kvah"]))
    if units and kvah and pf and abs(units / kvah - pf) > 0.015:
        issues.append(Issue(code="pf_mismatch", severity="warning",
                            message=f"kWh / kVAh = {units / kvah:.3f} but the bill prints power factor {pf}",
                            fields=["units_consumed_kwh", "units_consumed_kvah", "average_power_factor"]))
    md, cd = b.maximum_demand_kva.value, b.contract_demand_kva.value
    if md is not None and md < 0:
        issues.append(Issue(code="non_positive", severity="error", message="Maximum demand is negative",
                            fields=["maximum_demand_kva"]))
    if md and cd and md > 3 * cd:
        issues.append(Issue(code="demand_implausible", severity="warning",
                            message=f"Maximum demand {md:,.0f} kVA is over three times the contract demand {cd:,.0f} kVA; "
                                    "check the units (kW / kVA) and the meter multiplying factor",
                            fields=["maximum_demand_kva", "contract_demand_kva"]))
    for name in ("fixed_charges_inr", "energy_charges_inr", "tod_surcharge_inr", "tod_rebate_inr",
                 "voltage_surcharge_inr", "voltage_rebate_inr", "demand_surcharge_inr", "electricity_duty_inr",
                 "late_payment_surcharge_inr"):
        v = getattr(b, name).value
        if v is not None and v < 0:
            issues.append(Issue(code="negative_charge", severity="warning",
                                message=f"{name} is negative; rebates and surcharges are recorded as positive amounts",
                                fields=[name]))

    # Multi-meter bills: check each meter, then that the meters add up to the billed units.
    meter_sum, all_known = 0.0, True
    main = (cur - prev) * mf if None not in (prev, cur) else None
    if b.additional_meters:
        if main is None:
            all_known = False
        else:
            meter_sum += main
    for i, m in enumerate(b.additional_meters):
        mp, mc, mu = m.previous_reading_kwh.value, m.current_reading_kwh.value, m.units_kwh.value
        mmf = m.multiplying_factor.value or 1.0
        base = f"additional_meters[{i}]"
        if None not in (mp, mc, mu) and not _close((mc - mp) * mmf, mu, rel=0.001, abs_tol=2.0):
            issues.append(Issue(code="meter_mismatch", severity="error",
                                message=f"Meter {m.meter_number.value or i + 2}: ({mc:,.0f} - {mp:,.0f}) x MF {mmf:g} "
                                        f"= {(mc - mp) * mmf:,.0f} kWh, bill says {mu:,.0f}",
                                fields=[f"{base}.previous_reading_kwh", f"{base}.current_reading_kwh",
                                        f"{base}.multiplying_factor", f"{base}.units_kwh"]))
        if mu is None:
            all_known = False
        else:
            meter_sum += mu
    if b.additional_meters and all_known and units is not None and not _close(meter_sum, units, rel=0.001, abs_tol=2.0):
        issues.append(Issue(code="meters_do_not_add_up", severity="error",
                            message=f"Meters add up to {meter_sum:,.0f} kWh but the bill charges {units:,.0f}",
                            fields=["units_consumed_kwh"]))
    return issues


def check_fuel_invoice(inv: FuelInvoice) -> list[Issue]:
    issues: list[Issue] = []
    _check_gstins(inv.parties, issues)
    _check_document_kind(inv.parties, issues)
    _check_line_maths(inv.lines, issues)
    for i, line in enumerate(inv.lines):
        if line.line_kind != LineKind.goods:
            continue
        allowed = FUEL_HSN.get(line.fuel_type)
        if allowed and not _hsn_ok(line.hsn_code.value, allowed):
            issues.append(Issue(code="hsn_mismatch", severity="warning",
                                message=f"Line {i + 1}: HSN {line.hsn_code.value} is unusual for {line.fuel_type.value}",
                                fields=[f"lines[{i}].hsn_code"]))
    if not any(line.line_kind == LineKind.goods for line in inv.lines):
        issues.append(Issue(code="no_lines", severity="error", message="No fuel lines found", fields=[]))
    if inv.gross_calorific_value.value is not None and inv.net_calorific_value.value is None:
        issues.append(Issue(code="gcv_only", severity="warning",
                            message="Only GCV is printed; CBAM uses NCV, so a conversion or lab report is needed",
                            fields=["gross_calorific_value"]))
    return issues


def check_precursor_invoice(inv: PrecursorInvoice) -> list[Issue]:
    issues: list[Issue] = []
    _check_gstins(inv.parties, issues)
    _check_document_kind(inv.parties, issues)
    _check_line_maths(inv.lines, issues)
    for i, line in enumerate(inv.lines):
        if line.line_kind != LineKind.goods:
            continue
        allowed = PRECURSOR_HSN.get(line.precursor_type)
        if allowed and not _hsn_ok(line.hsn_code.value, allowed):
            issues.append(Issue(code="hsn_mismatch", severity="warning",
                                message=f"Line {i + 1}: HSN {line.hsn_code.value} is unusual for {line.precursor_type.value}",
                                fields=[f"lines[{i}].hsn_code"]))
    if not any(line.line_kind == LineKind.goods for line in inv.lines):
        issues.append(Issue(code="no_lines", severity="error", message="No material lines found", fields=[]))
    return issues


def check_production_log(log: ProductionLog) -> list[Issue]:
    issues: list[Issue] = []
    for i, e in enumerate(log.entries):
        q = e.quantity_produced.value
        if q is not None and q < 0:
            issues.append(Issue(code="non_positive", severity="error", message=f"Row {i + 1}: negative production",
                                fields=[f"entries[{i}].quantity_produced"]))
        if q is not None and not is_known(e.quantity_produced.unit):
            issues.append(Issue(code="unit_unknown", severity="error",
                                message=f"Row {i + 1}: cannot convert unit {e.quantity_produced.unit!r}",
                                fields=[f"entries[{i}].quantity_produced"]))
        _check_cbam_good(e.hsn_code.value, i, issues)
    return issues


def is_cbam_steel(hsn: Optional[str]) -> Optional[bool]:
    """Chapter 72 and 73 goods are covered, except ferrous waste and scrap (7204). None if unknown."""
    digits = re.sub(r"\D", "", hsn or "")
    if len(digits) < 4:
        return None
    return digits[:2] in ("72", "73") and not digits.startswith("7204")


def _check_cbam_good(hsn: Optional[str], i: int, issues: list[Issue]) -> None:
    if is_cbam_steel(hsn) is False:
        why = "is scrap (7204), not a CBAM good" if re.sub(r"\D", "", hsn).startswith("7204") \
            else "is outside chapters 72-73"
        issues.append(Issue(code="not_cbam_steel", severity="warning", message=f"Row {i + 1}: HSN {hsn} {why}",
                            fields=[f"entries[{i}].hsn_code"]))


def check_sales_register(reg: SalesRegister) -> list[Issue]:
    issues: list[Issue] = []
    for i, e in enumerate(reg.entries):
        if e.quantity.value is not None and not is_known(e.quantity.unit):
            issues.append(Issue(code="unit_unknown", severity="error",
                                message=f"Row {i + 1}: cannot convert unit {e.quantity.unit!r}",
                                fields=[f"entries[{i}].quantity"]))
        _check_cbam_good(e.hsn_code.value, i, issues)
    return issues


def check_weighbridge(slip: WeighbridgeSlip) -> list[Issue]:
    from .units import normalise

    issues: list[Issue] = []
    vals = {}
    for name in ("gross_weight", "tare_weight", "net_weight"):
        f: NumberField = getattr(slip, name)
        if f.value is None:
            continue
        conv = normalise(f.value, f.unit, default="kg")
        if conv is None or conv.unit != "t":
            issues.append(Issue(code="unit_unknown", severity="error", message=f"Cannot convert unit {f.unit!r}",
                                fields=[name]))
            continue
        vals[name] = conv.value
    if len(vals) == 3 and not _close(vals["gross_weight"] - vals["tare_weight"], vals["net_weight"], rel=0.001,
                                     abs_tol=0.005):
        issues.append(Issue(code="weights_mismatch", severity="error",
                            message=f"Gross {vals['gross_weight']:.3f} t - tare {vals['tare_weight']:.3f} t "
                                    f"is not net {vals['net_weight']:.3f} t",
                            fields=["gross_weight", "tare_weight", "net_weight"]))
    if vals.get("net_weight") is not None and vals["net_weight"] <= 0:
        issues.append(Issue(code="non_positive", severity="error", message="Net weight is not positive",
                            fields=["net_weight"]))
    return issues


CHECKS = {
    DocType.electricity_bill: check_electricity,
    DocType.fuel_invoice: check_fuel_invoice,
    DocType.precursor_invoice: check_precursor_invoice,
    DocType.production_log: check_production_log,
    DocType.sales_register: check_sales_register,
    DocType.weighbridge_slip: check_weighbridge,
}


def validate(doc_type: DocType, extraction: BaseModel) -> list[Issue]:
    return CHECKS[doc_type](extraction)
