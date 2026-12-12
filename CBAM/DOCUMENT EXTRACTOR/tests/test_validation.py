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
