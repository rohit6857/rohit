"""The tariff file and the bill recalculation, against figures worked out by hand from the PSPCL schedule."""

from datetime import date

import pytest

from energy_savings.simulate import Usage, billable_demand, billing_months, simulate
from energy_savings.tariff import available_years, tariff_for


def test_both_years_loaded_with_sources():
    assert available_years() == ["2025-26", "2026-27"]
    for d in (date(2025, 6, 1), date(2026, 6, 1)):
        t = tariff_for(d)
        assert "pspcl.in" in t.source


@pytest.mark.parametrize("d,cd,industry,code,fixed,energy", [
    (date(2026, 5, 1), 500, "general", "LS-G1", 210, 5.90),   # PSPCL Annexure A, FY 2026-27
    (date(2026, 5, 1), 1200, "general", "LS-G2", 280, 6.00),
    (date(2026, 5, 1), 80, "general", "MS", 130, 5.83),
    (date(2026, 5, 1), 1500, "piu", "LS-PIU2", 310, 6.25),
    (date(2026, 5, 1), 3000, "piu", "LS-PIU3", 350, 6.34),
    (date(2026, 1, 1), 500, "general", "LS-G1", 210, 6.60),   # 'existing' FY 2025-26 column
    (date(2026, 1, 1), 80, "general", "MS", 145, 6.25),
    (date(2026, 1, 1), 30, "general", "MS", 145, 6.25),        # MS started above 20 kVA in 2025-26
])
def test_categories(d, cd, industry, code, fixed, energy):
    c = tariff_for(d).category_for(cd, industry)
    assert (c.code, c.fixed_inr_per_kva_month, c.energy_inr_per_kvah) == (code, fixed, energy)


def test_band_edges_and_small_power():
    t = tariff_for(date(2026, 5, 1))
    assert t.category_for(100).code == "MS"      # "above 50 up to 100"
    assert t.category_for(100.5).code == "LS-G1"
    assert t.category_for(1000).code == "LS-G1"
    with pytest.raises(ValueError):
        t.category_for(30)                        # small power from FY 2026-27: not covered


def test_no_tariff_for_unknown_year():
    with pytest.raises(LookupError, match="Add the tariff file"):
        tariff_for(date(2027, 4, 1))


def test_tod_seasons_and_rebate_floor():
    t25, t26 = tariff_for(date(2025, 6, 1)), tariff_for(date(2026, 6, 1))
    assert t26.peak_surcharge(date(2026, 6, 15)) == 0 and t26.peak_surcharge(date(2026, 6, 16)) == 2.0
    assert t26.peak_surcharge(date(2026, 10, 15)) == 2.0 and t26.peak_surcharge(date(2026, 10, 16)) == 0
    # FY 2025-26, LS 6.60/kVAh: rebate 1.00 (Oct-Mar) leaves 5.60, above the 5.50 floor
    assert t25.night_rebate(date(2026, 1, 10), 6.60) == pytest.approx(1.00)
    # FY 2026-27, LS 5.90: 1.00 would go below 5.50, so only 0.40 counts
    assert t26.night_rebate(date(2026, 11, 10), 5.90) == pytest.approx(0.40)
    assert t26.night_rebate(date(2026, 5, 10), 5.90) == pytest.approx(0.40)   # 0.50 capped to 0.40
    assert t26.night_rebate(date(2026, 8, 10), 5.90) == 0                     # no rebate in the peak season
    assert "ToD night rebate amounts" in t26.unverified()
    assert t25.unverified() == ["demand surcharge rate"]


def test_billable_demand_rule():
    # "80% of contract demand, or actual demand if higher, restricted to the contract demand"
    assert billable_demand(500, 280, 0.8) == 400
    assert billable_demand(500, 450, 0.8) == 450
    assert billable_demand(500, 620, 0.8) == 500
    assert billable_demand(500, None, 0.8) == 400


@pytest.mark.parametrize("days,months", [(28, 1), (30, 1), (31, 1), (33, 1), (61, 2), (59, 2), (45, 45 * 12 / 365)])
def test_billing_months(days, months):
    assert billing_months(days) == pytest.approx(months)


def u(start, end, **kw):
    base = dict(start=date.fromisoformat(start), end=date.fromisoformat(end), contract_demand_kva=500,
                max_demand_kva=280, kvah=113_636)
    base.update(kw)
    return Usage(**base)


def test_plain_monthly_bill():
    c = simulate(u("2026-05-01", "2026-06-01"))
    assert c.fixed == pytest.approx(400 * 210)
    assert c.energy == pytest.approx(113_636 * 5.90)
    assert c.tod_net == 0 and c.categories == ["LS-G1"] and c.tariffs == ["2026-27"]


def test_february_is_still_one_month_of_fixed_charges():
    assert simulate(u("2027-02-01", "2027-03-01")).fixed == pytest.approx(84_000)


def test_bill_across_1_april_splits_by_days():
    # 16 March to 15 April: 16 days at FY 2025-26 rates, 14 days at FY 2026-27 (30 days in all)
    c = simulate(u("2026-03-16", "2026-04-15"))
    assert c.energy == pytest.approx(113_636 * (16 * 6.60 + 14 * 5.90) / 30)
    assert c.tariffs == ["2025-26", "2026-27"]


def test_tod_by_hand():
    # July bill, all peak season: surcharge 2.00 on peak units, no night rebate
    c = simulate(u("2026-07-01", "2026-08-01", kvah_night=10_000, kvah_peak=15_000, kvah_normal=88_636))
    assert c.tod_surcharge == pytest.approx(30_000) and c.tod_rebate == 0
    # 1-30 June: 15 of 30 days in season; night rebate 0.40 (0.50 capped at 5.50) for the 15 days before
    c = simulate(u("2026-06-01", "2026-07-01", kvah_night=10_000, kvah_peak=15_000, kvah_normal=88_636))
    assert c.tod_surcharge == pytest.approx(15_000 * 2.0 * 15 / 30)
    assert c.tod_rebate == pytest.approx(10_000 * 0.40 * 15 / 30)


def test_night_tariff_by_hand():
    # November 2026, LS 5.90: night units 5.50, other units 5.90, half the fixed charges, no rebate
    c = simulate(u("2026-11-01", "2026-12-01", kvah_night=100_000, kvah_peak=0, kvah_normal=13_636, option="night"))
    assert c.fixed == pytest.approx(400 * 210 * 0.5)
    assert c.energy == pytest.approx(100_000 * 5.50 + 13_636 * 5.90)
    assert c.tod_rebate == 0


def test_bill_only_charges_scale_with_units():
    c = simulate(u("2026-05-01", "2026-06-01", fppas_inr_per_kvah=0.12, voltage_surcharge_share=0.10,
                   voltage_rebate_inr_per_kvah=0.0))
    assert c.fppas == pytest.approx(113_636 * 0.12)
    assert c.voltage == pytest.approx(113_636 * 5.90 * 0.10)


def test_demand_above_contract_uses_tariff_rate():
    c = simulate(u("2026-05-01", "2026-06-01", max_demand_kva=540))
    assert c.fixed == pytest.approx(500 * 210)
    assert c.demand_surcharge == pytest.approx(40 * 750)
