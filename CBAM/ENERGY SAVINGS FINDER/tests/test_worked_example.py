"""The worked example in the planning doc: a Ludhiana factory on LS general industry, FY 2026-27.

Doc figures: power factor 0.88 -> 0.98 saves 11,596 kVAh x Rs 5.90 = Rs 68,400 a month, about Rs 8.2 lakh a
year; contract demand 500 -> 350 kVA saves (400 - 280) x Rs 210 = Rs 25,200 a month, about Rs 3.0 lakh;
an APFC panel of about 100 kVAr; total about Rs 11 lakh.
"""

from pathlib import Path

import pytest

from energy_savings import from_csv, scan

CSV = Path(__file__).resolve().parents[1] / "examples" / "worked_example_bills.csv"


@pytest.fixture(scope="module")
def result():
    return scan(from_csv(CSV))


def f(result, code):
    return next(x for x in result.findings if x.code == code)


def test_power_factor(result):
    pf = f(result, "power_factor")
    per_month = (113_636 - 100_000 / 0.98) * 5.90
    assert per_month == pytest.approx(68_411.6, abs=0.1)
    assert pf.annual_inr == pytest.approx(per_month * 12, abs=0.01)
    assert pf.kind == "exact"
    assert pf.annual_high_inr == pytest.approx(pf.annual_inr)   # demand never above 80%: no demand saving


def test_capacitor_size_and_payback(result):
    pf = f(result, "power_factor")
    # peak kW = 280 kVA x 0.88 = 246.4; kVAr = 246.4 x (tan acos .88 - tan acos .98) = 82.9 -> 100 (25 kVAr steps)
    assert pf.capex_inr == (100_000, 150_000)
    assert pf.payback_months == (round(100_000 / (pf.annual_inr / 12), 1), round(150_000 / (pf.annual_inr / 12), 1))


def test_contract_demand(result):
    cd = f(result, "contract_demand")
    assert cd.kind == "exact"
    assert cd.annual_inr == pytest.approx((400 - 280) * 210 * 12)   # Rs 3,02,400
    assert "350 kVA" in cd.summary


def test_total_and_recalculation(result):
    assert result.headline_inr == pytest.approx((113_636 - 100_000 / 0.98) * 5.90 * 12 + 302_400, abs=0.01)
    assert result.connections[0].bills_explained == 12
    assert not [x for x in result.findings if x.code == "recalculation_mismatch"]
    assert result.connections[0].annual_bill_inr == pytest.approx((84_000 + 113_636 * 5.90) * 12, rel=1e-6)
