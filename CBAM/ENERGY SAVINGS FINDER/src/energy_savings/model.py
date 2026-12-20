"""Inputs to the scan: monthly bills, production and DG logs, each value with where it came from."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

# Numeric bill fields the checks use. Names match the extractor's ElectricityBill so one vocabulary runs
# from the bill photo to the report.
BILL_NUMBERS = (
    "contract_demand_kva", "sanctioned_load_kw", "maximum_demand_kva", "supply_voltage_kv", "multiplying_factor",
    "units_consumed_kwh", "units_consumed_kvah", "average_power_factor", "kvah_night", "kvah_peak", "kvah_normal",
    "fixed_charges_inr", "energy_charges_inr", "tod_surcharge_inr", "tod_rebate_inr", "fppas_inr",
    "voltage_surcharge_inr", "voltage_rebate_inr", "demand_surcharge_inr", "electricity_duty_inr", "idf_inr",
    "municipal_tax_inr", "late_payment_surcharge_inr", "arrears_inr", "current_charges_inr", "total_amount_inr",
)


class Reading(BaseModel):
    """One value and its provenance."""

    value: Union[float, str, None]
    source: Literal["bill", "typed", "derived"] = "bill"
    document: Optional[str] = None       # file name
    document_id: Optional[str] = None
    field: Optional[str] = None          # extractor field path
    page: Optional[int] = None
    quote: Optional[str] = None          # text the value was read from
    confidence: float = 1.0
    needs_review: bool = False
    note: Optional[str] = None

    def cite(self) -> str:
        if self.source == "typed":
            return "typed in"
        if self.source == "derived":
            return self.note or "worked out"
        bits = [self.document or "bill"]
        if self.page:
            bits.append(f"p.{self.page}")
        if self.quote:
            bits.append(f'"{self.quote}"')
        if self.note:
            bits.append(self.note)
        return ", ".join(bits)


class Bill(BaseModel):
    """One electricity bill for one connection and billing period."""

    bill_id: str
    consumer_number: Optional[str] = None
    period_start: date
    period_end: date
    tariff_category: Optional[str] = None
    reading_status: Literal["actual", "estimated", "not_stated"] = "not_stated"
    tariff_option: Literal["normal", "night", "not_stated"] = "not_stated"
    readings: dict[str, Reading] = Field(default_factory=dict)
    extraction_issues: list[str] = Field(default_factory=list)  # failed extractor checks (meter maths ...)
    document_status: Optional[str] = None                       # extractor status (auto_accepted, needs_review)

    @property
    def days(self) -> int:
        return (self.period_end - self.period_start).days

    @property
    def last_day(self) -> date:
        """Last day billed: the current reading date starts the next bill."""
        return self.period_end - timedelta(days=1)

    @property
    def label(self) -> str:
        return f"{self.period_start:%d %b %y}–{self.period_end:%d %b %y}"

    def v(self, key: str) -> Optional[float]:
        r = self.readings.get(key)
        if r is None or r.value is None or isinstance(r.value, str):
            return None
        return float(r.value)

    def r(self, key: str) -> Optional[Reading]:
        r = self.readings.get(key)
        return r if r is not None and r.value is not None else None

    # Values the checks need, filled in from each other where the bill prints only some.
    def kvah(self) -> Optional[float]:
        if self.v("units_consumed_kvah"):
            return self.v("units_consumed_kvah")
        kwh, pf = self.v("units_consumed_kwh"), self.v("average_power_factor")
        return kwh / pf if kwh and pf else None

    def kwh(self) -> Optional[float]:
        if self.v("units_consumed_kwh"):
            return self.v("units_consumed_kwh")
        kvah, pf = self.v("units_consumed_kvah"), self.v("average_power_factor")
        return kvah * pf if kvah and pf else None

    def power_factor(self) -> Optional[float]:
        kwh, kvah = self.v("units_consumed_kwh"), self.v("units_consumed_kvah")
        if kwh and kvah:
            return kwh / kvah
        return self.v("average_power_factor")


class ProductionMonth(BaseModel):
    month: str  # YYYY-MM
    tonnes: float
    coal_kg: Optional[float] = None
    source: str = "typed"


class DGMonth(BaseModel):
    """Diesel generator use for a month, from the DG log book and diesel bills."""

    month: str
    diesel_litres: float
    kwh_generated: float
    diesel_inr: Optional[float] = None
    source: str = "typed"


Sector = Literal["steel_rerolling", "forging", "induction_furnace", "textile", "cycle_auto_parts", "cold_storage",
                 "other"]


class Site(BaseModel):
    """What the scan needs to know about the factory beyond its bills."""

    name: str = "Factory"
    discom: str = "pspcl"
    industry: Literal["general", "piu"] = "general"
    sector: Sector = "other"
    production: list[ProductionMonth] = Field(default_factory=list)
    dg: list[DGMonth] = Field(default_factory=list)
    target_power_factor: float = 0.98
    apfc_inr_per_kvar: tuple[float, float] = (1000.0, 1500.0)  # supply and fit, rough market range (estimate)
    review_threshold: float = 0.8
