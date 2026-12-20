"""Recalculate a bill from its usage and the tariff.

Savings are worked out as *bill now − bill after the fix*, both recalculated here from the same
tariff, so the method is the same for every check. Recalculating the bill as it stands and comparing
with what the DISCOM printed does two jobs: it finds billing errors, and it shows whether the tariff
file explains this bill. A savings figure is only called exact when the recalculation matches the bill.

The period is walked day by day, so a bill that crosses 1 April picks up both years' rates, and
ToD seasons (16 June to 15 October, and the night-rebate seasons) are split by days. Units are
spread evenly over the days of the bill: the bill gives nothing finer.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Literal, Optional

from .model import Bill
from .tariff import tariff_for

MONTHS_PER_DAY = 12 / 365


@dataclass(frozen=True)
class Usage:
    """Everything that drives the charges on one bill. Scenarios change some of these."""

    start: date
    end: date
    contract_demand_kva: float
    max_demand_kva: Optional[float]
    kvah: float
    kvah_night: Optional[float] = None
    kvah_peak: Optional[float] = None
    kvah_normal: Optional[float] = None
    option: Literal["normal", "night"] = "normal"
    industry: str = "general"
    discom: str = "pspcl"
    # Charges the tariff file cannot know, carried from the bill as rates so they scale with the units.
    fppas_inr_per_kvah: float = 0.0
    voltage_surcharge_share: float = 0.0      # of energy charges
    voltage_rebate_inr_per_kvah: float = 0.0
    printed_tod_net_inr: Optional[float] = None  # used, scaled by kVAh, when the bill gives no ToD slots
    printed_tod_kvah: Optional[float] = None

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    @property
    def last_day(self) -> date:
        return self.end - timedelta(days=1)

    @property
    def has_slots(self) -> bool:
        return None not in (self.kvah_night, self.kvah_peak, self.kvah_normal)

    def scaled(self, kvah: float) -> "Usage":
        """Same bill with the kVAh changed, ToD slots scaled in proportion."""
        k = kvah / self.kvah if self.kvah else 0.0
        sl = (lambda x: None if x is None else x * k)
        return replace(self, kvah=kvah, kvah_night=sl(self.kvah_night), kvah_peak=sl(self.kvah_peak),
                       kvah_normal=sl(self.kvah_normal))


@dataclass
class Charges:
    fixed: float = 0.0
    energy: float = 0.0
    tod_surcharge: float = 0.0
    tod_rebate: float = 0.0
    fppas: float = 0.0
    voltage: float = 0.0
    demand_surcharge: float = 0.0   # at the tariff file's rate (often unverified); compare with the bill's own line
    billable_demand_kva: float = 0.0
    categories: list[str] = field(default_factory=list)
    tariffs: list[str] = field(default_factory=list)
    tod_from_slots: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def tod_net(self) -> float:
        return self.tod_surcharge - self.tod_rebate

    @property
    def total(self) -> float:
        """Charges before duty and taxes, without demand surcharge."""
        return self.fixed + self.energy + self.tod_net + self.fppas + self.voltage


def billing_months(days: int) -> float:
    """Months of fixed charges on a bill. DISCOMs charge a monthly bill a full month whatever its length (28 to
    31 days, or a reading taken a day or two late), and a two-month bill two months. Other periods go by days."""
    whole = round(days / (365 / 12))
    if whole >= 1 and abs(days - whole * 365 / 12) <= 3 * whole:
        return float(whole)
    return days * MONTHS_PER_DAY


def billable_demand(contract_kva: float, max_demand_kva: Optional[float], share: float) -> float:
    """80% of contract demand, or actual demand if higher, restricted to contract demand."""
    floor = share * contract_kva
    if max_demand_kva is None:
        return floor
    return max(floor, min(max_demand_kva, contract_kva))


def simulate(u: Usage) -> Charges:
    if u.days <= 0:
        raise ValueError(f"Billing period {u.start}–{u.end} has no days")
    c = Charges(tod_from_slots=u.has_slots)
    n = u.days
    night_tariff = u.option == "night"
    if night_tariff and not u.has_slots:
        raise ValueError("The night tariff can only be worked out with the bill's ToD slot units")
    if u.max_demand_kva is None:
        c.notes.append("Maximum demand not read: fixed charges assume demand stayed under 80% of contract demand")

    months_per_day = billing_months(n) / n
    for i in range(n):
        d = u.start + timedelta(days=i)
        t = tariff_for(d, u.discom)
        cat = t.category_for(u.contract_demand_kva, u.industry)
        if cat.code not in c.categories:
            c.categories.append(cat.code)
        if t.year not in c.tariffs:
            c.tariffs.append(t.year)
        bd = billable_demand(u.contract_demand_kva, u.max_demand_kva, t.fixed_share)
        c.billable_demand_kva = bd
        fixed = cat.fixed_inr_per_kva_month * bd * months_per_day
        c.fixed += fixed * (t.night_fixed_share if night_tariff else 1.0)
        rate = cat.energy_inr_per_kvah

        if night_tariff:
            day_kvah = (u.kvah_peak + u.kvah_normal) / n
            energy = (u.kvah_night / n) * t.night_energy + day_kvah * rate
            c.tod_surcharge += (u.kvah_peak / n) * t.peak_surcharge(d)
        else:
            energy = (u.kvah / n) * rate
            if u.has_slots:
                c.tod_surcharge += (u.kvah_peak / n) * t.peak_surcharge(d)
                c.tod_rebate += (u.kvah_night / n) * t.night_rebate(d, rate)
        c.energy += energy
        c.voltage += energy * u.voltage_surcharge_share - (u.kvah / n) * u.voltage_rebate_inr_per_kvah
        if u.max_demand_kva is not None and u.max_demand_kva > u.contract_demand_kva:
            c.demand_surcharge += (u.max_demand_kva - u.contract_demand_kva) * t.demand_surcharge * months_per_day

    if not u.has_slots and u.printed_tod_net_inr:
        # No slots: keep the bill's own ToD amount, scaled with the units.
        k = u.kvah / u.printed_tod_kvah if u.printed_tod_kvah else 1.0
        net = u.printed_tod_net_inr * k
        c.tod_surcharge, c.tod_rebate = max(net, 0.0), max(-net, 0.0)
        c.notes.append("ToD amount taken from the bill (no slot units printed)")
    c.fppas = u.kvah * u.fppas_inr_per_kvah
    return c


def usage_from_bill(bill: Bill, industry: str = "general", discom: str = "pspcl") -> Usage:
    """The bill as it stands, with bill-only charges turned into rates."""
    kvah = bill.kvah()
    cd = bill.v("contract_demand_kva")
    if not kvah or not cd:
        missing = [n for n, v in (("kVAh (or kWh and power factor)", kvah), ("contract demand", cd)) if not v]
        raise ValueError(f"{bill.label}: cannot recalculate without {' and '.join(missing)}")
    energy = bill.v("energy_charges_inr")
    tod_net = None
    if bill.v("tod_surcharge_inr") is not None or bill.v("tod_rebate_inr") is not None:
        tod_net = (bill.v("tod_surcharge_inr") or 0.0) - (bill.v("tod_rebate_inr") or 0.0)
    option = "night" if bill.tariff_option == "night" else "normal"
    return Usage(
        start=bill.period_start, end=bill.period_end, contract_demand_kva=cd,
        max_demand_kva=bill.v("maximum_demand_kva"), kvah=kvah,
        kvah_night=bill.v("kvah_night"), kvah_peak=bill.v("kvah_peak"), kvah_normal=bill.v("kvah_normal"),
        option=option, industry=industry, discom=discom,
        fppas_inr_per_kvah=(bill.v("fppas_inr") or 0.0) / kvah,
        voltage_surcharge_share=((bill.v("voltage_surcharge_inr") or 0.0) / energy) if energy else 0.0,
        voltage_rebate_inr_per_kvah=(bill.v("voltage_rebate_inr") or 0.0) / kvah,
        printed_tod_net_inr=tod_net, printed_tod_kvah=kvah,
    )


def tax_share(bill: Bill) -> Optional[float]:
    """Duty and taxes as a share of the charges they sit on, from the bill's own lines.

    Electricity duty, IDF and municipal tax all scale with the charges, so a rupee saved on charges also
    saves this share in taxes. Worked out from the bill rather than assumed, because the bases differ.
    """
    taxes = [bill.v(k) for k in ("electricity_duty_inr", "idf_inr", "municipal_tax_inr")]
    if not any(taxes):
        return None
    parts = [bill.v(k) for k in ("fixed_charges_inr", "energy_charges_inr", "fppas_inr")]
    if parts[0] is None or parts[1] is None:
        return None
    base = sum(p or 0.0 for p in parts) + (bill.v("tod_surcharge_inr") or 0.0) - (bill.v("tod_rebate_inr") or 0.0) \
        + (bill.v("voltage_surcharge_inr") or 0.0) - (bill.v("voltage_rebate_inr") or 0.0)
    return sum(t or 0.0 for t in taxes) / base if base > 0 else None
