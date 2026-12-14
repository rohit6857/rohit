"""Accuracy test 1: the engine reproduces the hand-built worked example to the last decimal.

The workbook was built by hand with Excel formulas (TMT rebar CN 7214 20 00, Ludhiana re-roller, scrap
billets from Mandi Gobindgarh). We read only its inputs, run the engine, and compare with the results
the workbook itself computed (cached values in the file).
"""

from __future__ import annotations

import openpyxl
import pytest

from cbam_platform.demo import reroller_inputs, supplier_inputs
from cbam_platform.engine import calculate

CN = "72142000"


@pytest.fixture(scope="module")
def book(worked_example):
    return openpyxl.load_workbook(worked_example, data_only=True)


@pytest.fixture(scope="module")
def wb_mode(worked_example):
    return calculate(reroller_inputs(worked_example, workbook_benchmarks=True))


def cell(book, ref):
    sheet, c = ref.split("!")
    return book[sheet][c].value


def test_supplier_billet_see_matches_sheet_4(book, worked_example):
    r = calculate(supplier_inputs(worked_example))
    p = r.processes[0]
    assert p.fuels[0].emissions.value == pytest.approx(cell(book, "4_Supplier_Billet!C16"), rel=1e-12)
    assert p.process_emissions[0].value == pytest.approx(cell(book, "4_Supplier_Billet!C17"), rel=1e-12)
    assert p.attributed_emissions.value == pytest.approx(cell(book, "4_Supplier_Billet!C18"), rel=1e-12)
    assert p.own_specific.value == pytest.approx(cell(book, "4_Supplier_Billet!C20"), rel=1e-12)


def test_supplier_output_feeds_the_reroller(worked_example, wb_mode):
    sup = calculate(supplier_inputs(worked_example)).processes[0].own_specific.value
    r = calculate(reroller_inputs(worked_example, supplier_see=sup, workbook_benchmarks=True))
    assert r.processes[0].see["actual"].value == pytest.approx(wb_mode.processes[0].see["actual"].value, rel=1e-12)


@pytest.mark.parametrize("ref,key", [
    ("5_SEE_Calc!C6", "coal_ad"), ("5_SEE_Calc!C7", "al"), ("5_SEE_Calc!C8", "billets"), ("5_SEE_Calc!C12", "energy"),
    ("5_SEE_Calc!C13", "coal_em"), ("5_SEE_Calc!C17", "attr"), ("5_SEE_Calc!C18", "ae"), ("5_SEE_Calc!C19", "kwh"),
    ("5_SEE_Calc!C21", "mi"), ("5_SEE_Calc!C22", "sup"), ("5_SEE_Calc!C23", "dflt"), ("5_SEE_Calc!C24", "see3"),
    ("5_SEE_Calc!C25", "see2"), ("5_SEE_Calc!C26", "see1"),
])
def test_see_calculation_sheet_5(book, wb_mode, ref, key):
    p = wb_mode.processes[0]
    pr = p.precursors[0]
    f = p.fuels[0]
    got = {
        "coal_ad": f.consumed_t.value, "al": p.activity_level.value, "billets": pr.consumed_t.value,
        "energy": f.energy_gj.value, "coal_em": f.emissions.value, "attr": p.attributed_emissions.value,
        "ae": p.own_specific.value, "kwh": p.electricity_mwh.value * 1000, "mi": pr.specific_mass.value,
        "sup": pr.actual_see.value, "dflt": pr.default_see_used.value, "see3": p.see["actual"].value,
        "see2": p.see["own_default"].value, "see1": p.scenarios[CN]["defaults"].see.value,
    }[key]
    assert got == pytest.approx(cell(book, ref), rel=1e-12)


@pytest.mark.parametrize("col,sc", [("C", "defaults"), ("D", "own_default"), ("E", "actual")])
def test_cost_sheet_6(book, wb_mode, col, sc):
    r = wb_mode.processes[0].scenarios[CN][sc]
    assert r.see.value == pytest.approx(cell(book, f"6_CBAM_Cost!{col}5"), rel=1e-12)
    assert r.sefa.value == pytest.approx(cell(book, f"6_CBAM_Cost!{col}8"), rel=1e-12)
    assert r.certificates_per_t.value == pytest.approx(cell(book, f"6_CBAM_Cost!{col}10"), rel=1e-12)
    assert r.cost_eur_per_t.value == pytest.approx(cell(book, f"6_CBAM_Cost!{col}12"), rel=1e-12)
    assert r.cost_inr_per_t.value == pytest.approx(cell(book, f"6_CBAM_Cost!{col}13"), rel=1e-12)
    total = sum(s.cost_eur[sc] for s in wb_mode.shipments)
    assert total == pytest.approx(cell(book, f"6_CBAM_Cost!{col}16"), rel=1e-12)


@pytest.mark.parametrize("row", range(22, 31))
def test_projection_to_2034(book, wb_mode, row):
    year = cell(book, f"6_CBAM_Cost!A{row}")
    proj = wb_mode.processes[0].projection[CN][int(year)]
    for col, sc in (("D", "defaults"), ("E", "own_default"), ("F", "actual")):
        assert proj[sc] == pytest.approx(cell(book, f"6_CBAM_Cost!{col}{row}"), rel=1e-12)


def test_official_benchmarks_change_only_sefa(worked_example, wb_mode):
    """Default mode uses the published Column A values instead of the workbook's placeholders."""
    r = calculate(reroller_inputs(worked_example))
    a, b = r.processes[0].scenarios[CN], wb_mode.processes[0].scenarios[CN]
    for sc in ("defaults", "own_default", "actual"):
        assert a[sc].see.value == pytest.approx(b[sc].see.value, rel=1e-12)
    assert a["defaults"].sefa.value == pytest.approx(b["defaults"].sefa.value)
    mi = 25000 / 24000
    # Column A for 7214 20 00 = 0.038; Column A route E for billets 7207 11 16 = 0.065; Column B route C = 1.364
    assert a["own_default"].sefa.value == pytest.approx(0.975 * (0.038 + mi * 1.364), rel=1e-12)
    assert a["actual"].sefa.value == pytest.approx(0.975 * (0.038 + mi * 0.065), rel=1e-12)
    assert a["actual"].cost_eur_per_t.value == pytest.approx(
        (0.18642095868611114 - 0.975 * (0.038 + mi * 0.065)) * 82.32, rel=1e-12)
