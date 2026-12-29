"""Shipment estimate for every CBAM sector: each rule checked against hand arithmetic on published values."""

from __future__ import annotations

import pytest

from cbam_platform.engine import goods
from cbam_platform.engine.goods import EstimateError, estimate


def test_steel_defaults_match_quote_sample():
    # Same numbers as the order-quote sample: India 7214 20 00 = 4.27, 2027 mark-up 20 %, route C Column B 1.364.
    e = estimate("7214 20 00", 500, "India", 2027, price=82.32)
    assert e.sector == "Iron and steel" and not e.indirect_counted
    assert e.defaults.see == pytest.approx(4.27 * 1.2)
    assert e.defaults.sefa == pytest.approx(0.95 * 1.364)
    assert e.defaults.cost_per_t == pytest.approx((4.27 * 1.2 - 0.95 * 1.364) * 82.32)
    assert e.defaults.cost_total == pytest.approx(e.defaults.cost_per_t * 500)


def test_actual_data_uses_the_stated_route():
    e = estimate("72142000", 100, "India", 2026, price=80.0, actual_direct=0.30, actual_route="E")
    assert e.actual.sefa == pytest.approx(0.975 * 0.066)
    assert e.actual.cost_per_t == pytest.approx((0.30 - 0.975 * 0.066) * 80)
    assert e.saving_total == pytest.approx((e.defaults.cost_per_t - e.actual.cost_per_t) * 100)
    assert any("verifier" in w for w in e.warnings)          # unverified data is flagged
    v = estimate("72142000", 100, "India", 2026, price=80.0, actual_direct=0.30, actual_route="E", actual_verified=True)
    assert not any("verifier" in w for w in v.warnings)


def test_cement_counts_indirect_emissions():
    # India grey Portland cement: direct 1.39 + indirect 0.09; benchmark Column B 0.666, no route.
    e = estimate("25232900", 1000, "India", 2026, price=80.0)
    assert e.sector == "Cement" and e.indirect_counted
    assert e.defaults.see == pytest.approx((1.39 + 0.09) * 1.10)
    assert e.defaults.cost_per_t == pytest.approx(((1.39 + 0.09) * 1.10 - 0.975 * 0.666) * 80)


def test_fertilisers_get_a_one_percent_markup():
    e = estimate("31021019", 1000, "India", 2027, price=80.0)       # urea: 2.05 + 0.17
    assert e.markup == 0.01
    assert e.defaults.see == pytest.approx((2.05 + 0.17) * 1.01)
    assert e.defaults.sefa == pytest.approx(0.95 * 0.902)


def test_aluminium_direct_only_and_route():
    e = estimate("76042100", 10, "India", 2026, price=80.0, actual_direct=1.2, actual_route="L")
    assert e.defaults.see == pytest.approx(3.444 * 1.1)
    assert e.defaults.sefa == pytest.approx(0.975 * 1.493)             # default route K
    assert e.actual.sefa == pytest.approx(0.975 * 0.152)               # secondary route L


def test_hydrogen_no_de_minimis():
    e = estimate("28041000", 5, "India", 2026, price=80.0)
    assert e.defaults.see == pytest.approx(14.03 * 1.1)
    assert not any("De minimis" in n for n in e.notes)
    assert any("De minimis" in n for n in estimate("72142000", 5, price=80.0).notes)


def test_benchmark_period_changes_in_2028():
    # Stainless screws 7318 12 10: Column B 1.154 for 2026-27 (1), 1.116 for 2028-30 (2).
    assert estimate("73181210", 1, "India", 2027, price=80.0).defaults.sefa == pytest.approx(0.95 * 1.154)
    assert estimate("73181210", 1, "India", 2028, price=80.0).defaults.sefa == pytest.approx(0.90 * 1.116)


def test_markup_reaches_thirty_percent_and_holds():
    assert goods.markup("Iron and steel", 2028) == 0.30
    assert goods.markup("Iron and steel", 2031) == 0.30
    assert goods.markup("Cement", 2026) == 0.10


def test_annex_iv_used_where_country_has_no_value():
    e = estimate("25239000 90", 10, "India", 2026, price=80.0)   # India: '-' for other hydraulic cements
    assert e.default_from == goods.HIGHEST
    assert e.defaults.see == pytest.approx(1.42 * 1.1)
    assert any("Annex IV" in n for n in e.notes)


def test_carbon_price_paid_is_deducted():
    e = estimate("72142000", 1, "India", 2026, price=80.0, carbon_price_paid=20.0)
    see = 4.27 * 1.1
    assert e.defaults.deduction == pytest.approx(20 * see / 80)
    assert e.defaults.certificates_per_t == pytest.approx(see - 0.975 * 1.364 - 20 * see / 80)


def test_refusals():
    with pytest.raises(EstimateError, match="not a CBAM good"):
        estimate("84719000", 1)
    with pytest.raises(EstimateError, match="8-digit"):
        estimate("731815", 1)
    with pytest.raises(EstimateError, match="Electricity"):
        estimate("27160000", 1)
    with pytest.raises(EstimateError, match="route"):
        estimate("72142000", 1, actual_direct=0.2, actual_route="K")


def test_missing_quarter_price_warns():
    e = estimate("72142000", 1, year=2027, quarter="2027-Q2")
    assert any("No official price" in w for w in e.warnings)


def test_search_and_cost_path():
    assert any(h["cn_code"].startswith("7318") for h in goods.search_goods("bolts"))
    assert goods.search_goods("7214 20")[0]["cn_code"] == "72142000"
    path = goods.cost_path(estimate("72142000", 1, price=80.0))
    assert [p["year"] for p in path][0] == 2026 and path[-1]["year"] == 2034
    assert path[-1]["defaults"] == pytest.approx(4.27 * 1.3 * 80)      # no free allocation left in 2034
    assert path[0]["defaults"] < path[-1]["defaults"]
