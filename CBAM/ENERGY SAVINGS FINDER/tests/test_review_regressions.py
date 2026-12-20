"""One test per issue the independent code review found, so they stay fixed."""

import copy

import pytest

from energy_savings import Site, from_evidence, from_evidence_many, scan

from conftest import bill, months


def codes(r):
    return {f.code: f for f in r.findings}


def base(**kw):
    v = dict(contract_demand_kva=500, maximum_demand_kva=280, units_consumed_kwh=100_000, units_consumed_kvah=113_636)
    v.update(kw)
    return v


def test_bill_outside_tariff_years_is_a_note_not_a_crash():
    bills = [bill("2025-03-01", "2025-04-01", **base())] + [bill(s, e, **base()) for s, e in months(2025, 4, 11)]
    r = scan(bills)
    assert "power_factor" in codes(r)
    assert any("No PSPCL tariff covers 2025-03-01" in n for n in r.connections[0].notes)


def test_night_option_without_slots_is_a_note_not_a_crash():
    bills = [bill(s, e, option="night", **base()) for s, e in months(2026, 4, 2)]
    r = scan(bills)
    assert r.connections[0].notes


def test_contract_demand_cut_stops_at_smallest_category():
    bills = [bill(s, e, **base(contract_demand_kva=100, maximum_demand_kva=30, units_consumed_kwh=8_000,
                               units_consumed_kvah=8_100)) for s, e in months(2026, 4, 12)]
    cd = codes(scan(bills))["contract_demand"]
    assert "55 kVA" in cd.summary              # MS starts above 50 kVA in FY 2026-27
    assert any("Small Power" in s for s in cd.steps)


def test_peak_hours_with_bill_past_last_tariff_file():
    bills = [bill("2026-07-01", "2026-08-01", **base(tod_surcharge_inr=20_000)),
             bill("2027-03-10", "2027-04-10", **base())]
    r = scan(bills)   # must not raise
    assert "peak_hours" in codes(r)


def test_peak_hours_over_two_summers_is_one_season_a_year():
    bills = [bill(s, e, **base(tod_surcharge_inr=12_500 if m in (7, 8, 9, 10) else None))
             for s, e in months(2025, 4, 24) for m in [int(s[5:7])]]
    p = codes(scan(bills))["peak_hours"]
    # 4 bills a summer x 12,500 = 50,000 a season, 2 seasons in the bills (244 season days)
    assert p.annual_inr == pytest.approx(100_000 * 122 / 244)


def test_no_consumer_number_bills_are_not_merged_as_duplicates():
    a = bill("2026-10-01", "2026-11-01", consumer=None, **base())
    b = bill("2026-10-01", "2026-11-01", consumer=None, **base(contract_demand_kva=200, maximum_demand_kva=150))
    a.bill_id, b.bill_id = "a", "b"
    r = scan([a, b])
    assert not r.duplicates_dropped and len(r.connections) == 2


def test_site_months_need_every_connection():
    from energy_savings.model import ProductionMonth
    a = [bill(s, e, consumer="A", **base()) for s, e in months(2026, 1, 12)]
    b = [bill(s, e, consumer="B", **base(contract_demand_kva=300)) for s, e in months(2026, 1, 6)]
    site = Site(production=[ProductionMonth(month=f"2026-{m:02d}", tonnes=100) for m in range(1, 13)])
    r = scan(a + b, site)
    # Months 7-12 lack connection B, so only months 1-6 count; they all look alike: no spread flagged.
    assert "sec_spread" not in codes(r)


def test_power_factor_annualised_over_usable_bills_only():
    bills = [bill(s, e, **base()) for s, e in months(2026, 4, 8)]
    bills += [bill(s, e, **base(contract_demand_kva=None)) for s, e in months(2026, 12, 4)]
    pf = codes(scan(bills))["power_factor"]
    days = sum(b.days for b in bills[:8])
    assert pf.annual_inr == pytest.approx((113_636 - 100_000 / 0.98) * 5.90 * 8 * 365 / days, abs=0.01)
    assert pf.kind == "estimate"


def test_headline_excludes_assumed_demand_saving():
    # Demand near contract, PF 0.85: the PF finding's demand part is only the top of its range.
    bills = [bill(s, e, **base(maximum_demand_kva=490, units_consumed_kwh=150_000, units_consumed_kvah=176_470))
             for s, e in months(2026, 4, 12)]
    r = scan(bills)
    pf = codes(r)["power_factor"]
    assert pf.annual_high_inr > pf.annual_inr
    assert r.headline_inr == pytest.approx(pf.annual_inr, abs=1)


def test_zero_maximum_demand_is_ignored():
    bills = [bill(s, e, **base(maximum_demand_kva=0)) for s, e in months(2026, 4, 3)]
    r = scan(bills)
    assert "contract_demand" not in codes(r)


def test_bad_date_from_model_skips_the_bill(sample_docs):
    doc = copy.deepcopy(sample_docs[0])
    for f in doc.fields:
        if f.path == "billing_period_end":
            f.value = "05/01/2026"     # DD/MM/YYYY is understood
    assert from_evidence(doc).period_end.isoformat() == "2026-01-05"
    for f in doc.fields:
        if f.path == "billing_period_end":
            f.value = "Jan 2026"
    assert from_evidence(doc) is None


def test_units_are_normalised(sample_docs):
    doc = copy.deepcopy(sample_docs[0])
    kwh = next(f.value for f in doc.fields if f.path == "units_consumed_kwh")
    kvah = next(f.value for f in doc.fields if f.path == "units_consumed_kvah")
    for f in doc.fields:
        if f.path == "maximum_demand_kva":
            f.unit = "KW"
        if f.path == "contract_demand_kva":
            f.unit = "HP"
    b = from_evidence(doc)
    assert b.v("maximum_demand_kva") == pytest.approx(252 / (kwh / kvah))
    assert "kVA = kW ÷ PF" in b.r("maximum_demand_kva").note
    assert b.r("contract_demand_kva").needs_review


def test_demand_estimate_counts_in_flagged_range():
    bills = [bill(s, e, **base(contract_demand_kva=300, maximum_demand_kva=340 if i < 6 else 250,
                               units_consumed_kwh=60_000, units_consumed_kvah=61_000))
             for i, (s, e) in enumerate(months(2026, 4, 6))] 
    r = scan(bills)
    d = codes(r)["demand_exceeded"]
    assert d.kind == "estimate" and d.annual_inr > 0
    assert r.flagged_high_inr >= d.annual_high_inr
