"""The CBAM calculation: from bills to specific embedded emissions (SEE), free allocation and cost.

Method (definitive period, iron and steel; Guidance No. 3 eq. 55-63, Impl. Reg. 2025/2547 and 2025/2620):

    fuel emissions      = AD [t] x NCV [GJ/t] / 1000 x EF [tCO2/TJ] x OxF
    process emissions   = material [t] x carbon fraction x 44/12
    DirEm               = sum of the above for source streams inside the production process
    AttrEm              = max(0, DirEm + imported heat - exported heat - on-site power emissions)
    AL                  = good output in the period [t]
    ae                  = AttrEm / AL                                (own specific attributed emissions)
    m_i                 = M_i / AL                                   (t precursor per t good)
    SEE                 = ae + sum(m_i x SEE_i)                      (complex good)

Three scenarios are always worked out so the factory can see what actual data is worth:

    1. defaults        the EU buyer uses the default value for the good (with the year's mark-up)
    2. own_default     factory's own verified data, precursor at its default value
    3. actual          factory's own data and the precursor supplier's data (default where missing)

Free allocation adjustment per tonne (SEFA) and certificates:

    defaults:   SEFA = CF x CSCF x BM_B(good, route of the default value)
    actual:     SEFA = CF x CSCF x BM_A(good) + sum(m_i x CF x CSCF x BM_i)
                BM_i = BM_B(precursor, default route) when the precursor is at default,
                       the supplier's own benchmark (BM_A for its route) when it has actual data
    certificates per t = max(0, SEE - SEFA - carbon price paid deduction)
    cost = certificates x certificate price
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean
from typing import Optional

from . import reference as ref
from .model import FuelStream, Precursor, ProcessMaterial, ProductionProcess, ReportInputs, Value
from .trace import Q, Source, calc, total

SCENARIOS = ("defaults", "own_default", "actual")
SCENARIO_LABELS = {
    "defaults": "1. EU default values",
    "own_default": "2. Own data + default precursor",
    "actual": "3. Own data + supplier's data",
}


class CalculationError(ValueError):
    pass


# --------------------------------------------------------------------------- results


@dataclass
class FuelResult:
    name: str
    fuel_type: str
    consumed_t: Q
    ncv: Q
    ef: Q
    oxf: Q
    energy_gj: Q
    emissions: Q
    inside_boundary: bool


@dataclass
class PrecursorResult:
    name: str
    cn_code: str
    consumed_t: Q
    specific_mass: Q
    default_see: Q                 # published value, no mark-up
    default_see_used: Q            # with mark-up if switched on
    actual_see: Optional[Q]
    actual_verified: bool
    supplier: Optional[str]
    bm_default: Q                  # Column B for the default route
    bm_actual: Q                   # benchmark used when the supplier's data is used


@dataclass
class ScenarioResult:
    scenario: str
    cn_code: str
    see: Q
    sefa: Q
    carbon_price_deduction: Q
    certificates_per_t: Q
    certificate_price: Q
    cost_eur_per_t: Q
    cost_inr_per_t: Q
    uses_defaults_for: list[str] = field(default_factory=list)
    requires_verification: list[str] = field(default_factory=list)


@dataclass
class ShipmentResult:
    cn_code: str
    tonnes: float
    quarter: str
    buyer: str
    certificate_price: Q
    certificates: dict[str, float]
    cost_eur: dict[str, float]
    price_note: Optional[str] = None


@dataclass
class ProcessResult:
    name: str
    fuels: list[FuelResult]
    process_emissions: list[Q]
    direct_emissions: Q
    attributed_emissions: Q
    activity_level: Q
    activity_by_good: dict[str, Q]
    own_specific: Q
    precursors: list[PrecursorResult]
    electricity_mwh: Q
    electricity_kwh_per_t: Q
    see: dict[str, Q]                                    # own_default / actual (same for all goods)
    scenarios: dict[str, dict[str, ScenarioResult]]      # cn -> scenario -> result
    projection: dict[str, dict[int, dict[str, float]]]   # cn -> year -> scenario -> EUR/t


@dataclass
class CalculationResult:
    inputs: ReportInputs
    processes: list[ProcessResult]
    shipments: list[ShipmentResult]
    reference_price: Q
    warnings: list[str] = field(default_factory=list)

    def process_for(self, cn: str) -> ProcessResult:
        for p in self.processes:
            if cn in p.scenarios:
                return p
        raise KeyError(cn)

    def all_quantities(self) -> list[Q]:
        seen: dict[int, Q] = {}
        roots: list[Q] = [self.reference_price]
        for p in self.processes:
            roots += [p.attributed_emissions, p.activity_level, p.own_specific, p.electricity_kwh_per_t]
            roots += list(p.see.values())
            for per_cn in p.scenarios.values():
                for s in per_cn.values():
                    roots += [s.see, s.sefa, s.certificates_per_t, s.cost_eur_per_t, s.cost_inr_per_t]
        for r in roots:
            for q in r.walk():
                seen.setdefault(q.id, q)
        return list(seen.values())


# --------------------------------------------------------------------------- building blocks


_MASS = {"t": 1.0, "mt": 1.0, "tonne": 1.0, "tonnes": 1.0, "kg": 0.001, "kgs": 0.001, "qtl": 0.1}


def _to_tonnes(val: Value, what: str, density: Optional[Q] = None) -> Q:
    q = val.q(what)
    u = val.unit.strip().lower()
    if u in _MASS:
        if _MASS[u] == 1.0:
            q.unit = "t"
            return q
        return calc(f"{q.label} in t", "t", f"{val.unit} x {_MASS[u]}", lambda x: x * _MASS[u], x=q)
    if u in ("kl", "l", "ltr", "litre", "sm3", "scm", "nm3", "m3"):
        if density is None:
            raise CalculationError(f"{what}: quantity in {val.unit} needs a density to convert to tonnes.")
        scale = 0.001 if u in ("l", "ltr", "litre") else 1.0
        return calc(f"{q.label} in t", "t", f"{val.unit} x density", lambda x, d: x * scale * d, x=q, d=density)
    raise CalculationError(f"{what}: unknown unit '{val.unit}'.")


def consumed(name: str, purchases: list[Value], opening: Optional[Value], closing: Optional[Value],
             density: Optional[Q] = None, key: Optional[str] = None) -> Q:
    """Quantity used in the period: opening stock + received - closing stock (Guidance 3, activity data)."""
    received = total(f"{name} received", "t", [_to_tonnes(p, f"{name} received", density) for p in purchases])
    if opening is None and closing is None:
        received.label = f"{name} consumed"
        received.key = key
        received.note = "No stock register entered: purchases taken as consumption."
        return received
    op = _to_tonnes(opening, f"{name} opening stock", density) if opening else Q.input(
        f"{name} opening stock", 0.0, "t", "assumption", note="not entered")
    cl = _to_tonnes(closing, f"{name} closing stock", density) if closing else Q.input(
        f"{name} closing stock", 0.0, "t", "assumption", note="not entered")
    return calc(f"{name} consumed", "t", "opening stock + received - closing stock",
                lambda o, r, c: o + r - c, key=key, o=op, r=received, c=cl)


def _ncv(f: FuelStream) -> Q:
    if not f.ncv_lab:
        return ref.fuel_ncv(f.fuel_type)
    conv = ref.rules()["kcal_to_gj_per_t"]
    k = Q.published("kcal/kg to GJ/t", conv["value"], "GJ/t per kcal/kg", conv["source"])
    parts = []
    for i, lab in enumerate(f.ncv_lab):
        q = lab.q(f"{f.name or f.fuel_type} NCV, lab report {i + 1}")
        u = lab.unit.lower().replace(" ", "")
        if u in ("kcal/kg",):
            parts.append(calc(f"{q.label} in GJ/t", "GJ/t", "kcal/kg x 0.0041868", lambda x, k: x * k, x=q, k=k))
        elif u in ("gj/t", "mj/kg"):
            q.unit = "GJ/t"
            parts.append(q)
        else:
            raise CalculationError(f"NCV unit '{lab.unit}' not understood (use kcal/kg or GJ/t).")
    inputs = {f"report {i + 1}": p for i, p in enumerate(parts)}
    return Q(label=f"NCV, {f.name or f.fuel_type} (mean of {len(parts)} lab reports)",
             value=mean(p.value for p in parts), unit="GJ/t", basis="calculated",
             formula="simple average of lab reports", inputs=inputs)


def fuel_result(f: FuelStream) -> FuelResult:
    name = f.name or ref.fuel(f.fuel_type)["name"]
    density = None
    if f.density_t_per_unit is not None:
        density = f.density_t_per_unit.q(f"{name} density")
    else:
        fd = ref.fuel(f.fuel_type)
        d = fd.get("density_t_per_kl") or fd.get("density_t_per_sm3")
        if d:
            density = Q.assumption(f"{name} density (typical)", d, "t per unit",
                                   "Typical density; replace with the value on the supplier's invoice or test report.")
    ad = consumed(name, f.purchases, f.opening_stock, f.closing_stock, density)
    ncv = _ncv(f)
    ef = f.emission_factor.q(f"{name} emission factor") if f.emission_factor else ref.fuel_ef(f.fuel_type)
    oxf = (f.oxidation_factor.q(f"{name} oxidation factor") if f.oxidation_factor else
           Q.published("Oxidation factor", 1.0, "fraction", "Impl. Reg. (EU) 2025/2547 monitoring rules",
                       "default 1 (conservative)"))
    energy = calc(f"{name} energy", "GJ", "AD x NCV", lambda a, n: a * n, a=ad, n=ncv)
    em = calc(f"{name} emissions", "tCO2", "energy / 1000 x EF x OxF", lambda e, ef, o: e / 1000 * ef * o,
              e=energy, ef=ef, o=oxf)
    return FuelResult(name, f.fuel_type, ad, ncv, ef, oxf, energy, em, f.inside_boundary)


def material_emissions(m: ProcessMaterial) -> Q:
    mass = consumed(m.name, m.purchases, m.opening_stock, m.closing_stock)
    c = m.carbon_fraction.q(f"{m.name} carbon fraction")
    f = Q.published("CO2 per t carbon", ref.rules()["co2_per_c"]["value"], "tCO2/tC", "44/12")
    return calc(f"{m.name} process emissions", "tCO2", "mass x carbon fraction x 44/12",
                lambda m, c, f: m * c * f, m=mass, c=c, f=f)


def _opt(val: Optional[Value], label: str) -> Q:
    return val.q(label) if val else Q.input(label, 0.0, "tCO2", "user", note="none entered")


# --------------------------------------------------------------------------- main


def _default_route(country: str, cn: str) -> str:
    return ref.find_default(country, cn).route.strip("()") or None


def _markup(year: int) -> Q:
    return ref.year_value("default_markup", year)


def calculate(inputs: ReportInputs) -> CalculationResult:
    s = inputs.settings
    year = s.year
    country = inputs.installation.country
    warnings: list[str] = []

    if s.certificate_price is not None:
        ref_price = s.certificate_price.q("CBAM certificate price used", key="certificate_price")
    else:
        prices = ref.rules()["certificate_price_eur"]["values"]
        latest = max((q for q in prices if q.startswith(str(year))), default=None)
        if latest is None:
            raise CalculationError(f"No certificate price published for {year}; enter one in settings.")
        ref_price = ref.certificate_price(latest)
        ref_price.label = f"CBAM certificate price used ({latest}, latest published)"
    fx = s.eur_inr.q("EUR to INR")
    cp_paid = s.carbon_price_paid_eur_per_t.q("Carbon price effectively paid (Art. 9)")
    cf = ref.year_value("cbam_factor", year)
    cscf = ref.year_value("cscf", year)
    mk = _markup(year)
    mk_switch = Q.assumption("Apply mark-up to precursor defaults (1 = yes)", 1.0 if s.markup_on_precursor_defaults else 0.0,
                             "switch", "Reading of Impl. Reg. 2025/2621 and Guidance No. 3; verify with your verifier.")

    processes = []
    for p in inputs.processes:
        processes.append(_process(p, country, year, ref_price, fx, cp_paid, cf, cscf, mk, mk_switch,
                                  s.markup_on_precursor_defaults, warnings))

    shipments = []
    for sh in inputs.shipments:
        try:
            proc = next(pr for pr in processes if sh.cn_code in pr.scenarios)
        except StopIteration:
            raise CalculationError(f"Shipment of CN {sh.cn_code}: no production process makes this good.")
        note = None
        if s.certificate_price is not None:
            price = ref_price
        else:
            try:
                price = ref.certificate_price(sh.quarter)
            except ref.ReferenceError_ as e:
                price = ref_price
                note = f"{e} Using {ref_price.label} for now."
                warnings.append(f"Shipment {sh.reference or sh.quarter}: {note}")
        certs, cost = {}, {}
        for sc, r in proc.scenarios[sh.cn_code].items():
            certs[sc] = r.certificates_per_t.value * sh.tonnes
            cost[sc] = certs[sc] * price.value
        shipments.append(ShipmentResult(sh.cn_code, sh.tonnes, sh.quarter, sh.buyer, price, certs, cost, note))

    return CalculationResult(inputs, processes, shipments, ref_price, warnings)


def _process(p: ProductionProcess, country: str, year: int, price: Q, fx: Q, cp_paid: Q, cf: Q, cscf: Q, mk: Q,
             mk_switch: Q, markup_on_prec: bool, warnings: list[str]) -> ProcessResult:
    if not p.goods:
        raise CalculationError(f"{p.name}: no goods.")
    fuels = [fuel_result(f) for f in p.fuels]
    inside = [f.emissions for f in fuels if f.inside_boundary]
    proc_em = [material_emissions(m) for m in p.process_materials]
    direm = total("Direct emissions of the production process (DirEm)", "tCO2", inside + proc_em, key="direct_emissions")
    attr = calc("Attributed emissions (AttrEm)", "tCO2", "max(0, DirEm + imported heat - exported heat - on-site power)",
                lambda d, hi, he, op: max(0.0, d + hi - he - op), key="attributed_emissions",
                d=direm, hi=_opt(p.imported_heat_tco2, "Imported measurable heat"),
                he=_opt(p.exported_heat_tco2, "Exported measurable heat"),
                op=_opt(p.onsite_power_tco2, "Emissions of on-site electricity production"))

    by_good = {g.cn_code: total(f"Output of CN {g.cn_code}", "t", [_to_tonnes(x, f"{g.description or g.cn_code} output")
                                                                   for x in g.production]) for g in p.goods}
    al = total("Activity level (good output)", "t", list(by_good.values()), key="activity_level") \
        if len(by_good) > 1 else next(iter(by_good.values()))
    al.key = "activity_level"
    if al.value <= 0:
        raise CalculationError(f"{p.name}: activity level is zero; production register needed.")
    ae = calc("Own specific attributed emissions (ae)", "tCO2/t", "AttrEm / AL", lambda a, l: a / l,
              key="own_specific", a=attr, l=al)
    elec = total("Electricity consumed (information)", "MWh", [e.q("Electricity") for e in p.electricity])
    kwh_t = calc("Electricity per t of good", "kWh/t", "MWh x 1000 / AL", lambda e, l: e * 1000 / l, e=elec, l=al)

    precs = [_precursor(pr, al, year, mk, mk_switch) for pr in p.precursors]

    see_own_default = _see("SEE, own data + default precursor", ae, precs, use_actual=False, key="see_own_default")
    see_actual = _see("SEE, own data + supplier data", ae, precs, use_actual=True, key="see_actual")

    scenarios: dict[str, dict[str, ScenarioResult]] = {}
    projection: dict[str, dict[int, dict[str, float]]] = {}
    for g in p.goods:
        cn = g.cn_code
        dv = ref.default_see(country, cn)
        see_def = calc(f"SEE, EU default for CN {ref.clean_cn(cn)} incl. mark-up", "tCO2e/t",
                       "default x (1 + mark-up)", lambda d, m: d * (1 + m), key="see_defaults", d=dv, m=mk)
        bm_b_good = ref.benchmark(cn, "B", _default_route(country, cn), year)
        bm_a_good = (p.column_a_override.q("Column A benchmark (override)") if p.column_a_override
                     else ref.benchmark(cn, "A", p.own_route, year))
        sefa_def = calc("SEFA, defaults", "tCO2e/t", "CF x CSCF x BM_B(good)", lambda c, s, b: c * s * b,
                        key="sefa", c=cf, s=cscf, b=bm_b_good)
        sefa_own_default = _sefa("SEFA, own data + default precursor", cf, cscf, bm_a_good, precs, use_actual=False)
        sefa_actual = _sefa("SEFA, own data + supplier data", cf, cscf, bm_a_good, precs, use_actual=True)

        per = {}
        for sc, see, sefa in (("defaults", see_def, sefa_def), ("own_default", see_own_default, sefa_own_default),
                              ("actual", see_actual, sefa_actual)):
            per[sc] = _cost(sc, cn, see, sefa, price, fx, cp_paid, precs)
        scenarios[cn] = per
        projection[cn] = _project(dv.value, ae.value, precs, bm_b_good.value, bm_a_good.value, price.value,
                                  cscf.value, markup_on_prec)

    return ProcessResult(p.name, fuels, proc_em, direm, attr, al, by_good, ae, precs, elec, kwh_t,
                         {"own_default": see_own_default, "actual": see_actual}, scenarios, projection)


def _precursor(pr: Precursor, al: Q, year: int, mk: Q, mk_switch: Q) -> PrecursorResult:
    mi_t = consumed(pr.name, pr.purchases, pr.opening_stock, pr.closing_stock, key=f"precursor_consumed:{pr.name}")
    mi = calc(f"Specific mass of {pr.name} (m_i)", "t/t", "M_i / AL", lambda m, l: m / l,
              key=f"specific_mass:{pr.name}", m=mi_t, l=al)
    dv = ref.default_see(pr.country_of_origin, pr.cn_code)
    dv.label = f"EU default SEE of {pr.name} ({pr.country_of_origin}, CN {ref.clean_cn(pr.cn_code)})"
    dv_used = calc(f"{pr.name} SEE at default (with mark-up if switched on)", "tCO2e/t",
                   "default x (1 + mark-up x switch)", lambda d, m, s: d * (1 + m * s), d=dv, m=mk, s=mk_switch)
    route = _default_route(pr.country_of_origin, pr.cn_code)
    bm_def = ref.benchmark(pr.cn_code, "B", route, year)
    sup = pr.supplier
    actual = None
    bm_act = bm_def
    if sup is not None:
        actual = Q.input(f"{pr.name} SEE from supplier {sup.supplier_name}", sup.see_direct.value,
                         "tCO2e/t", "supplier",
                         *([e.to_source() for e in sup.see_direct.evidence] or
                           [Source(kind="supplier", title=sup.supplier_name,
                                   reference=sup.verification_statement_ref or "supplier communication")]),
                         note=("verified by " + sup.verifier_name) if sup.verified else "NOT verified yet")
        if sup.sefa_benchmark is not None:
            bm_act = sup.sefa_benchmark.q(f"{pr.name} benchmark reported by supplier")
        elif sup.production_route:
            bm_act = ref.benchmark(pr.cn_code, "A", sup.production_route, year)
    return PrecursorResult(pr.name, pr.cn_code, mi_t, mi, dv, dv_used, actual, bool(sup and sup.verified),
                           sup.supplier_name if sup else None, bm_def, bm_act)


def _see(label: str, ae: Q, precs: list[PrecursorResult], use_actual: bool, key: str) -> Q:
    inputs = {"ae": ae}
    parts = ["ae"]
    for i, pr in enumerate(precs):
        see_i = pr.actual_see if (use_actual and pr.actual_see is not None) else pr.default_see_used
        inputs[f"m{i + 1}"] = pr.specific_mass
        inputs[f"SEE{i + 1}"] = see_i
        parts.append(f"m{i + 1} x SEE{i + 1}")
    value = ae.value + sum(inputs[f"m{i + 1}"].value * inputs[f"SEE{i + 1}"].value for i in range(len(precs)))
    return Q(label=label, value=value, unit="tCO2e/t", basis="calculated", formula=" + ".join(parts),
             inputs=inputs, key=key)


def _sefa(label: str, cf: Q, cscf: Q, bm_a: Q, precs: list[PrecursorResult], use_actual: bool) -> Q:
    inputs = {"CF": cf, "CSCF": cscf, "BM_A(good)": bm_a}
    terms = ["BM_A(good)"]
    value_bm = bm_a.value
    for i, pr in enumerate(precs):
        bm = pr.bm_actual if (use_actual and pr.actual_see is not None) else pr.bm_default
        inputs[f"m{i + 1}"] = pr.specific_mass
        inputs[f"BM{i + 1}"] = bm
        terms.append(f"m{i + 1} x BM{i + 1}")
        value_bm += pr.specific_mass.value * bm.value
    return Q(label=label, value=cf.value * cscf.value * value_bm, unit="tCO2e/t", basis="calculated",
             formula="CF x CSCF x (" + " + ".join(terms) + ")", inputs=inputs, key="sefa")


def _cost(sc: str, cn: str, see: Q, sefa: Q, price: Q, fx: Q, cp_paid: Q, precs: list[PrecursorResult]) -> ScenarioResult:
    ded = calc("Carbon price paid deduction", "tCO2e/t", "carbon price paid / certificate price x SEE",
               lambda c, p, s: c / p * s if p else 0.0, c=cp_paid, p=price, s=see)
    certs = calc("Certificates per t", "certificates/t", "max(0, SEE - SEFA - deduction)",
                 lambda s, f, d: max(0.0, s - f - d), key="certificates_per_t", s=see, f=sefa, d=ded)
    eur = calc("CBAM cost per t", "EUR/t", "certificates x price", lambda c, p: c * p, key="cost_eur_per_t",
               c=certs, p=price)
    inr = calc("CBAM cost per t in rupees", "INR/t", "EUR/t x INR per EUR", lambda e, x: e * x, key="cost_inr_per_t",
               e=eur, x=fx)
    defaults_for, verify = [], []
    if sc == "defaults":
        defaults_for = [f"good (CN {cn})"]
    else:
        verify.append("own installation data (operator's emissions report)")
        for pr in precs:
            if sc == "own_default" or pr.actual_see is None:
                defaults_for.append(pr.name)
            elif not pr.actual_verified:
                verify.append(f"{pr.name} data from {pr.supplier} (supplier has not sent a verification statement)")
    return ScenarioResult(sc, cn, see, sefa, ded, certs, price, eur, inr, defaults_for, verify)


def _project(default_see: float, ae: float, precs: list[PrecursorResult], bm_b_good: float, bm_a_good: float,
             price: float, cscf: float, markup_on_prec: bool) -> dict[int, dict[str, float]]:
    """EUR per t for 2026-2034 at today's price and SEE (only the CBAM factor and mark-up change)."""
    out = {}
    cf_tab = ref.rules()["cbam_factor"]["values"]
    for y in range(2026, 2035):
        cf = cf_tab[str(y)]
        mk = ref.year_value("default_markup", y).value
        mkp = mk if markup_on_prec else 0.0
        s1 = max(0.0, default_see * (1 + mk) - cf * cscf * bm_b_good) * price
        see2 = ae + sum(p.specific_mass.value * p.default_see.value * (1 + mkp) for p in precs)
        bm2 = bm_a_good + sum(p.specific_mass.value * p.bm_default.value for p in precs)
        s2 = max(0.0, see2 - cf * cscf * bm2) * price
        see3 = ae + sum(p.specific_mass.value * (p.actual_see.value if p.actual_see else p.default_see.value * (1 + mkp))
                        for p in precs)
        bm3 = bm_a_good + sum(p.specific_mass.value * (p.bm_actual.value if p.actual_see else p.bm_default.value)
                              for p in precs)
        s3 = max(0.0, see3 - cf * cscf * bm3) * price
        out[y] = {"defaults": s1, "own_default": s2, "actual": s3}
    return out
