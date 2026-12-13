import re

import pytest

from cbam_extractor import DocType, Extractor
from cbam_extractor.documents import Classification
from cbam_extractor.llm import ExtractionRefused

from conftest import DOCS, SAMPLE_TYPES, ReplayBackend


def run(name, backend=None, **kw):
    ex = Extractor(backend or ReplayBackend(), **kw)
    return ex.extract(DOCS / name)


def by_type(result, record_type):
    return [r for r in result.records if r.record_type == record_type]


@pytest.mark.parametrize("name", [n for n in SAMPLE_TYPES if not n.endswith(".jpg")])
def test_every_value_traces_to_a_page(name):
    r = run(name)
    for f in r.fields:
        if f.value is None:
            continue
        short = len(re.sub(r"\W", "", f.source_text or "")) < 3  # e.g. an MF of '10' in a table
        allowed = ("exact_quote", "cell", "value_only") if short else ("exact_quote", "cell")
        assert f.grounding in allowed, (f.path, f.grounding, f.grounding_note)
        assert f.box is not None or f.cell is not None
        assert f.page is not None
    for rec in r.records:
        assert rec.evidence and all(e.document_id == r.document_id for e in rec.evidence)


def test_electricity_bill():
    r = run("electricity_bill_2026-10.pdf")
    assert r.status == "auto_accepted", r.review_reasons
    grid, captive = by_type(r, "electricity")
    assert (grid.source, grid.quantity_mwh, grid.period) == ("grid", 1245.6, "2026-10")
    assert (captive.source, captive.quantity_mwh) == ("captive", 18.4)
    assert grid.consumer_number == "LS-3021-004417"
    assert grid.data_quality == "ok" and grid.confidence >= 0.9


def test_fuel_invoices():
    coal = run("coal_invoice_SCT-2026-1142.pdf")
    (rec,) = by_type(coal, "fuel")
    assert (rec.source_stream, rec.quantity, rec.unit, rec.period) == ("coal", 48.5, "t", "2026-10")
    assert rec.supplier_gstin == "03ABDFS2468Q1ZQ"
    # Only GCV printed: a warning, not a blocker.
    assert [i.code for i in coal.issues] == ["gcv_only"]
    assert coal.status == "needs_review"  # the GCV field is flagged for the analyst

    oil = run("furnace_oil_lpg_invoice_PE-88315.pdf")
    assert oil.status == "auto_accepted", oil.review_reasons
    fo, lpg = by_type(oil, "fuel")
    assert (fo.source_stream, fo.quantity, fo.unit) == ("furnace_oil", 12.0, "kL")
    assert (lpg.source_stream, lpg.quantity, lpg.unit, lpg.original_unit) == ("lpg", 1.85, "t", "Kgs")


def test_precursor_invoices():
    billets = run("billet_invoice_MGI-T-5521.pdf")
    assert billets.status == "auto_accepted", billets.review_reasons
    (b,) = by_type(billets, "precursor")
    assert (b.precursor_good, b.quantity_t, b.hsn_code) == ("billet", 250.36, "72071920")
    assert b.heat_numbers == ["H24-1187", "H24-1188", "H24-1191"]
    assert b.mill_test_certificate_refs == ["MTC/2026/10/0457", "MTC/2026/10/0458"]
    assert "Mandi Gobindgarh" in b.supplier_installation_address
    assert b.value_type == "pending"  # supplier SEE still to be collected

    scrap = run("scrap_invoice_SM-0931.pdf")
    assert [p.quantity_t for p in by_type(scrap, "precursor")] == [32.75, 8.4]


def test_production_and_sales():
    prod = run("production_register_2026-10.xlsx")
    assert prod.status == "auto_accepted", prod.review_reasons
    outputs = by_type(prod, "output")
    assert len(outputs) == 10  # the TOTAL row is not an entry
    assert all(o.period == "2026-10" and o.cn_code_suggestion in ("72142090", "72162100") for o in outputs)
    assert all(o.input_material_t > o.tonnes for o in outputs)

    sales = run("tally_sales_register_2026-10.csv")
    assert sales.status == "auto_accepted", sales.review_reasons
    eu = {s.destination_country: s.is_eu for s in by_type(sales, "sale")}
    assert eu == {"Germany": True, "Italy": True, "India": False, "United Arab Emirates": False, "Netherlands": True}
    assert sum(s.tonnes for s in by_type(sales, "sale") if s.is_eu) == pytest.approx(227.4)


def test_scan_goes_to_review_on_faint_fields():
    r = run("electricity_bill_2026-10_scan.jpg")
    assert r.status == "needs_review"
    flagged = [f.path for f in r.fields_needing_review]
    assert flagged == ["meter_number"]
    grid = by_type(r, "electricity")[0]
    assert grid.quantity_mwh == 1245.6 and grid.data_quality == "ok"


def test_misread_number_is_caught():
    def misread(stem, d):
        d["units_consumed_kwh"]["value"] = 1254600  # a 4/5 transposition
        return d

    r = run("electricity_bill_2026-10.pdf", ReplayBackend(misread))
    assert r.status == "needs_review"
    assert any(i.code == "meter_mismatch" for i in r.issues)
    units = next(f for f in r.fields if f.path == "units_consumed_kwh")
    assert units.needs_review and units.confidence < 0.5
    assert by_type(r, "electricity")[0].data_quality == "needs_review"


def test_hallucinated_value_is_ungrounded():
    def invent(stem, d):
        d["lines"][0]["quantity"]["value"] = 52.0
        d["lines"][0]["quantity"]["evidence"]["source_text"] = "52.000 MT"
        return d

    r = run("coal_invoice_SCT-2026-1142.pdf", ReplayBackend(invent))
    q = next(f for f in r.fields if f.path == "lines[0].quantity")
    assert q.grounding == "ungrounded" and q.needs_review
    assert by_type(r, "fuel")[0].data_quality == "needs_review"


def test_missing_required_field():
    def drop(stem, d):
        d["consumer_number"] = {"value": None, "evidence": None, "confidence": 0.0}
        return d

    r = run("electricity_bill_2026-10.pdf", ReplayBackend(drop))
    f = next(f for f in r.fields if f.path == "consumer_number")
    assert f.needs_review and "Required field is missing" in f.issues


def test_duplicates_by_file_and_by_bill():
    ex = Extractor(ReplayBackend())
    first = ex.extract(DOCS / "electricity_bill_2026-10.pdf")
    again = ex.extract(DOCS / "electricity_bill_2026-10.pdf")
    assert again.status == "duplicate" and again.duplicate_of == first.document_id
    scan = ex.extract(DOCS / "electricity_bill_2026-10_scan.jpg")
    assert scan.status == "duplicate" and scan.duplicate_of == first.document_id


def test_user_supplied_type_skips_classification():
    backend = ReplayBackend()
    r = Extractor(backend).extract(DOCS / "billet_invoice_MGI-T-5521.pdf", doc_type="precursor_invoice")
    assert backend.calls == ["extract:precursor_invoice"]
    assert r.classification.source == "user"


def test_low_confidence_classification_needs_review():
    backend = ReplayBackend(classification=Classification(
        doc_type=DocType.precursor_invoice, confidence=0.5, language="en", reason="unclear", printed_page_total=0))
    r = run("billet_invoice_MGI-T-5521.pdf", backend)
    assert r.status == "needs_review"
    assert any("guessed with confidence" in x for x in r.review_reasons)


def test_unknown_document():
    backend = ReplayBackend(classification=Classification(
        doc_type=DocType.unknown, confidence=0.9, language="en", reason="a brochure", printed_page_total=0))
    r = run("billet_invoice_MGI-T-5521.pdf", backend)
    assert r.status == "unsupported" and not r.records
    assert backend.calls == ["classify"]


def test_refusal_is_reported_not_raised():
    class Refusing(ReplayBackend):
        def extract(self, doc, doc_type):
            raise ExtractionRefused("extract: model declined (None)")

    r = run("billet_invoice_MGI-T-5521.pdf", Refusing())
    assert r.status == "failed" and "declined" in r.error
    assert r.model_calls and r.model_calls[0]["purpose"] == "classify"
