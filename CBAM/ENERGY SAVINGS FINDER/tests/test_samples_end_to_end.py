"""A year of sample bills through the real extractor pipeline and every check.

The bills were priced by samples/generate_bills.py with its own arithmetic; the package recalculates them
independently, so agreement here means two separate calculations of the PSPCL tariff agree.
"""

import pytest

from energy_savings import from_evidence_many, scan


@pytest.fixture(scope="module")
def bills(sample_docs):
    return from_evidence_many(sample_docs)


@pytest.fixture(scope="module")
def result(bills, sample_site):
    return scan(bills, sample_site)


def f(result, code):
    return next((x for x in result.findings if x.code == code), None)


def test_every_new_bill_field_is_grounded_on_the_page(sample_docs):
    new = {"maximum_demand_kva", "sanctioned_load_kw", "supply_voltage_kv", "kvah_night", "kvah_peak", "kvah_normal",
           "fixed_charges_inr", "energy_charges_inr", "tod_surcharge_inr", "tod_rebate_inr", "fppas_inr",
           "electricity_duty_inr", "idf_inr", "due_date"}
    for doc in sample_docs:
        assert doc.status == "auto_accepted", doc.review_reasons
        got = {fr.path: fr for fr in doc.fields if fr.value is not None}
        assert new <= set(got), new - set(got)
        assert all(got[k].grounding == "exact_quote" for k in new)


def test_extraction_matches_what_was_printed(bills, truth):
    assert len(bills) == 12
    for b, t in zip(sorted(bills, key=lambda b: b.period_start), truth):
        assert b.period_start.isoformat() == t["start"]
        for key, tk in (("units_consumed_kvah", "kvah"), ("maximum_demand_kva", "md"), ("fixed_charges_inr", "fixed"),
                        ("energy_charges_inr", "energy"), ("kvah_night", "night"), ("tod_rebate_inr", "tod_r")):
            assert b.v(key) == pytest.approx(t[tk]), (b.label, key)
        assert b.reading_status == ("estimated" if t["estimated"] else "actual")


def test_tariff_reproduces_eleven_bills_and_catches_the_twelfth(result):
    assert result.connections[0].bills_explained == 11
    mism = f(result, "recalculation_mismatch")
    assert mism.annual_high_inr == pytest.approx((400 - 320) * 210)   # fixed charges on 400 instead of 320 kVA
    assert "Oct 26" in mism.steps[1] and mism.needs_review


def test_power_factor_by_hand(result, truth):
    pf = f(result, "power_factor")
    assert pf.kind == "exact"
    # December 2025 (FY 2025-26): each kVAh saved is worth 6.60 energy + 0.12 FPPAS, less the 8% of it that was
    # night units earning a 1.00 rebate, and no peak surcharge outside June-October.
    dec = truth[0]
    kwh = 70_400  # printed kWh: (current - previous reading) x MF 10
    saved = dec["kvah"] - kwh / 0.98
    night_share = dec["night"] / dec["kvah"]
    by_hand = saved * (6.60 + 0.12 - night_share * 1.00)
    line = next(s for s in pf.steps if s.startswith("01 Dec 25"))
    assert f"saving ₹{by_hand:,.0f}".replace(",", "") in line.replace(",", "")


def test_contract_demand(result):
    cd = f(result, "contract_demand")
    assert cd.kind == "exact"
    assert "375 kVA" in cd.summary                    # 300 kVA peak / 0.8
    assert cd.annual_inr == pytest.approx(20 * 210 * 12)  # billed demand 320 -> 300 kVA every month


def test_avoidable_charges_and_flags(result):
    assert f(result, "late_payment").annual_inr == pytest.approx(9_850)
    assert f(result, "estimated_reading").steps == ["01 Mar 26–01 Apr 26: reading marked estimated / provisional"]
    peak = f(result, "peak_hours")
    assert peak.kind == "flag" and peak.annual_high_inr > 0
    assert f(result, "night_tariff_no_fit") is not None
    assert f(result, "sec_spread") is not None and "2026-02" in " ".join(f(result, "sec_spread").steps)
    dg = f(result, "dg_efficiency")
    assert dg is not None and "2.60 kWh per litre" in dg.summary
    # 3 logged months: 3,550 L made 9,230 kWh; diesel at 3,15,950 / 3,550 = Rs 89.00/L; not scaled to a year
    assert dg.annual_low_inr == pytest.approx((3_550 - 9_230 / 3.0) * 89.0, abs=0.01)
    assert dg.annual_high_inr == pytest.approx((3_550 - 9_230 / 3.4) * 89.0, abs=0.01)


def test_headline_adds_up_without_double_counting(result):
    pf, cd, lps = f(result, "power_factor"), f(result, "contract_demand"), f(result, "late_payment")
    assert result.headline_inr == pytest.approx(result.connections[0].combined_tariff_saving_inr + lps.annual_inr)
    # Here the two fixes do not interact (demand stays under 80% of contract either way), so the combined
    # recalculation equals the sum.
    assert result.connections[0].combined_tariff_saving_inr == pytest.approx(pf.annual_inr + cd.annual_inr, abs=1)
    # Duty and IDF on the sample bills are 13% + 5% of the charges
    assert result.headline_with_taxes_inr == pytest.approx(result.headline_inr * 1.18, rel=1e-6)


def test_low_confidence_value_sends_finding_to_review(sample_docs, sample_site):
    import copy
    docs = copy.deepcopy(sample_docs)
    fr = next(x for x in docs[6].fields if x.path == "maximum_demand_kva")
    fr.confidence, fr.needs_review = 0.55, True
    r = scan(from_evidence_many(docs), sample_site)
    cd = next(x for x in r.findings if x.code == "contract_demand")
    assert cd.needs_review and any("maximum demand" in x for x in cd.review_reasons)
