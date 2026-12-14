"""Published values and the method itself, checked against the regulations and hand arithmetic."""

from __future__ import annotations

import random

import pytest

from cbam_platform.engine import (FuelStream, Good, Installation, Precursor, ProcessMaterial, ProductionProcess,
                                  ReportInputs, Settings, SupplierData, calculate, v)
from cbam_platform.engine import reference as ref
from cbam_platform.engine.checks import run_checks


# ----------------------------------------------------------------- published values (spot checks against the acts)

@pytest.mark.parametrize("country,cn,direct,route", [
    ("India", "7214 20 00", 4.27, "(C)"),      # TMT rebar
    ("India", "72071116", 4.27, "(C)"),        # billet > 130 mm, cast
    ("India", "72071190", 4.32, "(C)"),        # forged semis
    ("India", "7213 91 10", 4.27, "(C)"),      # wire rod: published at 4-digit level
    ("India", "7203 10 00", 4.20, ""),         # DRI
    ("China", "72142000", None, None),         # exists, value checked only for presence
])
def test_default_values(country, cn, direct, route):
    dv = ref.find_default(country, cn)
    if direct is not None:
        assert dv.direct == pytest.approx(direct)
        assert dv.indirect is None            # indirect not applicable to steel
        assert dv.route == route


def test_ambiguous_cn_is_refused_not_guessed():
    with pytest.raises(ref.ReferenceError_, match="8-digit"):
        ref.find_default("India", "7207")      # 4.27 and 4.32 sub-codes


@pytest.mark.parametrize("cn,col,route,value", [
    ("72142000", "A", None, 0.038), ("72142000", "B", "C", 1.364), ("72142000", "B", "D", 0.475),
    ("72142000", "B", "E", 0.066), ("72071116", "A", "C", 0.188), ("72071116", "A", "E", 0.065),
    ("72071116", "B", "E", 0.066),
])
def test_benchmarks(cn, col, route, value):
    assert ref.benchmark(cn, col, route).value == pytest.approx(value)


def test_route_dependent_benchmark_needs_route():
    with pytest.raises(ref.ReferenceError_, match="route"):
        ref.benchmark("72071116", "A", None)


def test_year_tables():
    assert ref.year_value("cbam_factor", 2026).value == 0.975
    assert ref.year_value("cbam_factor", 2034).value == 0.0
    assert ref.year_value("default_markup", 2031).value == 0.30   # stays at 30% from 2028
    assert ref.certificate_price("2026-Q3").value == 82.32
    with pytest.raises(ref.ReferenceError_, match="4 Jan 2027"):
        ref.certificate_price("2026-Q4")


# ----------------------------------------------------------------- method on a small hand example

def small(supplier=None, **kw) -> ReportInputs:
    proc = ProductionProcess(
        name="Rolling", goods=[Good(cn_code="72142000", production=[v(1000, "t", source="register")])],
        fuels=[FuelStream(fuel_type="furnace_oil", purchases=[v(40, "kL", source="invoice")],
                          density_t_per_unit=v(0.95, "t/kL", source="invoice"))],
        precursors=[Precursor(name="Billets", cn_code="72071114", purchases=[v(1050, "t", source="invoice")],
                              supplier=supplier)], **kw)
    return ReportInputs(installation=Installation(name="Mill"), processes=[proc],
                        settings=Settings(certificate_price=v(80, "EUR/tCO2e", source="forecast")))


def test_hand_calculation():
    r = calculate(small())
    p = r.processes[0]
    em = 40 * 0.95 * 40.4 / 1000 * 77.4          # kL x t/kL x GJ/t / 1000 x tCO2/TJ
    assert p.attributed_emissions.value == pytest.approx(em)
    ae = em / 1000
    assert p.own_specific.value == pytest.approx(ae)
    see2 = ae + 1.05 * 4.27 * 1.10
    assert p.see["own_default"].value == pytest.approx(see2)
    sc = p.scenarios["72142000"]
    assert sc["defaults"].see.value == pytest.approx(4.27 * 1.1)
    assert sc["own_default"].sefa.value == pytest.approx(0.975 * (0.038 + 1.05 * 1.364))
    assert sc["own_default"].certificates_per_t.value == pytest.approx(see2 - 0.975 * (0.038 + 1.05 * 1.364))
    assert sc["own_default"].cost_eur_per_t.value == pytest.approx((see2 - 0.975 * (0.038 + 1.05 * 1.364)) * 80)


def test_attributed_emissions_never_negative():
    r = calculate(small(exported_heat_tco2=v(10_000, "tCO2", source="heat meter")))
    assert r.processes[0].attributed_emissions.value == 0


def test_markup_switch_off():
    i = small()
    i.settings.markup_on_precursor_defaults = False
    p = calculate(i).processes[0]
    assert p.precursors[0].default_see_used.value == pytest.approx(4.27)


def test_carbon_price_paid_reduces_certificates():
    i = small()
    i.settings.carbon_price_paid_eur_per_t = v(8, "EUR/tCO2e", source="tax receipt")
    sc = calculate(i).processes[0].scenarios["72142000"]["defaults"]
    assert sc.carbon_price_deduction.value == pytest.approx(8 / 80 * 4.27 * 1.1)


def test_supplier_route_picks_column_a():
    sup = SupplierData(supplier_name="Melter", production_route="E", see_direct=v(0.05, "tCO2e/t", basis="supplier",
                                                                                 source="communication"), verified=True)
    sc = calculate(small(supplier=sup)).processes[0].scenarios["72142000"]["actual"]
    assert sc.sefa.value == pytest.approx(0.975 * (0.038 + 1.05 * 0.065))


def test_every_result_traces_to_sources():
    r = calculate(small())
    for q in r.all_quantities():
        if not q.inputs:
            assert q.sources or q.basis in ("assumption",) or q.value == 0, q.label


# ----------------------------------------------------------------- independent recomputation on random plants

@pytest.mark.parametrize("seed", range(60))
def test_random_plants_engine_equals_independent_recalculation(seed):
    rnd = random.Random(seed)
    months = [f"2026-{m:02d}" for m in range(1, 13)]
    fuels = []
    for ft in rnd.sample(["coal", "furnace_oil", "lpg", "natural_gas", "petcoke", "diesel"], rnd.randint(1, 3)):
        unit = {"furnace_oil": "kL", "natural_gas": "Sm3", "diesel": "kL"}.get(ft, rnd.choice(["t", "kg"]))
        scale = {"kg": 1000, "Sm3": 1_000_000}.get(unit, 1)
        fuels.append(FuelStream(
            fuel_type=ft, purchases=[v(rnd.uniform(5, 50) * scale, unit, period=m, source="inv") for m in months],
            opening_stock=v(rnd.uniform(0, 20), "t", source="reg") if unit in ("t",) else None,
            closing_stock=v(rnd.uniform(0, 20), "t", source="reg") if unit in ("t",) else None,
            ncv_lab=[v(rnd.uniform(5000, 6000), "kcal/kg", source="lab")] if ft == "coal" and rnd.random() < .5 else []))
    mats = [ProcessMaterial(name="Carburiser", purchases=[v(rnd.uniform(1, 9), "t", source="inv")],
                            carbon_fraction=v(rnd.uniform(.85, .99), "fraction", source="coa"))] if rnd.random() < .5 else []
    sup = SupplierData(supplier_name="S", production_route="E",
                       see_direct=v(rnd.uniform(0, .5), "tCO2e/t", basis="supplier", source="c"), verified=True) \
        if rnd.random() < .6 else None
    proc = ProductionProcess(
        name="P", goods=[Good(cn_code="72142000", production=[v(rnd.uniform(800, 2500), "t", period=m, source="r")
                                                               for m in months])],
        fuels=fuels, process_materials=mats,
        precursors=[Precursor(name="Billets", cn_code="72071114",
                              purchases=[v(rnd.uniform(850, 2600), "t", period=m, source="i") for m in months],
                              supplier=sup)])
    inputs = ReportInputs(installation=Installation(name="X"), processes=[proc],
                          settings=Settings(markup_on_precursor_defaults=rnd.random() < .5))
    result = calculate(inputs)
    x01 = [c for c in run_checks(inputs, result) if c.code == "X01"]
    assert x01 and all(c.severity == "pass" for c in x01), x01[0].detail
