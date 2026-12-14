"""Accuracy checks run on every calculation, before any report is issued.

The tool cannot *verify* emissions in the legal sense: under CBAM only an accredited verifier can do
that. What it can do is catch the mistakes a verifier would catch, before the verifier sees them:

* **trace**      every number reaches a bill, a register cell, a supplier communication or a published table
* **balance**    stock and mass balances close (opening + received - closing; billets in vs. bars out)
* **range**      values sit inside published or surveyed ranges (NCV, kg coal/t, kWh/t, SEE by route)
* **rules**      the CBAM rules are respected (verified precursor data, de minimis, CN scope, price quarter)
* **recompute**  a second, independent implementation of the formulas gives the same answer

Each check says, in plain words, what was found and what to do. ``error`` blocks the report,
``warning`` must be read and either fixed or explained to the verifier, ``info`` is context.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

from . import reference as ref
from .calculate import CalculationResult, ProcessResult
from .model import ReportInputs, Value

Severity = Literal["error", "warning", "info", "pass"]


@dataclass
class Check:
    code: str
    category: Literal["trace", "balance", "range", "rules", "recompute"]
    severity: Severity
    title: str
    detail: str
    value: Optional[float] = None
    expected: Optional[str] = None
    refs: list[str] = field(default_factory=list)


def _r(key: str):
    return ref.rules()["steel_ranges"][key]


def _months(year: int) -> list[str]:
    return [f"{year}-{m:02d}" for m in range(1, 13)]


def _coverage(name: str, values: list[Value], year: int) -> Optional[Check]:
    periods = {x.period for x in values if x.period}
    if not periods:
        return None
    missing = [m for m in _months(year) if m not in periods]
    if not missing:
        return Check("C02", "trace", "pass", f"{name}: all 12 months present", "Every month of the year has an entry.")
    return Check("C02", "trace", "warning", f"{name}: {len(missing)} month(s) missing",
                 f"No entry for {', '.join(missing)}. Upload the bill or register page for these months, "
                 f"or record why there was none (plant shut, no purchase).", value=len(missing))


def run_checks(inputs: ReportInputs, result: CalculationResult, unreviewed_documents: list[str] | None = None) -> list[Check]:
    out: list[Check] = []
    year = inputs.settings.year

    # ------------------------------------------------------------------ trace
    untraced = []
    assumptions = []
    for q in result.all_quantities():
        if q.inputs:
            continue
        if q.basis == "assumption":
            assumptions.append(f"{q.label} = {q.value:g} {q.unit}" + (f" ({q.note})" if q.note else ""))
        elif q.basis == "user" and not q.sources and q.value != 0:
            untraced.append(f"{q.label} = {q.value:g} {q.unit}")
    if untraced:
        out.append(Check("C01", "trace", "warning", f"{len(untraced)} number(s) typed in without a source document",
                         "A verifier will ask for the document behind each of these: " + "; ".join(untraced[:12]),
                         value=len(untraced)))
    else:
        out.append(Check("C01", "trace", "pass", "Every input number has a source",
                         "Each input comes from a document, a supplier communication or a published table."))
    if assumptions:
        out.append(Check("C04", "trace", "warning", f"{len(assumptions)} assumption(s) the verifier must accept",
                         "; ".join(assumptions)))
    if unreviewed_documents:
        out.append(Check("C03", "trace", "error", f"{len(unreviewed_documents)} document(s) still need review",
                         "Values read from these documents have not been confirmed by a person: "
                         + ", ".join(unreviewed_documents[:10]), value=len(unreviewed_documents)))

    for p_in, p in zip(inputs.processes, result.processes):
        for f in p_in.fuels:
            c = _coverage(f"{f.name or f.fuel_type} purchases", f.purchases, year)
            if c and c.severity == "warning":
                c.severity = "info"
                c.detail += " (fuel is not bought every month in many mills; check the stock register covers it)"
            if c:
                out.append(c)
        for g in p_in.goods:
            c = _coverage(f"Production of CN {g.cn_code}", g.production, year)
            if c:
                out.append(c)
        c = _coverage("Electricity bills", p_in.electricity, year)
        if c:
            out.append(c)
        out += _process_checks(inputs, p_in, p)

    # ------------------------------------------------------------------ rules: shipments
    shipped: dict[str, float] = {}
    for sh in inputs.shipments:
        shipped[sh.cn_code] = shipped.get(sh.cn_code, 0.0) + sh.tonnes
    for cn, t in shipped.items():
        try:
            made = result.process_for(cn).activity_by_good[cn].value
        except KeyError:
            continue
        if t > made + 1e-6:
            out.append(Check("R03", "rules", "error", f"More CN {cn} shipped than produced",
                             f"{t:,.1f} t shipped to the EU but only {made:,.1f} t produced in {year}. "
                             "Check the sales register and production register.", value=t, expected=f"<= {made:,.1f}"))
        else:
            out.append(Check("R03", "rules", "pass", f"CN {cn}: shipments within production",
                             f"{t:,.1f} t shipped of {made:,.1f} t produced.", value=t))
    total_shipped = sum(shipped.values())
    threshold = ref.rules()["de_minimis_t_per_year"]["value"]
    if inputs.shipments and total_shipped < threshold:
        out.append(Check("R04", "rules", "info", "Below the 50 t de minimis",
                         f"{total_shipped:,.1f} t in the year. An EU importer below {threshold} t a year of CBAM goods "
                         "in total is exempt, but the threshold counts all their imports, not just yours.",
                         value=total_shipped))
    for sh in result.shipments:
        if sh.price_note:
            out.append(Check("R05", "rules", "warning", f"No official price yet for {sh.quarter}", sh.price_note))
    for w in result.warnings:
        if "price" not in w:
            out.append(Check("R00", "rules", "warning", "Calculation note", w))

    # ------------------------------------------------------------------ recompute
    out += _recompute(inputs, result)
    return out


def _process_checks(inputs: ReportInputs, p_in, p: ProcessResult) -> list[Check]:
    out: list[Check] = []
    al = p.activity_level.value

    # CN scope
    for g in p_in.goods:
        cn = ref.clean_cn(g.cn_code)
        if not (cn.startswith("72") or cn.startswith("73")):
            out.append(Check("R06", "rules", "error", f"CN {g.cn_code} is not an iron or steel good",
                             "This tool is set up for chapters 72 and 73."))

    # balances
    for f in p.fuels:
        if f.consumed_t.value < 0:
            out.append(Check("M01", "balance", "error", f"{f.name}: negative consumption",
                             f"Opening + received - closing = {f.consumed_t.value:,.2f} t. A stock figure is wrong.",
                             value=f.consumed_t.value))
    for pr in p.precursors:
        if pr.consumed_t.value <= 0:
            out.append(Check("M01", "balance", "error", f"{pr.name}: no consumption", "Precursor consumption is zero "
                             "or negative; check the stock register.", value=pr.consumed_t.value))
    billets = sum(pr.consumed_t.value for pr in p.precursors if not pr.cn_code.startswith("7204"))
    if billets > 0:
        y = al / billets
        lo, hi = _r("reroll_yield")
        if y > 1.0:
            out.append(Check("M02", "balance", "error", "More steel out than billets in",
                             f"Good output {al:,.1f} t is more than precursor used {billets:,.1f} t (yield {y:.1%}). "
                             "Production or billet figures are wrong.", value=y, expected=f"{lo:.0%}-{hi:.0%}"))
        elif not lo <= y <= hi:
            out.append(Check("M02", "balance", "warning", f"Rolling yield {y:.1%} is unusual",
                             f"Typical re-rolling yield is {lo:.0%}-{hi:.0%}. Check whether end-cuts, miss-rolls or "
                             "billet stock were counted correctly.", value=y, expected=f"{lo:.0%}-{hi:.0%}"))
        else:
            out.append(Check("M02", "balance", "pass", f"Rolling yield {y:.1%}",
                             f"Good output / billets used is inside the usual {lo:.0%}-{hi:.0%}.", value=y))

    # ranges
    for f in p.fuels:
        info = ref.fuel(f.fuel_type)
        lo, hi = info["ncv_range"]
        if not lo <= f.ncv.value <= hi:
            out.append(Check("P03", "range", "warning", f"{f.name}: NCV {f.ncv.value:.2f} GJ/t outside {lo}-{hi}",
                             "Outside the IPCC range for this fuel. Check the lab report units (kcal/kg vs GJ/t, "
                             "gross vs net calorific value, as-received basis).", value=f.ncv.value, expected=f"{lo}-{hi}"))
        else:
            out.append(Check("P03", "range", "pass", f"{f.name}: NCV {f.ncv.value:.2f} GJ/t plausible",
                             f"Inside the IPCC range {lo}-{hi} GJ/t.", value=f.ncv.value))
        elo, ehi = info["ef_range"]
        if not elo <= f.ef.value <= ehi:
            out.append(Check("P04", "range", "warning", f"{f.name}: emission factor {f.ef.value} outside {elo}-{ehi}",
                             "Outside the IPCC range; check the lab carbon content calculation.", value=f.ef.value))
        lab = [x for x in (f.ncv.inputs or {}).values()]
        if len(lab) > 1:
            vals = [x.value for x in lab]
            spread = (max(vals) - min(vals)) / (sum(vals) / len(vals))
            if spread > 0.10:
                out.append(Check("P05", "range", "warning", f"{f.name}: lab NCVs differ by {spread:.0%}",
                                 "Quality varies a lot between lots; a quantity-weighted average is more defensible "
                                 "than a simple average.", value=spread))
        if f.fuel_type in ("coal", "sub_bituminous_coal") and al > 0 and f.inside_boundary:
            kg_t = f.consumed_t.value * 1000 / al
            lo, hi = _r("reroll_coal_kg_per_t")
            sev = "pass" if lo <= kg_t <= hi else "warning"
            out.append(Check("P01", "range", sev, f"Coal use {kg_t:.0f} kg per t of product",
                             f"BEE (2022) found {lo}-{hi} kg/t in Punjab re-rolling mills." +
                             ("" if sev == "pass" else " Check coal stock and production figures."),
                             value=kg_t, expected=f"{lo}-{hi}"))
    if p.electricity_mwh.value > 0:
        kwh = p.electricity_kwh_per_t.value
        lo, hi = _r("reroll_kwh_per_t")
        sev = "pass" if lo <= kwh <= hi else "warning"
        out.append(Check("P02", "range", sev, f"Electricity {kwh:.0f} kWh per t of product",
                         f"BEE (2022) found {lo}-{hi} kWh/t in re-rolling mills." +
                         ("" if sev == "pass" else " A bill may be missing, doubled, or include another unit."),
                         value=kwh, expected=f"{lo}-{hi}"))
        out.append(Check("R07", "rules", "info", "Electricity recorded, not charged",
                         "Indirect emissions do not count for iron and steel goods in the definitive period; "
                         "electricity use is still reported for information."))
    if p.precursors:  # re-roller
        lo, hi = _r("reroll_own_direct_t_per_t")
        ae = p.own_specific.value
        sev = "pass" if lo <= ae <= hi else "warning"
        out.append(Check("P06", "range", sev, f"Own direct emissions {ae:.3f} tCO2 per t",
                         f"Reheating and rolling usually emit {lo}-{hi} tCO2/t." +
                         ("" if sev == "pass" else " Check fuel quantities and the system boundary."), value=ae))

    # precursors: supplier data
    for pr in p.precursors:
        sup_in = next((x.supplier for x in p_in.precursors if x.name == pr.name), None)
        if pr.actual_see is None:
            out.append(Check("R01", "rules", "warning", f"{pr.name}: no data from the supplier",
                             f"The EU default for {pr.name} ({pr.default_see.value:.2f} tCO2e/t before mark-up) is "
                             f"used. The precursor is {_share(p, pr):.0%} of the result, so getting the supplier's "
                             "verified data is the biggest saving available."))
            continue
        if not pr.actual_verified:
            out.append(Check("R01", "rules", "error", f"{pr.name}: supplier data not verified",
                             f"{pr.supplier}'s value of {pr.actual_see.value:.3f} tCO2e/t can only be used by the "
                             "EU declarant once an accredited verifier has verified it. Until then scenario 3 is "
                             "an estimate, and scenario 2 (default precursor) is what can be declared."))
        else:
            out.append(Check("R01", "rules", "pass", f"{pr.name}: verified supplier data",
                             f"{pr.supplier}: {pr.actual_see.value:.3f} tCO2e/t, verified by "
                             f"{sup_in.verifier_name if sup_in else '?'} ({sup_in.verification_statement_ref if sup_in else ''})."))
        route = (sup_in.production_route or "").upper() if sup_in else ""
        see = pr.actual_see.value
        if route == "E":
            lo, hi = _r("scrap_if_billet_see")
            if not lo <= see <= hi:
                out.append(Check("P07", "range", "warning", f"{pr.name}: SEE {see:.3f} unusual for scrap route",
                                 f"Scrap-based melting usually gives {lo}-{hi} tCO2e/t direct. If the supplier "
                                 "charges DRI or pig iron, those precursors must be in its figure.", value=see))
            if see < 0.02:
                out.append(Check("P08", "range", "info", f"{pr.name}: very low supplier SEE ({see:.4f})",
                                 "Plausible for pure scrap melted with electricity, but a verifier will check that "
                                 "no DRI, pig iron or carbon-bearing additions were left out.", value=see))
        elif route == "C":
            lo, hi = _r("bf_bof_billet_see")
            if not lo <= see <= hi:
                out.append(Check("P07", "range", "warning", f"{pr.name}: SEE {see:.3f} unusual for BF-BOF",
                                 f"Blast furnace route billets are usually {lo}-{hi} tCO2e/t.", value=see))
        elif not route:
            out.append(Check("P09", "rules", "warning", f"{pr.name}: supplier's production route not given",
                             "Needed to pick the right benchmark for the free allocation adjustment; the default "
                             "route's Column B benchmark is used until then."))
        if see > pr.default_see_used.value:
            out.append(Check("P10", "range", "info", f"{pr.name}: supplier value above the default",
                             "The supplier's actual value is higher than the default with mark-up."))

    # the big lesson, said once per good
    for cn, sc in p.scenarios.items():
        d, o = sc["defaults"].cost_eur_per_t.value, sc["own_default"].cost_eur_per_t.value
        if o > d:
            out.append(Check("R02", "rules", "info", f"CN {cn}: own data alone is worse than defaults",
                             f"With default billets, reporting your own data costs EUR {o:,.2f}/t against EUR {d:,.2f}/t "
                             "with plain defaults, because the default-billet route also changes the benchmark. "
                             "Actual data pays off only together with the supplier's verified data."))
    return out


def _share(p: ProcessResult, pr) -> float:
    see = p.see["own_default"].value
    return pr.specific_mass.value * pr.default_see_used.value / see if see else 0.0


def _recompute(inputs: ReportInputs, result: CalculationResult) -> list[Check]:
    """Recalculate the headline numbers with plain arithmetic, without the tracing engine."""
    out = []
    worst = 0.0
    for p_in, p in zip(inputs.processes, result.processes):
        def tonnes(vals, op, cl, dens=None):
            f = {"t": 1, "mt": 1, "kg": 0.001, "kgs": 0.001, "qtl": 0.1}
            tot = 0.0
            for x in vals:
                u = x.unit.lower()
                tot += x.value * f[u] if u in f else x.value * (dens or 0) * (0.001 if u in ("l", "ltr") else 1)
            o = (op.value * f.get(op.unit.lower(), 1)) if op else 0.0
            c = (cl.value * f.get(cl.unit.lower(), 1)) if cl else 0.0
            return o + tot - c
        em = 0.0
        for f_in, f_res in zip(p_in.fuels, p.fuels):
            if not f_in.inside_boundary:
                continue
            fd = ref.fuel(f_in.fuel_type)
            dens = f_in.density_t_per_unit.value if f_in.density_t_per_unit else (
                fd.get("density_t_per_kl") or fd.get("density_t_per_sm3"))
            ad = tonnes(f_in.purchases, f_in.opening_stock, f_in.closing_stock, dens)
            if f_in.ncv_lab:
                ncvs = [x.value * 0.0041868 if x.unit.lower() == "kcal/kg" else x.value for x in f_in.ncv_lab]
                ncv = sum(ncvs) / len(ncvs)
            else:
                ncv = fd["ncv_gj_per_t"]
            ef = f_in.emission_factor.value if f_in.emission_factor else fd["ef_t_per_tj"]
            ox = f_in.oxidation_factor.value if f_in.oxidation_factor else 1.0
            em += ad * ncv / 1000 * ef * ox
        for m in p_in.process_materials:
            em += tonnes(m.purchases, m.opening_stock, m.closing_stock) * m.carbon_fraction.value * 44 / 12
        z = lambda x: x.value if x else 0.0  # noqa: E731
        attr = max(0.0, em + z(p_in.imported_heat_tco2) - z(p_in.exported_heat_tco2) - z(p_in.onsite_power_tco2))
        al = sum(tonnes(g.production, None, None) for g in p_in.goods)
        see = attr / al
        for pr_in in p_in.precursors:
            m = tonnes(pr_in.purchases, pr_in.opening_stock, pr_in.closing_stock) / al
            if pr_in.supplier:
                see += m * pr_in.supplier.see_direct.value
            else:
                d = ref.find_default(pr_in.country_of_origin, pr_in.cn_code).direct
                mk = ref.year_value("default_markup", inputs.settings.year).value
                see += m * d * (1 + (mk if inputs.settings.markup_on_precursor_defaults else 0))
        engine = p.see["actual"].value
        diff = abs(see - engine) / max(abs(engine), 1e-12)
        worst = max(worst, diff)
        out.append(Check("X01", "recompute", "pass" if diff < 1e-9 else "error",
                         f"{p.name}: independent recalculation " + ("agrees" if diff < 1e-9 else "DISAGREES"),
                         f"Plain-arithmetic SEE {see:.9f} vs engine {engine:.9f} tCO2e/t (difference {diff:.1e}).",
                         value=diff))
    return out


def summary(checks: list[Check]) -> dict[str, int]:
    out = {"error": 0, "warning": 0, "info": 0, "pass": 0}
    for c in checks:
        out[c.severity] += 1
    return out


def blocking(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.severity == "error"]
