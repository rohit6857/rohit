"""Turn extractor output, or bills typed into a spreadsheet, into ``Bill`` objects."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from .model import BILL_NUMBERS, Bill, Reading


def from_evidence(doc: Any) -> Optional[Bill]:
    """A ``cbam_extractor`` EvidenceDocument (object, dict or JSON file) for an electricity bill.

    Returns None for other document types, duplicates and failed extractions. Every value keeps its page,
    quote, confidence and review flag, so findings that rest on a doubtful value are sent to review.
    """
    if isinstance(doc, (str, Path)):
        doc = json.loads(Path(doc).read_text())
    if hasattr(doc, "model_dump"):
        doc = doc.model_dump(mode="json")
    cls = (doc.get("classification") or {}).get("doc_type")
    if cls != "electricity_bill" or doc.get("status") in ("duplicate", "failed", "unsupported"):
        return None
    fields = {f["path"]: f for f in doc.get("fields", [])}
    ex = doc.get("extraction") or {}

    def reading(path: str) -> Optional[Reading]:
        f = fields.get(path)
        if not f or f.get("value") is None:
            return None
        return Reading(value=f["value"], source="bill", document=doc.get("file_name"),
                       document_id=doc.get("document_id"), field=path, page=f.get("page"),
                       quote=f.get("source_text"), confidence=f.get("confidence", 0.0),
                       needs_review=bool(f.get("needs_review")))

    start, end = reading("billing_period_start"), reading("billing_period_end")
    if start is None or end is None:
        return None
    try:
        period = _date(str(start.value)), _date(str(end.value))
    except (ValueError, TypeError):
        return None  # an unreadable date cannot be placed in the year; the CLI lists the bill as skipped
    readings = {k: r for k in BILL_NUMBERS if (r := reading(k)) is not None}
    _normalise_units(readings, {k: (fields.get(k) or {}).get("unit") for k in readings})
    # Lines that fit no named field: add them up so the total can be checked.
    others = [f for p, f in fields.items() if p.startswith("other_charges[") and p.endswith(".amount_inr")
              and f.get("value") is not None]
    if others:
        readings["other_charges_inr"] = Reading(
            value=sum(float(f["value"]) for f in others), source="derived",
            note=f"sum of {len(others)} other charge line(s)", confidence=min(f.get("confidence", 0) for f in others),
            needs_review=any(f.get("needs_review") for f in others))
    cons, cat = reading("consumer_number"), reading("tariff_category")
    return Bill(
        bill_id=doc.get("document_id") or doc.get("file_name"),
        consumer_number=str(cons.value) if cons else None,
        period_start=period[0],
        period_end=period[1],
        tariff_category=str(cat.value) if cat else None,
        reading_status=ex.get("reading_status") or "not_stated",
        tariff_option=ex.get("tariff_option") or "not_stated",
        readings=readings,
        extraction_issues=[f"{i['code']}: {i['message']}" for i in doc.get("issues", [])],
        document_status=doc.get("status"),
    )


# The unit each bill field is worked in, and the printed spellings that mean it.
_EXPECTED = {
    "contract_demand_kva": "kva", "maximum_demand_kva": "kva",
    "units_consumed_kwh": "kwh", "units_consumed_kvah": "kvah",
    "kvah_night": "kvah", "kvah_peak": "kvah", "kvah_normal": "kvah",
}
_SPELLINGS = {
    "kva": {"kva"}, "kwh": {"kwh", "unit", "units"}, "kvah": {"kvah"},
}
_SCALED = {("kwh", "mwh"): 1000.0, ("kvah", "mvah"): 1000.0, ("kva", "mva"): 1000.0}


def _normalise_units(readings: dict[str, Reading], units: dict[str, Optional[str]]) -> None:
    """Bring printed units to the ones the checks work in; send anything else to review.

    MWh -> kWh and MVA -> kVA are scaled. A maximum demand printed in kW is turned into kVA with the bill's
    power factor (kVA = kW ÷ PF) and marked as worked out. Any other unit is left as read and flagged.
    """
    for key, want in _EXPECTED.items():
        r, unit = readings.get(key), units.get(key)
        if r is None or not unit or isinstance(r.value, str):
            continue
        u = "".join(ch for ch in unit.lower() if ch.isalpha())
        if u in _SPELLINGS[want]:
            continue
        if (want, u) in _SCALED:
            r.value = float(r.value) * _SCALED[(want, u)]
            r.note = f"printed {unit}, converted to {want}"
            continue
        if want == "kva" and u == "kw":
            kwh, kvah = readings.get("units_consumed_kwh"), readings.get("units_consumed_kvah")
            pf = (float(kwh.value) / float(kvah.value)) if kwh and kvah and kvah.value else None
            if pf is None and readings.get("average_power_factor"):
                pf = float(readings["average_power_factor"].value)
            if pf:
                r.note = f"printed {r.value} kW; kVA = kW ÷ PF {pf:.3f}"
                r.value = float(r.value) / pf
                continue
        r.needs_review = True
        r.note = f"printed unit '{unit}' is not {want}; check before use"


def from_evidence_many(docs: Iterable[Any]) -> list[Bill]:
    return [b for d in docs if (b := from_evidence(d)) is not None]


TEXT_COLUMNS = ("consumer_number", "tariff_category", "reading_status", "tariff_option")


def from_csv(path: Union[str, Path]) -> list[Bill]:
    """Bills typed into a sheet, one row per bill.

    Columns: period_start, period_end (YYYY-MM-DD or DD/MM/YYYY) and any of the extractor's field names
    (contract_demand_kva, maximum_demand_kva, units_consumed_kwh, units_consumed_kvah, fixed_charges_inr ...).
    Empty cells mean "not on the bill". Indian digit grouping (1,24,560) is fine.
    """
    path = Path(path)
    out = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for i, row in enumerate(csv.DictReader(fh), start=2):
            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            readings = {}
            for k in BILL_NUMBERS:
                if row.get(k):
                    readings[k] = Reading(value=_num(row[k], path, i, k), source="typed",
                                          document=path.name, note=f"row {i}")
            out.append(Bill(
                bill_id=row.get("bill_id") or f"{path.stem}:row{i}",
                consumer_number=row.get("consumer_number") or None,
                period_start=_date(row["period_start"]), period_end=_date(row["period_end"]),
                tariff_category=row.get("tariff_category") or None,
                reading_status=row.get("reading_status") or "not_stated",
                tariff_option=row.get("tariff_option") or "not_stated",
                readings=readings,
            ))
    return out


def _num(s: str, path: Path, row: int, col: str) -> float:
    try:
        return float(s.replace(",", "").replace("₹", "").replace("Rs.", "").strip())
    except ValueError:
        raise ValueError(f"{path.name} row {row}, {col}: '{s}' is not a number") from None


def _date(s: str) -> date:
    s = s.strip()
    if "/" in s or (len(s) == 10 and s[2] == "-"):
        d, m, y = s.replace("/", "-").split("-")
        return date(int(y) + (2000 if len(y) == 2 else 0), int(m), int(d))
    return date.fromisoformat(s)
