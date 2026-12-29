"""CBAM cost of one shipment of any CBAM good (all sectors), from the CN code and the origin country.

This is the quick path: the exporter (or a buyer) types a CN code, tonnes and, if it has one, the
specific embedded emissions (SEE) of the good from an operator's emissions report. The full factory
calculation (``calculate.py``) works the SEE out from bills; this module only prices it.

Rules (definitive period, from 1 January 2026):

    sector                from the CN code (Reg. 2023/956 Annex I)
    emissions counted     direct only for iron and steel, aluminium and hydrogen (Annex II);
                          direct + indirect for cement and fertilisers
    default value         country value from Impl. Reg. 2025/2621 Annex I; where the country has none,
                          the highest default value (Annex IV)
    mark-up on default    10 % 2026, 20 % 2027, 30 % from 2028; fertilisers 1 %; electricity none
    SEFA (free alloc.)    CBAM factor x CSCF x benchmark (Impl. Reg. 2025/2620)
                          defaults: Column B for the route the default value names
                          actual SEE: Column B for the route the operator states (an estimate: the exact
                          figure is Column A + precursors' benchmarks, which needs the full communication)
                          route suffix (1) applies to 2026-27, (2) to 2028-30
    carbon price paid     deducted as (price paid per tCO2e x SEE) / certificate price (Art. 9)
    certificates per t    max(0, SEE - SEFA - deduction)
    cost                  certificates x certificate price
    de minimis            importers bringing in no more than 50 t a year in total are exempt
                          (not for hydrogen and electricity) (Art. 2a)

Every figure carries the step that produced it, so a page can show the working.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

from . import reference as ref

HIGHEST = "Highest (Annex IV)"

ROUTE_LABELS = {
    "A": "grey clinker",
    "B": "white clinker",
    "C": "blast furnace / basic oxygen furnace (integrated)",
    "D": "direct reduced iron (sponge iron) + electric or induction furnace",
    "E": "scrap + electric or induction furnace",
    "F": "alloy steel, route F",
    "G": "alloy steel, route G",
    "H": "alloy steel, route H",
    "J": "alloy steel, route J",
    "K": "primary aluminium (smelter)",
    "L": "secondary aluminium (scrap remelting)",
}


class EstimateError(ValueError):
    pass


@dataclass
class Step:
    label: str
    working: str
    value: float
    unit: str
    source: str = ""


@dataclass
class Scenario:
    key: str                     # "defaults" | "actual"
    title: str
    see_direct: float
    see_indirect: float
    see: float                   # emissions that count for CBAM
    sefa: float
    deduction: float
    certificates_per_t: float
    cost_per_t: float
    cost_total: float
    certificates_total: float
    route: str
    steps: list[Step] = field(default_factory=list)


@dataclass
class Estimate:
    cn_code: str
    description: str
    sector: str
    country: str
    default_from: str            # the country, or HIGHEST
    tonnes: float
    year: int
    quarter: str
    price: float
    price_source: str
    markup: float
    cbam_factor: float
    cscf: float
    indirect_counted: bool
    defaults: Scenario
    actual: Optional[Scenario]
    actual_verified: bool
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def saving_total(self) -> Optional[float]:
        return None if self.actual is None else self.defaults.cost_total - self.actual.cost_total

    @property
    def best(self) -> Scenario:
        return self.actual or self.defaults


# --------------------------------------------------------------------------- lookups


def sector_of(cn: str) -> str:
    code = ref.clean_cn(cn)
    best, best_len = None, 0
    for sector, prefixes in ref.rules()["sectors"]["cn_prefixes"].items():
        for p in prefixes:
            if code.startswith(p) and len(p) > best_len:
                best, best_len = sector, len(p)
    if best is None:
        raise EstimateError(f"CN {cn} is not a CBAM good (Reg. 2023/956 Annex I covers cement, fertilisers, "
                            "aluminium, hydrogen, iron and steel and electricity).")
    return best


@lru_cache(maxsize=1)
def _catalogue() -> list[tuple[str, str, str]]:
    """Every good in the default-value tables: (CN code, description, sector), from Annex IV (all goods)."""
    import csv
    out = []
    with ref._ref_file("default_values.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["country"] == HIGHEST:
                out.append((r["cn_code"], r["description"], r["sector"]))
    return out


def search_goods(query: str, limit: int = 25) -> list[dict]:
    """Goods whose CN code starts with the digits typed, or whose description contains every word typed."""
    q = query.strip().lower()
    if not q:
        return []
    digits = ref.clean_cn(q)
    words = [w for w in re.split(r"\W+", q) if w and not w.isdigit()]
    hits = []
    for cn, desc, sector in _catalogue():
        d = desc.lower()
        if (digits and cn.startswith(digits)) or (words and all(w in d for w in words)):
            hits.append({"cn_code": cn, "description": desc, "sector": sector})
        if len(hits) >= limit:
            break
    return hits


@lru_cache(maxsize=1)
def countries() -> list[str]:
    return sorted({c.country for rows in ref._defaults().values() for c in rows} - {HIGHEST})


def _year_rule(table: dict, year: int) -> float:
    ys = sorted(int(y) for y in table if not y.startswith("_"))
    pick = max([y for y in ys if y <= year], default=ys[0])
    return table[str(pick)]


def markup(sector: str, year: int) -> float:
    return _year_rule(ref.rules()["sectors"]["default_markup"][sector], year)


def _parse_route(rt: str) -> tuple[list[str], Optional[int]]:
    letters = re.findall(r"\(([A-Z])\)", rt or "")
    period = re.findall(r"\((\d)\)", rt or "")
    return letters, (int(period[0]) if period else None)


def _period_for(year: int) -> int:
    for key, (lo, hi) in ((k, v) for k, v in ref.rules()["benchmark_periods"].items() if not k.startswith("_")):
        if lo <= year <= hi:
            return int(key.strip("()"))
    return 2 if year > 2027 else 1


def benchmark_for(cn: str, column: str, route: str, year: int) -> tuple[float, str]:
    """Benchmark value and the row label, choosing the route letter and the period for the year."""
    code = ref.clean_cn(cn)
    rows = ref._benchmarks().get(code[:8])
    if not rows:
        groups = {k: rs for k, rs in ref._benchmarks().items() if k.startswith(code)}
        shapes = {tuple(sorted(repr((r.col_a, r.col_a_route, r.col_b, r.col_b_route)) for r in rs)) for rs in groups.values()}
        if len(shapes) == 1:          # every sub-heading has the same benchmarks: no need to ask
            rows = next(iter(groups.values()))
        else:
            subs = ", ".join(sorted(groups)[:12]) or "none published"
            raise EstimateError(f"Give the full 8-digit CN code: the benchmark for CN {cn} depends on the "
                                f"sub-heading ({subs}).")
    col = column.upper()
    pairs = [(getattr(r, f"col_{col.lower()}"), getattr(r, f"col_{col.lower()}_route")) for r in rows]
    pairs = [(v, rt) for v, rt in pairs if v is not None]
    if not pairs:
        raise EstimateError(f"No Column {col} benchmark published for CN {cn}.")
    want, _ = _parse_route(route)
    lettered = [p for p in pairs if _parse_route(p[1])[0]]
    if lettered:
        match = [p for p in lettered if set(_parse_route(p[1])[0]) & set(want)]
        if not match:
            opts = sorted({l for p in lettered for l in _parse_route(p[1])[0]})
            raise EstimateError(f"The benchmark for CN {cn} depends on the production route "
                                f"({', '.join(opts)}); choose one of these routes.")
        pairs = match
    period = _period_for(year)
    timed = [p for p in pairs if _parse_route(p[1])[1] is not None]
    if timed:
        pairs = [p for p in timed if _parse_route(p[1])[1] == period] or timed
    value, rt = pairs[0]
    return value, f"Column {col}, CN {code[:8]}{(' ' + rt) if rt else ''}"


def routes_for(cn: str) -> list[dict]:
    """Production routes the benchmark table distinguishes for this good (empty if it does not depend on route)."""
    code = ref.clean_cn(cn)
    rows = ref._benchmarks().get(code[:8], [])
    letters = sorted({l for r in rows for l in _parse_route(r.col_b_route)[0]})
    return [{"code": l, "label": ROUTE_LABELS.get(l, f"route {l}")} for l in letters]


def default_row(country: str, cn: str) -> tuple[ref.DefaultValue, str, list[str]]:
    notes = []
    try:
        dv = ref.find_default(country, cn)
        if dv.total is not None or dv.direct is not None:
            return dv, country, notes
        notes.append(f"No default value is published for {country} for CN {dv.cn_code} ('-'), so the highest default "
                     "value (Annex IV) is used.")
    except ref.ReferenceError_ as e:
        if "split into sub-codes" in str(e):
            raise EstimateError(str(e))
        notes.append(f"No default value is published for {country} for CN {cn}, so the highest default value "
                     "(Annex IV) is used.")
    try:
        dv = ref.find_default(HIGHEST, cn)
    except ref.ReferenceError_ as e:
        raise EstimateError(str(e).replace(HIGHEST, "any country"))
    return dv, HIGHEST, notes


def certificate_price(quarter: str) -> tuple[float, str, Optional[str]]:
    """Official price for the quarter, or the latest published one with a warning."""
    r = ref.rules()["certificate_price_eur"]
    vals = r["values"]
    if quarter in vals:
        return vals[quarter], f"Commission, CBAM certificate price {quarter}", None
    latest = max(vals)
    pending = r.get("pending", {}).get(quarter, "")
    return (vals[latest], f"Commission, CBAM certificate price {latest} (latest published)",
            f"No official price for {quarter} yet{' (' + pending + ')' if pending else ''}; the latest published "
            f"price ({latest}, EUR {vals[latest]:.2f}) is used. Prices from 2027 are weekly averages of EU ETS auctions.")


# --------------------------------------------------------------------------- the estimate


def estimate(cn_code: str, tonnes: float, country: str = "India", year: int = 2026, quarter: Optional[str] = None,
             price: Optional[float] = None, actual_direct: Optional[float] = None,
             actual_indirect: Optional[float] = None, actual_route: Optional[str] = None,
             actual_verified: bool = False, carbon_price_paid: float = 0.0,
             annual_tonnes_all_goods: Optional[float] = None) -> Estimate:
    code = ref.clean_cn(cn_code)
    if len(code) < 4:
        raise EstimateError("Enter a CN code of at least 4 digits, e.g. 7214 20 00.")
    if tonnes is None or tonnes <= 0:
        raise EstimateError("Enter the tonnes in the shipment.")
    sector = sector_of(code)
    if sector == "Electricity":
        raise EstimateError("Electricity is priced per MWh with its own default values (Annex III of Impl. Reg. "
                            "2025/2621) and has no free allocation adjustment; it is not covered here.")
    rules = ref.rules()
    indirect_counted = rules["sectors"]["indirect_counted"][sector]
    quarter = quarter or f"{year}-Q1"
    warnings: list[str] = []
    if price is None:
        price, price_src, warn = certificate_price(quarter)
        if warn:
            warnings.append(warn)
    else:
        price_src = "entered by you"
    mk = markup(sector, year)
    cf = ref.year_value("cbam_factor", year).value
    cscf = ref.year_value("cscf", year).value
    dv, default_from, notes = default_row(country, code)
    desc = dv.description

    def price_steps(see: float, sefa: float, route_label: str, steps: list[Step]) -> tuple[float, float, float]:
        ded = carbon_price_paid * see / price if carbon_price_paid else 0.0
        if carbon_price_paid:
            steps.append(Step("Deduction for carbon price paid in origin", f"{carbon_price_paid:.2f} x {see:.4f} / "
                              f"{price:.2f}", ded, "certificates/t", "Reg. 2023/956 Art. 9"))
        certs = max(0.0, see - sefa - ded)
        steps.append(Step("Certificates per tonne", f"max(0, {see:.4f} - {sefa:.4f}"
                          + (f" - {ded:.4f}" if ded else "") + ")", certs, "certificates/t"))
        cost = certs * price
        steps.append(Step("CBAM cost per tonne", f"{certs:.4f} x EUR {price:.2f}", cost, "EUR/t", price_src))
        return ded, certs, cost

    # ---- scenario 1: EU default values
    steps: list[Step] = []
    if default_from == HIGHEST:
        base_direct, base_indirect = None, None
        base = dv.total
        steps.append(Step("Highest default value (Annex IV)", f"CN {dv.cn_code}", base, "tCO2e/t",
                          "Impl. Reg. 2025/2621 Annex IV (as corrected by 2026/1740)"))
    else:
        base_direct = dv.direct or 0.0
        base_indirect = dv.indirect or 0.0
        base = (base_direct + base_indirect) if indirect_counted else base_direct
        steps.append(Step(f"Default value, {country}, direct", f"CN {dv.cn_code}", base_direct, "tCO2e/t",
                          "Impl. Reg. 2025/2621 Annex I (as corrected by 2026/1740)"))
        if indirect_counted:
            steps.append(Step(f"Default value, {country}, indirect", f"CN {dv.cn_code}", base_indirect, "tCO2e/t",
                              "Impl. Reg. 2025/2621 Annex I; indirect emissions count for cement and fertilisers"))
    see_def = base * (1 + mk)
    steps.append(Step(f"Default SEE with the {year} mark-up", f"{base:.4f} x (1 + {mk:.2f})", see_def, "tCO2e/t",
                      "Impl. Reg. 2025/2621 mark-up"))
    route_def = dv.route
    bm_def, bm_label = benchmark_for(code, "B", route_def, year)
    sefa_def = cf * cscf * bm_def
    steps.append(Step("Free allocation adjustment (SEFA)", f"CBAM factor {cf} x CSCF {cscf} x benchmark {bm_def} "
                      f"({bm_label})", sefa_def, "tCO2e/t", "Impl. Reg. 2025/2620; Dir. 2003/87 Art. 10a(1a)"))
    ded, certs, cost = price_steps(see_def, sefa_def, route_def, steps)
    split = (base_direct * (1 + mk), (base_indirect if indirect_counted else 0.0) * (1 + mk)) \
        if base_direct is not None else (see_def, 0.0)
    defaults = Scenario("defaults", "EU default values", split[0], split[1], see_def, sefa_def, ded, certs, cost,
                        cost * tonnes, certs * tonnes, route_def, steps)

    # ---- scenario 2: the operator's own (actual) data
    actual = None
    if actual_direct is not None:
        if actual_direct < 0 or (actual_indirect or 0) < 0:
            raise EstimateError("Embedded emissions cannot be negative.")
        steps = [Step("Actual SEE, direct (operator's data)", "entered", actual_direct, "tCO2e/t",
                      "verified emissions report" if actual_verified else "not yet verified")]
        ind = 0.0
        if indirect_counted:
            if actual_indirect is None:
                ind = (base_indirect if base_indirect is not None else 0.0) * (1 + mk)
                warnings.append("No actual indirect emissions entered: the default indirect value (with mark-up) is "
                                "used for the actual scenario.")
                steps.append(Step("Indirect emissions (default, with mark-up)", f"{base_indirect or 0:.4f} x (1 + {mk:.2f})",
                                  ind, "tCO2e/t", "Impl. Reg. 2025/2621"))
            else:
                ind = actual_indirect
                steps.append(Step("Actual SEE, indirect (operator's data)", "entered", ind, "tCO2e/t"))
        see_act = actual_direct + ind
        route_act = f"({actual_route.strip('()')})" if actual_route else route_def
        bm_act, bm_label = benchmark_for(code, "B", route_act, year)
        sefa_act = cf * cscf * bm_act
        steps.append(Step("Free allocation adjustment (SEFA)", f"{cf} x {cscf} x benchmark {bm_act} ({bm_label})",
                          sefa_act, "tCO2e/t", "Impl. Reg. 2025/2620 (estimate: Column B for the stated route)"))
        ded, certs, cost = price_steps(see_act, sefa_act, route_act, steps)
        actual = Scenario("actual", "Your verified data" if actual_verified else "Your data (not yet verified)",
                          actual_direct, ind, see_act, sefa_act, ded, certs, cost, cost * tonnes, certs * tonnes,
                          route_act, steps)
        if not actual_verified:
            warnings.append("Your own figure counts for the EU buyer only once an accredited verifier has verified "
                            "it. Until then the buyer's declarant must use the default values.")
        if see_act > see_def:
            warnings.append("Your figure is higher than the default value with mark-up: check it.")

    if rules["sectors"]["de_minimis_applies"][sector]:
        notes.append("De minimis: an EU importer bringing in no more than 50 t of CBAM goods in a year (all sectors "
                     "together, hydrogen and electricity excluded) pays nothing and needs no authorisation.")
        if annual_tonnes_all_goods is not None and annual_tonnes_all_goods <= 50:
            warnings.append("The buyer's yearly imports you entered are within the 50 t de minimis threshold: no "
                            "CBAM cost if that stays true for the whole year.")
    notes.append(rules["deadlines"]["first_declaration"] + ".")
    return Estimate(code, desc, sector, country, default_from, tonnes, year, quarter, price, price_src, mk, cf, cscf,
                    indirect_counted, defaults, actual, actual_verified, warnings, notes)


def cost_path(est: Estimate, years=range(2026, 2035)) -> list[dict]:
    """CBAM cost per tonne each year to 2034 at the same certificate price (factor falls, mark-up rises)."""
    out = []
    for y in years:
        e = estimate(est.cn_code, 1.0, est.country, y, f"{y}-Q1", est.price,
                     est.actual.see_direct if est.actual else None,
                     est.actual.see_indirect if est.actual and est.indirect_counted else None,
                     est.actual.route if est.actual else None, est.actual_verified)
        out.append({"year": y, "defaults": e.defaults.cost_per_t, "actual": e.actual.cost_per_t if e.actual else None,
                    "cbam_factor": e.cbam_factor, "markup": e.markup})
    return out
