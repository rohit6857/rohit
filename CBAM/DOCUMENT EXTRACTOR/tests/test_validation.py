import copy

import pytest

from cbam_extractor.documents import DocType, ElectricityBill, FuelInvoice, PrecursorInvoice
from cbam_extractor.validation import gstin_check_char, gstin_is_valid, validate

from conftest import recorded_output


@pytest.mark.parametrize("gstin", ["03AAHFG4321P1ZE", "03ABDFS2468Q1ZQ", "06AACCH3344N1ZH"])
def test_valid_gstins(gstin):
    assert gstin_is_valid(gstin)


@pytest.mark.parametrize("gstin", ["03AAHFG4321P1ZF", "03AAHFG4321P1Z", "3AAHFG4321P1ZE0", "03AAHFG4321P1XE"])
def test_invalid_gstins(gstin):
    assert not gstin_is_valid(gstin)


def test_gstin_check_char():
    assert gstin_check_char("03AAHFG4321P1Z") == "E"


def _codes(doc_type, model):
    return {i.code for i in validate(doc_type, model)}


def test_clean_samples_pass():
    assert _codes(DocType.electricity_bill, ElectricityBill.model_validate(recorded_output("electricity_bill_2026-10"))) == set()
    assert _codes(DocType.precursor_invoice, PrecursorInvoice.model_validate(recorded_output("billet_invoice_MGI-T-5521"))) == set()
    # Coal invoice prints GCV only, which the calculation cannot use directly.
    assert _codes(DocType.fuel_invoice, FuelInvoice.model_validate(recorded_output("coal_invoice_SCT-2026-1142"))) == {"gcv_only"}


def test_meter_mismatch():
    d = recorded_output("electricity_bill_2026-10")
    d["units_consumed_kwh"]["value"] = 1254600
    assert "meter_mismatch" in _codes(DocType.electricity_bill, ElectricityBill.model_validate(d))


def test_period_implausible():
    d = recorded_output("electricity_bill_2026-10")
    d["billing_period_end"]["value"] = "2026-09-01"
    assert "period_implausible" in _codes(DocType.electricity_bill, ElectricityBill.model_validate(d))


def test_invoice_checks():
    d = recorded_output("furnace_oil_lpg_invoice_PE-88315")
    bad = copy.deepcopy(d)
    bad["lines"][0]["quantity"]["value"] = 120.0
    bad["lines"][1]["quantity"]["unit"] = "bags"
    bad["lines"][1]["hsn_code"]["value"] = "72071920"
    bad["parties"]["supplier_gstin"]["value"] = "03AAACP9012R1Z9"
    codes = _codes(DocType.fuel_invoice, FuelInvoice.model_validate(bad))
    assert {"qty_rate_mismatch", "unit_unknown", "hsn_mismatch", "gstin_invalid"} <= codes


# --------------------------------------------------------------------------- savings fields (v0.3)


def _bill_with(**values):
    data = copy.deepcopy(recorded_output("electricity_bill_2026-10"))
    ev = {"page": 1, "source_text": "x", "box": None, "cell": None}
    for k, v in values.items():
        data[k] = {"found": True, "value": v, "unit": "", "evidence": ev, "legibility": "printed", "confidence": 0.95}
    return ElectricityBill.model_validate(data)


def test_old_recorded_bill_has_savings_fields_absent():
    b = ElectricityBill.model_validate(recorded_output("electricity_bill_2026-10"))
    assert b.maximum_demand_kva.value is None and b.other_charges == []
    assert b.reading_status.value == "not_stated" and b.tariff_option.value == "not_stated"


def test_tod_slots_must_add_up():
    ok = _bill_with(kvah_night=100_000, kvah_peak=200_000, kvah_normal=1_011_158)
    assert not [i for i in validate(DocType.electricity_bill, ok) if i.code == "tod_slots_do_not_add_up"]
    bad = _bill_with(kvah_night=100_000, kvah_peak=200_000, kvah_normal=1_101_158)
    assert [i.code for i in validate(DocType.electricity_bill, bad)].count("tod_slots_do_not_add_up") == 1


def test_printed_pf_must_match_kwh_over_kvah():
    # 12,45,600 / 13,11,158 = 0.950
    assert not [i for i in validate(DocType.electricity_bill, _bill_with(average_power_factor=0.95))
                if i.code == "pf_mismatch"]
    assert [i.code for i in validate(DocType.electricity_bill, _bill_with(average_power_factor=0.88))] \
        .count("pf_mismatch") == 1


def test_demand_and_charge_sanity():
    codes = [i.code for i in validate(DocType.electricity_bill, _bill_with(maximum_demand_kva=6_000))]
    assert "demand_implausible" in codes   # contract demand is 1,850 kVA
    codes = [i.code for i in validate(DocType.electricity_bill, _bill_with(tod_rebate_inr=-4_000))]
    assert "negative_charge" in codes
