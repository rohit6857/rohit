"""Edge cases: what the checks do with thin, odd or doubtful bills."""

from pathlib import Path

import pytest

from energy_savings import Site, from_csv, scan
from energy_savings.checks import prepare

from conftest import bill, months


def year(**kw):
    return [bill(s, e, **kw) for s, e in months(2026, 4, 12)]


def codes(r):
    return {f.code: f for f in r.findings}


def test_good_power_factor_is_screened_out():
    r = scan(year(contract_demand_kva=300, maximum_demand_kva=260, units_consumed_kwh=50_000,
                  units_consumed_kvah=50_500))
    c = codes(r)
    assert c["power_factor_ok"].kind == "info" and "power_factor" not in c
    assert c["contract_demand_ok"].kind == "info"   # 260 / 0.8 = 325 > 300: nothing to cut
    assert r.headline_inr == 0


def test_short_history_is_scaled_and_marked_estimate():
    bills = [bill(s, e, contract_demand_kva=500, maximum_demand_kva=280, units_consumed_kwh=100_000,
                  units_consumed_kvah=113_636) for s, e in months(2026, 4, 3)]
    c = codes(scan(bills))
    pf = c["power_factor"]
    assert pf.kind == "estimate"
    assert pf.annual_inr == pytest.approx((113_636 - 100_000 / 0.98) * 5.90 * 3 * 365 / 91, abs=0.01)
    assert c["contract_demand"].kind == "estimate"
    assert any("seasonal peak" in a for a in c["contract_demand"].assumptions)
    assert c["coverage"].kind == "info"


def test_kvah_worked_out_from_kwh_and_pf():
    b = bill("2026-05-01", "2026-06-01", contract_demand_kva=500, units_consumed_kwh=100_000,
             average_power_factor=0.88)
    assert b.kvah() == pytest.approx(113_636.36, abs=0.01)


def test_missing_contract_demand_is_reported_not_crashed():
    r = scan([bill("2026-05-01", "2026-06-01", units_consumed_kwh=100_000, units_consumed_kvah=113_636)])
    assert any("contract demand" in s for s in codes(r)["coverage"].steps)


def test_demand_above_contract_with_printed_surcharge():
    bills = year(contract_demand_kva=300, maximum_demand_kva=250, units_consumed_kwh=60_000, units_consumed_kvah=61_000)
    bills[3] = bill(*months(2026, 7, 1)[0], contract_demand_kva=300, maximum_demand_kva=340,
                    units_consumed_kwh=60_000, units_consumed_kvah=61_000, demand_surcharge_inr=30_000)
    c = codes(scan(bills))
    d = c["demand_exceeded"]
    assert d.kind == "exact"
    # raise to 340 x 1.05 = 357 -> 360 kVA: fixed charges go from max(240, 250)=250 to max(288, 250)=288 kVA
    # on 11 months and 300 -> 340 on the peak month
    extra = (288 - 250) * 210 * 11 + (340 - 300) * 210
    assert d.annual_inr == pytest.approx(max(30_000 - extra, 0))
    assert "contract_demand" not in c


def test_night_tariff_sure_and_maybe():
    sure = dict(kvah_night=90_000, kvah_peak=1_000, kvah_normal=6_000)     # day use 7,000 <= 9,000
    maybe = dict(kvah_night=80_000, kvah_peak=3_000, kvah_normal=14_000)   # 17,000 > 8,000, may be 6-10 AM
    bills = []
    for i, (s, e) in enumerate(months(2026, 4, 12)):
        slots = sure if i % 2 == 0 else maybe
        bills.append(bill(s, e, contract_demand_kva=500, maximum_demand_kva=450, units_consumed_kwh=95_000,
                          units_consumed_kvah=sum(slots.values()), **slots))
    n = codes(scan(bills))["night_tariff"]
    assert n.kind == "estimate"
    assert 0 < n.annual_low_inr < n.annual_high_inr
    # Each sure month saves at least half the fixed charges: 450 kVA x 210 x 50%
    assert n.annual_low_inr >= 6 * 450 * 210 * 0.5
    assert any("MRI" in a for a in n.assumptions)


def test_category_mismatch():
    r = scan(year(contract_demand_kva=500, maximum_demand_kva=300, units_consumed_kwh=60_000,
                  units_consumed_kvah=62_000, category="MS Industrial"))
    assert codes(r)["category_mismatch"].kind == "flag"


def test_piu_setting_vs_bill():
    r = scan(year(contract_demand_kva=500, maximum_demand_kva=300, units_consumed_kwh=60_000,
                  units_consumed_kvah=62_000, category="LS PIU"), Site(industry="general"))
    assert "category_mismatch" in codes(r)


def test_duplicates_and_connections():
    a = year(consumer="A", contract_demand_kva=500, maximum_demand_kva=300, units_consumed_kwh=60_000,
             units_consumed_kvah=70_000)
    b = year(consumer="B", contract_demand_kva=200, maximum_demand_kva=150, units_consumed_kwh=30_000,
             units_consumed_kvah=30_300)
    r = scan(a + b + [a[0]])
    assert len(r.connections) == 2 and len(r.duplicates_dropped) == 1
    assert {f.connection for f in r.findings if f.code == "power_factor"} == {"A"}


def test_extraction_issue_becomes_bill_arithmetic_flag():
    bills = year(contract_demand_kva=500, maximum_demand_kva=300, units_consumed_kwh=60_000, units_consumed_kvah=62_000)
    bills[0].extraction_issues = ["meter_mismatch: (5,130 - 4,512) x MF 20 = 12,360 kWh, bill says 12,600"]
    f = codes(scan(bills))["bill_arithmetic"]
    assert f.needs_review


def test_tod_amount_kept_from_bill_when_no_slots():
    b = bill("2026-07-01", "2026-08-01", contract_demand_kva=500, maximum_demand_kva=300,
             units_consumed_kwh=100_000, units_consumed_kvah=110_000, tod_surcharge_inr=22_000)
    ctx = prepare(Site(), [b])
    u = ctx.usages[b.bill_id]
    from energy_savings.simulate import simulate
    assert simulate(u.scaled(55_000)).tod_surcharge == pytest.approx(11_000)


def test_csv_parsing(tmp_path: Path):
    p = tmp_path / "bills.csv"
    p.write_text("period_start,period_end,contract_demand_kva,units_consumed_kvah,fixed_charges_inr\n"
                 "01/05/2026,01/06/2026,500,\"1,13,636\",\"84,000.00\"\n")
    (b,) = from_csv(p)
    assert b.period_start.isoformat() == "2026-05-01" and b.v("units_consumed_kvah") == 113_636
    assert b.v("fixed_charges_inr") == 84_000 and b.r("fixed_charges_inr").source == "typed"
    p.write_text("period_start,period_end,units_consumed_kvah\n2026-05-01,2026-06-01,abc\n")
    with pytest.raises(ValueError, match="row 2"):
        from_csv(p)


def test_old_extractions_without_new_fields_still_work():
    """A bill extracted before the savings fields existed (the CBAM sample) gives what it can."""
    import json
    from cbam_extractor import Extractor
    from cbam_extractor.documents import SCHEMA_BY_TYPE
    from cbam_extractor.llm import CallInfo
    from energy_savings import from_evidence

    root = Path(__file__).resolve().parents[2] / "DOCUMENT EXTRACTOR" / "samples"

    class Replay:
        def classify(self, doc):
            raise AssertionError

        def extract(self, doc, t):
            d = json.loads((root / "model_outputs" / f"{doc.path.stem}.json").read_text())
            return SCHEMA_BY_TYPE[t].model_validate(d), CallInfo("x", "r", "r", "end_turn")

    doc = Extractor(backend=Replay()).extract(root / "docs" / "electricity_bill_2026-10.pdf", doc_type="electricity_bill")
    b = from_evidence(doc)
    assert b.v("units_consumed_kvah") == 1_311_158 and b.v("maximum_demand_kva") is None
    r = scan([b])
    pf = codes(r)["power_factor"]
    assert pf.kind == "estimate"          # one month only
    assert any("had no energy and ToD lines read, so the tariff could not be checked" in a for a in pf.assumptions)


def test_contract_demand_changed_mid_year_uses_bills_since_change():
    bills = [bill(s, e, contract_demand_kva=600 if i < 4 else 450, maximum_demand_kva=260, units_consumed_kwh=60_000,
                  units_consumed_kvah=61_000) for i, (s, e) in enumerate(months(2026, 4, 12))]
    r = scan(bills)
    cd = codes(r)["contract_demand"]
    assert cd.bills_used == 8 and "450 kVA can come down to 325 kVA" in cd.summary
    # 8 monthly bills (Aug-Mar, 243 days) at Rs 21,000 each, scaled by days to a year
    assert cd.annual_inr == pytest.approx((360 - 260) * 210 * 8 * 365 / 243, abs=0.01)
    assert any("changed during these bills" in s for s in r.connections[0].combined_steps)
