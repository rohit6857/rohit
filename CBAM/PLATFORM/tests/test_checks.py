"""Accuracy test 2: the checks catch the mistakes a verifier would catch."""

from __future__ import annotations

import pytest

from cbam_platform.demo import reroller_inputs
from cbam_platform.engine import Shipment, calculate, v
from cbam_platform.engine.checks import blocking, run_checks


def codes(inputs, sev=None, **kw):
    res = run_checks(inputs, calculate(inputs), **kw)
    return {c.code for c in res if sev is None or c.severity == sev}


@pytest.fixture
def ex(worked_example):
    return reroller_inputs(worked_example)


def test_clean_example_has_no_errors(ex):
    res = run_checks(ex, calculate(ex))
    assert not blocking(res)
    assert {"C01", "C02", "M02", "P01", "P02", "P03", "P06", "R01", "R03", "X01"} <= {c.code for c in res if c.severity == "pass"}


def test_unverified_supplier_blocks(ex):
    ex.processes[0].precursors[0].supplier.verified = False
    assert "R01" in codes(ex, "error")


def test_missing_supplier_warns_and_quantifies_share(ex):
    ex.processes[0].precursors[0].supplier = None
    res = run_checks(ex, calculate(ex))
    r01 = next(c for c in res if c.code == "R01")
    assert r01.severity == "warning" and "%" in r01.detail


def test_more_output_than_billets_is_an_error(ex):
    ex.processes[0].goods[0].production.append(v(5000, "t", period="2026-12", source="typo"))
    assert "M02" in codes(ex, "error")


def test_missing_month(ex):
    ex.processes[0].electricity = [e for e in ex.processes[0].electricity if e.period != "2026-07"]
    assert "C02" in codes(ex, "warning")


def test_shipped_more_than_produced(ex):
    ex.shipments.append(Shipment(cn_code="72142000", tonnes=30000, quarter="2026-Q3"))
    assert "R03" in codes(ex, "error")


def test_ncv_typed_in_gj_but_labelled_kcal_is_caught(ex):
    for lab in ex.processes[0].fuels[0].ncv_lab:
        lab.value = 23.0          # GJ/t typed into a kcal/kg field
    assert {"P03", "P01"} & codes(ex, "warning") or "M01" in codes(ex)


def test_coal_quantity_in_kg_typed_as_tonnes(ex):
    f = ex.processes[0].fuels[0]
    f.purchases[0].value *= 1000  # 155 t entered as 155,000 t
    assert "P01" in codes(ex, "warning")


def test_untraced_typed_number_is_flagged(ex):
    ex.processes[0].electricity.append(v(50, "MWh", period="2026-12"))  # no source
    assert "C01" in codes(ex, "warning")


def test_unreviewed_documents_block(ex):
    assert "C03" in codes(ex, "error", unreviewed_documents=["coal_invoice.pdf"])


def test_supplier_value_implausible_for_route(ex):
    ex.processes[0].precursors[0].supplier.see_direct.value = 1.9   # BF-BOF-like number from a "scrap" melter
    assert "P07" in codes(ex, "warning")


def test_q4_price_pending_is_flagged(ex):
    ex.settings.certificate_price = None
    ex.shipments.append(Shipment(cn_code="72142000", tonnes=100, quarter="2026-Q4"))
    res = calculate(ex)
    assert any("2026-Q4" in w for w in res.warnings)
    assert "R05" in {c.code for c in run_checks(ex, res)}


def test_own_data_alone_worse_than_defaults_is_explained(ex):
    assert "R02" in codes(ex, "info")
