"""Published values: EU default values, benchmarks, CBAM factor, mark-up, prices, fuel factors.

All values are loaded from files in ``cbam_platform/reference`` that were built from the Commission's
own workbooks (see ``tools/refresh_reference.py``), so a reviewer can diff them against the source.
Each lookup returns a traced ``Q`` naming the regulation it comes from.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Optional

from .trace import Q

DV_TITLE = "Impl. Reg. (EU) 2025/2621 Annex I as corrected by 2026/1740"
BM_TITLE = "Impl. Reg. (EU) 2025/2620 Annex (benchmarks)"


class ReferenceError_(LookupError):
    """A published value could not be found or is ambiguous; the calculation must stop, not guess."""


def _ref_file(name: str):
    return resources.files("cbam_platform.reference").joinpath(name)


@lru_cache(maxsize=1)
def rules() -> dict:
    return json.loads(_ref_file("rules.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def sources() -> dict:
    return json.loads(_ref_file("sources.json").read_text(encoding="utf-8"))


def _f(x: str) -> Optional[float]:
    return float(x) if x not in ("", None) else None


@dataclass(frozen=True)
class DefaultValue:
    country: str
    cn_code: str
    description: str
    direct: Optional[float]
    indirect: Optional[float]
    total: Optional[float]
    route: str  # e.g. "(C)" — the production route used to pick the benchmark


@dataclass(frozen=True)
class Benchmark:
    cn_code: str
    description: str
    col_a: Optional[float]
    col_a_route: str
    col_b: Optional[float]
    col_b_route: str


@lru_cache(maxsize=1)
def _defaults() -> dict[str, list[DefaultValue]]:
    out: dict[str, list[DefaultValue]] = {}
    with _ref_file("default_values.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["country"].lower(), []).append(DefaultValue(
                r["country"], r["cn_code"], r["description"], _f(r["direct"]), _f(r["indirect"]), _f(r["total"]),
                r["route"]))
    return out


@lru_cache(maxsize=1)
def _benchmarks() -> dict[str, list[Benchmark]]:
    out: dict[str, list[Benchmark]] = {}
    with _ref_file("benchmarks.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["cn_code"], []).append(Benchmark(
                r["cn_code"], r["description"], _f(r["col_a"]), r["col_a_route"], _f(r["col_b"]), r["col_b_route"]))
    return out


def clean_cn(cn: str) -> str:
    return "".join(ch for ch in str(cn) if ch.isdigit())


def find_default(country: str, cn: str) -> DefaultValue:
    """Default value row for a CN code: the longest published code that the CN code starts with.

    Published rows are at 4-, 6- or 8-digit level. A shorter code than the table needs (e.g. "7207"
    when the table splits 7207 into sub-codes with different values) is refused rather than guessed.
    """
    code = clean_cn(cn)
    rows = _defaults().get(country.lower())
    if not rows:
        raise ReferenceError_(f"No default values published for country '{country}'.")
    hits = [r for r in rows if code.startswith(r.cn_code)]
    if hits:
        return max(hits, key=lambda r: len(r.cn_code))
    finer = [r for r in rows if r.cn_code.startswith(code)]
    values = {(r.direct, r.route) for r in finer}
    if len(values) == 1:
        return finer[0]
    if finer:
        raise ReferenceError_(
            f"CN {cn} is split into sub-codes with different default values for {country} "
            f"({', '.join(sorted({r.cn_code for r in finer}))}); give the full 8-digit CN code.")
    raise ReferenceError_(f"CN {cn} has no published default value for {country}.")


def default_see(country: str, cn: str) -> Q:
    dv = find_default(country, cn)
    if dv.direct is None:
        raise ReferenceError_(f"Default value for CN {cn}, {country} is not published ('-').")
    return Q.published(f"EU default SEE (direct), {country}, CN {dv.cn_code}", dv.direct, "tCO2e/t",
                       DV_TITLE, f"{country}, CN {dv.cn_code}, route {dv.route or 'n/a'}",
                       key="default_see")


def benchmark_rows(cn: str) -> list[Benchmark]:
    code = clean_cn(cn)
    rows = _benchmarks().get(code[:8])
    if not rows:
        raise ReferenceError_(f"No CBAM benchmark published for CN {cn} (8-digit code needed).")
    return rows


def benchmark(cn: str, column: str, route: Optional[str], year: Optional[int] = None) -> Q:
    """Benchmark value from Column A (process, used with actual data) or B (whole chain, with defaults).

    Route letters in the table pick the production route; a suffix (1) applies to 2026-27 and (2) to
    2028-30, chosen from ``year`` (the earlier period when no year is given).
    """
    import re
    rows = benchmark_rows(cn)
    col = column.upper()
    pairs = [(getattr(r, f"col_{col.lower()}"), getattr(r, f"col_{col.lower()}_route")) for r in rows]
    pairs = [(v, rt) for v, rt in pairs if v is not None]
    if not pairs:
        raise ReferenceError_(f"No Column {col} benchmark for CN {cn}.")
    letters = lambda rt: re.findall(r"\(([A-Z])\)", rt or "")
    period = lambda rt: (re.findall(r"\((\d)\)", rt or "") or [None])[0]
    want = route.strip("()") if route else None
    routed = [p for p in pairs if letters(p[1])]
    if routed:
        match = [p for p in routed if want and want in letters(p[1])]
        if not match:
            raise ReferenceError_(
                f"Column {col} benchmark for CN {cn} depends on the production route "
                f"({', '.join(p[1] for p in routed)}); route {route or 'not given'} does not match.")
        pairs = match
    timed = [p for p in pairs if period(p[1])]
    if timed:
        want_period = "2" if (year or 2026) >= 2028 else "1"
        pairs = [p for p in timed if period(p[1]) == want_period] or timed
    value, rt = pairs[0]
    return Q.published(f"Benchmark Column {col}, CN {clean_cn(cn)[:8]}{', route ' + rt if rt else ''}", value,
                       "tCO2e/t", BM_TITLE, f"CN {clean_cn(cn)[:8]} Column {col} {rt}".strip())


def year_value(table: str, year: int) -> Q:
    r = rules()[table]
    vals = r["values"]
    y = str(year)
    if y not in vals:
        last = max(vals, key=int)
        if int(y) > int(last):
            y = last
        else:
            raise ReferenceError_(f"No {table} value for {year}.")
    labels = {"cbam_factor": ("CBAM factor", "fraction"), "cscf": ("Cross-sectoral correction factor", "factor"),
              "default_markup": ("Mark-up on default values", "fraction")}
    label, unit = labels[table]
    return Q.published(f"{label} {year}", vals[y], unit, r["source"], key=table)


def certificate_price(quarter: str) -> Q:
    r = rules()["certificate_price_eur"]
    if quarter not in r["values"]:
        pending = r.get("pending", {}).get(quarter)
        raise ReferenceError_(
            f"No official CBAM certificate price for {quarter}" + (f" yet ({pending})." if pending else "."))
    return Q.published(f"CBAM certificate price {quarter}", r["values"][quarter], "EUR/tCO2e", r["source"],
                       key="certificate_price")


def fuel(fuel_type: str) -> dict:
    f = rules()["fuels"].get(fuel_type)
    if f is None:
        raise ReferenceError_(f"No standard factors for fuel '{fuel_type}'. Enter NCV and emission factor.")
    return f


def fuel_ncv(fuel_type: str) -> Q:
    f = fuel(fuel_type)
    return Q.published(f"NCV, {f['name']} (standard)", f["ncv_gj_per_t"], "GJ/t",
                       "IPCC 2006 Vol. 2 Ch. 1", "Table 1.2")


def fuel_ef(fuel_type: str) -> Q:
    f = fuel(fuel_type)
    return Q.published(f"Emission factor, {f['name']} (standard)", f["ef_t_per_tj"], "tCO2/TJ",
                       "IPCC 2006 Vol. 2 Ch. 1", "Table 1.4")
