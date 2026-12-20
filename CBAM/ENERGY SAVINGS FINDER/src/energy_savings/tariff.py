"""Tariff tables: one JSON file per DISCOM and financial year, under ``tariffs/``.

Every rate carries where it came from, and anything not confirmed for that year is marked
``verified: false`` so the checks that depend on it can say so. Update the files each April when
the regulator's tariff order comes out.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from importlib import resources
from typing import Optional


@dataclass(frozen=True)
class Category:
    code: str
    name: str
    industry: str  # "general" or "piu"
    above_kva: float
    up_to_kva: Optional[float]
    fixed_inr_per_kva_month: float
    energy_inr_per_kvah: float

    def fits(self, contract_demand_kva: float) -> bool:
        return contract_demand_kva > self.above_kva and (self.up_to_kva is None or contract_demand_kva <= self.up_to_kva)


@dataclass(frozen=True)
class Season:
    start: tuple[int, int]  # (month, day), inclusive
    end: tuple[int, int]    # inclusive; may wrap past 31 March
    amount: float
    verified: bool

    def contains(self, d: date) -> bool:
        md = (d.month, d.day)
        if self.start <= self.end:
            return self.start <= md <= self.end
        return md >= self.start or md <= self.end


def _md(s: str) -> tuple[int, int]:
    m, d = s.split("-")
    return int(m), int(d)


class Tariff:
    """One financial year's tariff for one DISCOM."""

    def __init__(self, data: dict):
        self.data = data
        self.discom: str = data["discom"]
        self.year: str = data["year"]
        self.valid_from = date.fromisoformat(data["valid_from"])
        self.valid_to = date.fromisoformat(data["valid_to"])
        self.categories = [Category(**{k: c[k] for k in Category.__dataclass_fields__}) for c in data["categories"]]
        self.fixed_share: float = data["fixed_charge_rule"]["share_of_contract_demand"]
        nt = data["night_tariff"]
        self.night_energy: float = nt["energy_inr_per_kvah"]
        self.night_fixed_share: float = nt["fixed_share"]
        self.night_day_limit: float = nt["day_use_limit_share_of_night"]
        tod = data["tod"]
        ps = tod["peak_season"]
        self.peak_season = Season(_md(ps["from"]), _md(ps["to"]), ps["surcharge_inr_per_kvah"], ps["verified"])
        self.night_rebates = [Season(_md(r["from"]), _md(r["to"]), r["rebate_inr_per_kvah"], r["verified"])
                              for r in tod["night_rebates"]]
        self.night_rebate_floor: float = tod["night_rebate_floor_inr_per_kvah"]
        self.demand_surcharge: float = data["demand_surcharge"]["inr_per_kva_month"]

    def __repr__(self) -> str:
        return f"Tariff({self.discom} {self.year})"

    @property
    def source(self) -> str:
        return self.data["sources"]["rates"]

    def covers(self, d: date) -> bool:
        return self.valid_from <= d <= self.valid_to

    def category_for(self, contract_demand_kva: float, industry: str = "general") -> Category:
        for c in self.categories:
            if c.industry == industry and c.fits(contract_demand_kva):
                return c
        raise ValueError(f"No {industry} category in {self.discom} {self.year} for {contract_demand_kva:g} kVA "
                         "(small power connections are not covered)")

    def category_by_code(self, code: str) -> Category:
        for c in self.categories:
            if c.code == code:
                return c
        raise KeyError(code)

    def peak_surcharge(self, d: date) -> float:
        return self.peak_season.amount if self.peak_season.contains(d) else 0.0

    def night_rebate(self, d: date, energy_rate: float) -> float:
        """Night ToD rebate per kVAh on day ``d``, after the floor on the resulting rate."""
        for s in self.night_rebates:
            if s.contains(d):
                return max(0.0, min(s.amount, energy_rate - self.night_rebate_floor))
        return 0.0

    def unverified(self) -> list[str]:
        """Plain-language list of the values in this file not confirmed for the year."""
        out = []
        d = self.data
        if not d["night_tariff"].get("day_limit_verified", True):
            out.append("night tariff 10% day-use limit")
        if not all(r["verified"] for r in d["tod"]["night_rebates"]):
            out.append("ToD night rebate amounts")
        if not d["tod"].get("floor_verified", True):
            out.append("Rs 5.50/kVAh floor on the ToD night rebate")
        if not d["demand_surcharge"]["verified"]:
            out.append("demand surcharge rate")
        return out


@lru_cache(maxsize=None)
def _load_all(discom: str) -> tuple[Tariff, ...]:
    files = resources.files("energy_savings") / "tariffs"
    out = []
    for f in files.iterdir():
        if f.name.endswith(".json") and f.name.lower().startswith(discom.lower() + "_"):
            out.append(Tariff(json.loads(f.read_text())))
    return tuple(sorted(out, key=lambda t: t.valid_from))


def tariff_for(d: date, discom: str = "pspcl") -> Tariff:
    for t in _load_all(discom):
        if t.covers(d):
            return t
    years = ", ".join(t.year for t in _load_all(discom)) or "none"
    raise LookupError(f"No {discom.upper()} tariff covers {d.isoformat()} (have: {years}). Add the tariff file.")


def available_years(discom: str = "pspcl") -> list[str]:
    return [t.year for t in _load_all(discom)]
