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
            issues.append(Issue(code="gstin_invalid", severity="error",
                                message=f"{f.value} fails the GSTIN format or checksum",
                                fields=[f"parties.{name}"]))


def _check_line_maths(lines, issues: list[Issue]) -> None:
    for i, line in enumerate(lines):
        q, r, v = line.quantity.value, line.rate_inr.value, line.taxable_value_inr.value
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
    if None not in (prev, cur, units):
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
    return issues


def check_fuel_invoice(inv: FuelInvoice) -> list[Issue]:
    issues: list[Issue] = []
    _check_gstins(inv.parties, issues)
    _check_line_maths(inv.lines, issues)
    for i, line in enumerate(inv.lines):
        allowed = FUEL_HSN.get(line.fuel_type)
        if allowed and not _hsn_ok(line.hsn_code.value, allowed):
            issues.append(Issue(code="hsn_mismatch", severity="warning",
                                message=f"Line {i + 1}: HSN {line.hsn_code.value} is unusual for {line.fuel_type.value}",
                                fields=[f"lines[{i}].hsn_code"]))
    if not inv.lines:
        issues.append(Issue(code="no_lines", severity="error", message="No fuel lines found", fields=[]))
    if inv.gross_calorific_value.value is not None and inv.net_calorific_value.value is None:
        issues.append(Issue(code="gcv_only", severity="warning",
                            message="Only GCV is printed; CBAM uses NCV, so a conversion or lab report is needed",
                            fields=["gross_calorific_value"]))
    return issues


def check_precursor_invoice(inv: PrecursorInvoice) -> list[Issue]:
    issues: list[Issue] = []
    _check_gstins(inv.parties, issues)
    _check_line_maths(inv.lines, issues)
    for i, line in enumerate(inv.lines):
        allowed = PRECURSOR_HSN.get(line.precursor_type)
        if allowed and not _hsn_ok(line.hsn_code.value, allowed):
            issues.append(Issue(code="hsn_mismatch", severity="warning",
                                message=f"Line {i + 1}: HSN {line.hsn_code.value} is unusual for {line.precursor_type.value}",
                                fields=[f"lines[{i}].hsn_code"]))
    if not inv.lines:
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
        if e.hsn_code.value and not _hsn_ok(e.hsn_code.value, ("72", "73")):
            issues.append(Issue(code="not_cbam_steel", severity="warning",
                                message=f"Row {i + 1}: HSN {e.hsn_code.value} is outside chapters 72-73",
                                fields=[f"entries[{i}].hsn_code"]))
    return issues


def check_sales_register(reg: SalesRegister) -> list[Issue]:
    issues: list[Issue] = []
    for i, e in enumerate(reg.entries):
        if e.quantity.value is not None and not is_known(e.quantity.unit):
            issues.append(Issue(code="unit_unknown", severity="error",
                                message=f"Row {i + 1}: cannot convert unit {e.quantity.unit!r}",
                                fields=[f"entries[{i}].quantity"]))
    return issues


CHECKS = {
    DocType.electricity_bill: check_electricity,
    DocType.fuel_invoice: check_fuel_invoice,
    DocType.precursor_invoice: check_precursor_invoice,
    DocType.production_log: check_production_log,
    DocType.sales_register: check_sales_register,
}


def validate(doc_type: DocType, extraction: BaseModel) -> list[Issue]:
    return CHECKS[doc_type](extraction)
