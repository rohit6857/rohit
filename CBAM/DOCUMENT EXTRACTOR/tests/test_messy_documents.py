"""The paperwork as it really arrives: bilingual bills, handwriting, stamps, photos, credit notes, messy exports."""

import json
import shutil

import pytest
from PIL import Image, ImageEnhance, ImageFilter

from cbam_extractor import DocType, Extractor, Installation, cli, extract_batch, llm
from cbam_extractor.documents import Classification

from conftest import DOCS, ReplayBackend


def run(name, backend=None, **kw):
    return Extractor(backend or ReplayBackend(), **kw).extract(name if isinstance(name, list) else DOCS / name)


def field(result, path):
    return next(f for f in result.fields if f.path == path)


def by_type(result, record_type):
    return [r for r in result.records if r.record_type == record_type]


# --------------------------------------------------------------------------- bilingual, bi-monthly, two meters


def test_bilingual_bill_grounds_gurmukhi_and_transliteration():
    r = run("electricity_bill_bimonthly_2meters_pa.pdf")
    assert not r.issues, r.issues
    date = field(r, "bill_date")  # printed as ੦੨/੧੧/੨੦੨੬
    assert date.value == "2026-11-02" and date.grounding == "exact_quote" and not date.needs_review
    name = field(r, "consumer_name")  # printed only in Gurmukhi
    assert name.grounding == "exact_quote"
    assert any("Transliterated" in n for n in name.issues)
    assert name.confidence == pytest.approx(0.9 * 0.95, abs=1e-3)


def test_two_month_bill_is_split_by_days():
    r = run("electricity_bill_bimonthly_2meters_pa.pdf")
    grid = by_type(r, "electricity")
    assert [g.period for g in grid] == ["2026-08", "2026-09", "2026-10"]
    assert [round(g.allocated_share * 61) for g in grid] == [3, 30, 28]
    assert sum(g.quantity_mwh for g in grid) == pytest.approx(560.2)
    assert all(g.allocation == "pro_rata_days" and g.period_start == "2026-08-28" for g in grid)


def test_second_meter_is_checked():
    def misread(stem, d):
        d["additional_meters"][0]["units_kwh"]["value"] = 32500
        return d

    r = run("electricity_bill_bimonthly_2meters_pa.pdf", ReplayBackend(misread))
    codes = {i.code for i in r.issues}
    assert {"meter_mismatch", "meters_do_not_add_up"} <= codes
    assert field(r, "additional_meters[0].units_kwh").needs_review


def test_kvah_only_bill_estimates_kwh_for_review():
    def kvah_only(stem, d):
        d["units_consumed_kwh"] = {"found": False}
        return d

    r = run("electricity_bill_bimonthly_2meters_pa.pdf", ReplayBackend(kvah_only))
    grid = by_type(r, "electricity")
    assert sum(g.quantity_mwh for g in grid) == pytest.approx(589.684 * 0.95, rel=1e-6)
    assert all(g.estimated_from_kvah and g.data_quality == "needs_review" for g in grid)
    assert any(i.code == "kvah_only" for i in r.issues)

    def no_pf(stem, d):
        d = kvah_only(stem, d)
        d["average_power_factor"] = {"found": False}
        return d

    r = run("electricity_bill_bimonthly_2meters_pa.pdf", ReplayBackend(no_pf))
    assert not by_type(r, "electricity")  # flag, never guess a power factor
    assert any("ask the DISCOM" in i.message for i in r.issues)


# --------------------------------------------------------------------------- handwriting


def test_handwritten_register():
    r = run("production_book_kachha_2026-11.jpg")
    outputs = by_type(r, "output")
    assert [o.tonnes for o in outputs] == [88.25, 86.05, 91.02, 84.1, 57.3]  # no total row
    assert outputs[1].product_description == "TMT 12mm"  # 'do' resolved to the row above
    assert field(r, "entries[1].product_description").legibility == "ditto"
    corrected = field(r, "entries[2].quantity_produced")
    assert corrected.legibility == "corrected" and corrected.needs_review
    assert all(f.grounding == "model_box" for f in r.fields if f.value is not None)
    # Handwriting is read, but every figure gets a human look before it counts.
    assert r.status == "needs_review" and all(o.data_quality == "needs_review" for o in outputs)
    assert all(o.period == "2026-11" and o.plant_name == "Gobind Steel (Unit-II)" for o in outputs)


def test_stamp_over_quantity_goes_to_review():
    r = run("billet_invoice_MGI-T-5521_stamped_photo.jpg")
    q = field(r, "lines[0].quantity")
    assert q.legibility == "stamped_over" and q.needs_review
    assert "Read from stamped over text" in q.issues
    assert not field(r, "parties.invoice_number").needs_review
    assert by_type(r, "precursor")[0].quantity_t == 250.36


# --------------------------------------------------------------------------- invoices


def test_freight_line_is_not_fuel_and_ship_to_is_kept():
    r = run("coke_invoice_KC-2207_unit2.pdf")
    assert r.status == "auto_accepted", r.review_reasons
    (coke,) = by_type(r, "fuel")
    assert (coke.source_stream, coke.quantity, coke.unit) == ("coke", 24.6, "t")
    assert "Mandi Gobindgarh" in coke.ship_to_address


def test_credit_note_subtracts_quantity():
    r = run("coke_credit_note_KC-CN-0041.pdf")
    (rec,) = by_type(r, "fuel")
    assert rec.quantity == pytest.approx(-0.38) and rec.document_kind == "credit_note"
    assert rec.reference_invoice_number == "KC/2207"
    assert any("subtracts from KC/2207" in n for n in rec.notes)


@pytest.mark.parametrize("kind,reason,code", [
    ("credit_note", "rate_difference", None),
    ("delivery_challan", "not_a_note", "not_a_tax_invoice"),
    ("proforma_invoice", "not_a_note", "not_a_tax_invoice"),
])
def test_documents_that_move_no_quantity(kind, reason, code):
    def change(stem, d):
        d["parties"]["document_kind"], d["parties"]["note_reason"] = kind, reason
        return d

    r = run("coke_credit_note_KC-CN-0041.pdf", ReplayBackend(change))
    assert not r.records
    if code:
        assert any(i.code == code for i in r.issues)


def test_misread_gstin_gets_a_suggestion():
    def ocr(stem, d):
        d["parties"]["buyer_gstin"]["value"] = "O3AAHFG4321P1ZE"  # letter O for zero
        return d

    r = run("billet_invoice_MGI-T-5521.pdf", ReplayBackend(ocr))
    (issue,) = [i for i in r.issues if i.code == "gstin_invalid"]
    assert "03AAHFG4321P1ZE" in issue.message


# --------------------------------------------------------------------------- weighbridge


def test_weighbridge_slip():
    r = run("weighbridge_slip_7781_PB10JK5521.jpg")
    assert not r.issues
    (w,) = by_type(r, "weighment")
    assert (w.net_t, w.vehicle_number, w.date) == (24.22, "PB10JK5521", "2026-11-06")

    def bad(stem, d):
        d["net_weight"]["value"] = 24820
        return d

    r = run("weighbridge_slip_7781_PB10JK5521.jpg", ReplayBackend(bad))
    assert any(i.code == "weights_mismatch" for i in r.issues)


# --------------------------------------------------------------------------- messy Tally export


def test_messy_tally_export():
    r = run("tally_sales_register_messy_2026-11.xlsx")
    sales = by_type(r, "sale")
    assert [s.tonnes for s in sales] == [120.45, 35.0, 12.5, 4.25, 64.2]  # subtotal and grand total skipped
    assert all(f.grounding == "cell" for f in r.fields if f.value is not None), \
        [(f.path, f.grounding_note) for f in r.fields if f.value is not None and f.grounding != "cell"]
    assert sales[2].voucher_number == "GSRM/DOM/902"  # continuation row takes the voucher above
    assert sales[3].cbam_good is False and any(i.code == "not_cbam_steel" for i in r.issues)
    assert sum(s.tonnes for s in sales if s.is_eu and s.cbam_good) == pytest.approx(184.65)
    warnings = " ".join(r.input_warnings)
    assert "formula cell(s) have no saved value" in warnings and "is hidden" in warnings
    assert r.status == "needs_review"


# --------------------------------------------------------------------------- one bill, two photos


def test_bill_in_two_photos_is_one_document():
    parts = [DOCS / "electricity_bill_2026-10_photo_part1.jpg", DOCS / "electricity_bill_2026-10_photo_part2.jpg"]
    r = run(parts)
    assert r.page_count == 2 and r.file_names == [p.name for p in parts]
    assert {f.page for f in r.fields if f.value is not None} == {1, 2}
    grid = by_type(r, "electricity")[0]
    assert grid.quantity_mwh == 1245.6
    assert field(r, "total_amount_inr").page == 2


def test_missing_pages_are_flagged():
    backend = ReplayBackend(classification=Classification(
        doc_type=DocType.electricity_bill, confidence=0.97, language="en", reason="bill", printed_page_total=2))
    r = run("electricity_bill_2026-10.pdf", backend)
    assert r.status == "needs_review"
    assert any("says it has 2 pages but 1 were uploaded" in x for x in r.review_reasons)


# --------------------------------------------------------------------------- photo quality, broken text layers


@pytest.mark.parametrize("damage,expect", [
    (lambda im: im.filter(ImageFilter.GaussianBlur(2.5)), "blurred"),
    (lambda im: ImageEnhance.Brightness(im).enhance(0.3), "too dark"),
    (lambda im: ImageEnhance.Contrast(im).enhance(0.18), "faded"),
])
def test_poor_photos_are_flagged_and_discounted(tmp_path, damage, expect):
    src = DOCS / "electricity_bill_2026-10_scan.jpg"
    bad = tmp_path / src.name  # same name, so the replayed reading is the same
    damage(Image.open(src)).save(bad, quality=80)
    good, poor = run(src.name), run(bad)
    assert any(expect in w for w in poor.input_warnings), poor.input_warnings
    assert field(poor, "units_consumed_kwh").confidence < field(good, "units_consumed_kwh").confidence
    assert poor.status == "needs_review"


def test_text_layer_that_disagrees_with_the_image_is_dropped():
    # As with a legacy Hindi font: Claude reads the image, but the PDF text layer holds other characters.
    def from_image(stem, d):
        for k, v in d.items():
            if isinstance(v, dict) and v.get("found"):
                v["evidence"]["source_text"] = "मूल्य " + str(v["value"])
        return d

    r = run("electricity_bill_2026-10.pdf", ReplayBackend(from_image))
    assert any("text layer does not match the image" in w for w in r.input_warnings)
    assert field(r, "units_consumed_kwh").grounding == "model_box"


# --------------------------------------------------------------------------- long registers


def test_long_register_is_extracted_in_chunks(tmp_path):
    from cbam_extractor.loaders import load_document, split_for_extraction

    path = tmp_path / "long_sales.csv"
    rows = ["Date,Voucher,Party,Qty"] + [f"0{1 + i % 9}-11-2026,V{i},Party {i},{10 + i % 7}.000" for i in range(700)]
    path.write_text("\n".join(rows))
    chunks = split_for_extraction(load_document(path))
    assert len(chunks) == 3
    assert all("V0" not in c.pages[0].text.split("extract from these")[-1] for c in chunks[1:])
    assert all("A1=Date" in c.pages[0].text for c in chunks)  # headings repeated

    class Chunked(ReplayBackend):
        def extract(self, doc, doc_type):
            import re

            first, last = map(int, re.search(r"rows (\d+) to (\d+)", doc.chunk_note).groups())
            entries = [{
                "voucher_date": {"value": None}, "voucher_number": {"value": f"V{r - 2}", "evidence": {
                    "page": 1, "source_text": f"V{r - 2}", "box": None, "cell": f"long_sales!B{r}"}, "confidence": 0.95},
                "buyer_name": {"value": None}, "destination_country": {"value": None},
                "product_description": {"value": None}, "hsn_code": {"value": None},
                "quantity": {"value": None, "unit": None}, "value_inr": {"value": None, "unit": None},
            } for r in range(max(first, 2), last + 1)]
            data = {"company_name": {"value": None}, "period_start": {"value": None}, "period_end": {"value": None},
                    "entries": entries}
            from cbam_extractor.documents import SalesRegister
            return SalesRegister.model_validate(data), llm.CallInfo("extract", "replay", "replay", "end_turn")

    r = Extractor(Chunked()).extract(path, doc_type="sales_register")
    assert len(r.model_calls) == 3
    numbers = [e["voucher_number"]["value"] for e in r.extraction["entries"]]
    assert numbers == [f"V{i}" for i in range(700)]
    assert all(f.grounding == "cell" for f in r.fields if f.value is not None)


# --------------------------------------------------------------------------- batch report


UNIT1 = Installation(installation_id="unit-1", name="Ludhiana", electricity_consumer_numbers=["LS-3021-004417"],
                     address_keywords=["Focal Point"], plant_name_keywords=["Re-Rolling Mills (Sample)"])
UNIT2 = Installation(installation_id="unit-2", name="Mandi Gobindgarh",
                     electricity_consumer_numbers=["3002-LS-118845"], address_keywords=["Mandi Gobindgarh 147301"],
                     plant_name_keywords=["Unit-II"])


def test_weighbridge_reconciles_with_invoice_and_credit_note():
    ex = Extractor(ReplayBackend())
    items = ["coke_invoice_KC-2207_unit2.pdf", "coke_credit_note_KC-CN-0041.pdf", "weighbridge_slip_7781_PB10JK5521.jpg"]
    report = extract_batch(ex, [DOCS / i for i in items])
    assert not [g for g in report.gaps if g.code.startswith("weighment")]

    report = extract_batch(Extractor(ReplayBackend()), [DOCS / items[0], DOCS / items[2]])
    (gap,) = [g for g in report.gaps if g.code == "weighment_mismatch"]
    assert "24.220 t" in gap.message and "24.600 t" in gap.message


def test_batch_report_finds_what_is_missing():
    names = ["electricity_bill_2026-10.pdf", "electricity_bill_bimonthly_2meters_pa.pdf",
             "production_register_2026-10.xlsx", "production_book_kachha_2026-11.jpg",
             "coal_invoice_SCT-2026-1142.pdf", "coke_invoice_KC-2207_unit2.pdf", "billet_invoice_MGI-T-5521.pdf"]
    report = extract_batch(Extractor(ReplayBackend()), [DOCS / n for n in names], installations=[UNIT1, UNIT2],
                           period=("2026-09", "2026-11"))
    codes = {g.code for g in report.gaps}
    missing = [g.message for g in report.gaps if g.code == "electricity_bill_missing"]
    assert any("LS-3021-004417" in m and "2026-09" in m and "2026-11" in m for m in missing)
    assert any("3002-LS-118845" in m and "2026-11" in m for m in missing)
    assert any(g.code == "production_without_electricity" and g.period == "2026-11" for g in report.gaps)
    assert {"ncv_missing", "see_pending"} <= codes
    # No ship-to on the coal and billet invoices: which plant got them is a question for a person.
    (unassigned,) = [g for g in report.gaps if g.code == "installation_unassigned"]
    assert unassigned.message.startswith("2 record(s)")
    by_inst = {(r.record_type, r.installation_id) for r in report.records}
    assert ("fuel", "unit-2") in by_inst and ("output", "unit-2") in by_inst and ("electricity", "unit-1") in by_inst


def test_batch_without_plant_map_warns_about_several_plants():
    names = ["electricity_bill_2026-10.pdf", "electricity_bill_bimonthly_2meters_pa.pdf"]
    report = extract_batch(Extractor(ReplayBackend()), [DOCS / n for n in names])
    assert any(g.code == "several_plants" for g in report.gaps)


def test_cli_one_document_from_two_photos_and_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(llm, "ClaudeBackend", lambda **kw: ReplayBackend())
    parts = [str(DOCS / "electricity_bill_2026-10_photo_part1.jpg"), str(DOCS / "electricity_bill_2026-10_photo_part2.jpg")]
    report = tmp_path / "report.json"
    cli.main(parts + ["--as-one", "--out", str(tmp_path), "--report", str(report)])
    data = json.loads((tmp_path / "electricity_bill_2026-10_photo_part1.json").read_text())
    assert data["page_count"] == 2
    assert json.loads(report.read_text())["documents"][0]["file_names"] == [p.split("/")[-1] for p in parts]
    assert "1 documents" in capsys.readouterr().err
