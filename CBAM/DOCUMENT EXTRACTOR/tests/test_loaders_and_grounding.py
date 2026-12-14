import pytest

from cbam_extractor.fields import Evidence, PixelBox
from cbam_extractor.grounding import ground
from cbam_extractor.loaders import UnsupportedDocument, load_document, resized_size

from conftest import DOCS, recorded_output


def test_resized_size_matches_vision_guide():
    # Standard-tier examples from the vision coordinates guide.
    assert resized_size(1920, 1080, 1568, 1568) == (1456, 819)
    assert resized_size(1075, 1520, 1568, 1568) == (924, 1307)
    # Images already inside the limits are untouched.
    assert resized_size(800, 600) == (800, 600)


def test_pdf_loader_keeps_text_layer_and_image():
    doc = load_document(DOCS / "electricity_bill_2026-10.pdf")
    assert doc.document_id.startswith("doc_") and len(doc.sha256) == 64
    (page,) = doc.pages
    assert page.kind == "pdf" and page.has_text_layer
    assert "12,45,600" in page.text
    w, h = page.image_size
    assert resized_size(w, h) == (w, h)  # Claude will not resize it again
    assert page.image_png.startswith(b"\x89PNG")


def test_image_loader_has_no_text_layer():
    doc = load_document(DOCS / "electricity_bill_2026-10_scan.jpg")
    (page,) = doc.pages
    assert page.kind == "image" and not page.has_text_layer
    assert resized_size(*page.image_size) == page.image_size


def test_spreadsheet_loaders_address_cells():
    xl = load_document(DOCS / "production_register_2026-10.xlsx")
    assert xl.pages[0].sheet_name == "Oct-2026"
    assert xl.pages[0].cells["Oct-2026!C4"] == "72142090"
    assert "E4=" in xl.pages[0].text
    sheet = load_document(DOCS / "tally_sales_register_2026-10.csv")
    assert sheet.pages[0].cells["tally_sales_register_2026-10!D2"] == "Germany"


def test_unsupported_file(tmp_path):
    f = tmp_path / "notes.docx"
    f.write_bytes(b"PK")
    with pytest.raises(UnsupportedDocument):
        load_document(f)


@pytest.fixture(scope="module")
def bill():
    return load_document(DOCS / "electricity_bill_2026-10.pdf")


def _ev(data, field):
    return Evidence.model_validate(data[field]["evidence"])


def test_exact_quote_gives_pdf_box(bill):
    data = recorded_output("electricity_bill_2026-10")
    g = ground(bill, 1245600, _ev(data, "units_consumed_kwh"))
    assert g.method == "exact_quote" and g.page == 1 and g.value_in_quote
    # The PDF-derived box should agree with where the generator drew the text.
    model_box = data["units_consumed_kwh"]["evidence"]["box"]
    w, h = bill.pages[0].image_size
    assert g.box.y0 == pytest.approx(model_box["y0"] / h, abs=0.01)
    assert 0 <= g.box.x0 < g.box.x1 <= 1


def test_paraphrased_quote_falls_back_to_number(bill):
    ev = Evidence(page=1, source_text="Units consumed: 1245600 kWh", box=PixelBox(x0=100, y0=800, x1=900, y1=840), cell=None)
    g = ground(bill, 1245600, ev)
    assert g.method == "value_only"


def test_invented_value_is_ungrounded(bill):
    ev = Evidence(page=1, source_text="Units Consumed (kWh): 9,99,999", box=None, cell=None)
    g = ground(bill, 999999, ev)
    assert g.method == "ungrounded"


def test_value_missing_from_quote_is_flagged(bill):
    data = recorded_output("electricity_bill_2026-10")
    g = ground(bill, 1254600, _ev(data, "units_consumed_kwh"))
    assert not g.value_in_quote


def test_dates_match_day_first(bill):
    data = recorded_output("electricity_bill_2026-10")
    g = ground(bill, "2026-09-28", _ev(data, "billing_period_start"))
    assert g.method == "exact_quote" and g.value_in_quote


def test_scan_uses_model_box():
    doc = load_document(DOCS / "electricity_bill_2026-10_scan.jpg")
    data = recorded_output("electricity_bill_2026-10_scan")
    g = ground(doc, 1245600, _ev(data, "units_consumed_kwh"))
    assert g.method == "model_box" and g.box is not None


def test_cells_are_checked():
    doc = load_document(DOCS / "production_register_2026-10.xlsx")
    data = recorded_output("production_register_2026-10")
    entry = data["entries"][0]["quantity_produced"]
    ok = ground(doc, entry["value"], Evidence.model_validate(entry["evidence"]))
    assert ok.method == "cell" and ok.cell == "Oct-2026!E4"
    wrong = ground(doc, entry["value"] + 5, Evidence.model_validate(entry["evidence"]))
    assert wrong.method == "ungrounded"


# --------------------------------------------------------------------------- messy input helpers


def test_indic_digits_and_month_names():
    from cbam_extractor.grounding import _cell_matches, _dates_match, _value_in_text, has_indic_script

    assert _value_in_text(124560.0, "यूनिट १,२४,५६०") and _value_in_text(124560.0, "ਯੂਨਿਟ ੧,੨੪,੫੬੦")
    assert _dates_match("2026-10-03", "दिनांक ०३ अक्टूबर २०२६")
    assert _dates_match("2026-05-03", "3 मई 2026") and _dates_match("2026-11-02", "੦੨/੧੧/੨੦੨੬")
    assert _dates_match("2026-10-03", "03-Oct-26") and not _dates_match("2026-10-03", "03-Nov-26")
    assert _cell_matches("120.450 MT", 120.45) and _cell_matches("Rs. 4,500/-", 4500)
    assert _cell_matches(46298, "2026-10-03")  # Excel serial date stored as a number
    assert has_indic_script("ਗੋਬਿੰਦ") and not has_indic_script("१२३ Gobind")


def test_short_quotes_do_not_count_as_proof():
    from cbam_extractor.grounding import _find_quote

    doc = load_document(DOCS / "electricity_bill_2026-10.pdf")
    assert _find_quote(doc.pages[0], "20") is None
    assert _find_quote(doc.pages[0], "Multiplying Factor: 20") is not None


def test_garbled_text_layers_are_detected():
    from cbam_extractor.loaders import text_layer_is_garbled

    assert text_layer_is_garbled("(cid:12)(cid:45)(cid:77) 1,24,560")
    assert text_layer_is_garbled(" kWh")
    assert not text_layer_is_garbled("Units Consumed (kWh) 12,45,600 ਕੁੱਲ ਯੂਨਿਟ")


def test_gstin_lookalike_suggestions():
    from cbam_extractor.validation import gstin_suggestions

    assert "03AAHFG4321P1ZE" in gstin_suggestions("O3AAHFG4321P1ZE")
    assert "03AAHFG4321P1ZE" in gstin_suggestions("03AAHFG432IP1ZE")
    assert gstin_suggestions("03AAHFG4321P1ZE") == []  # already valid


def test_photo_quality_metrics():
    from PIL import Image, ImageFilter

    from cbam_extractor.loaders import assess_image

    scan = Image.open(DOCS / "electricity_bill_2026-10_scan.jpg")
    q, warnings = assess_image(scan)
    assert not warnings and q["sharpness"] > 0.5
    _, warnings = assess_image(scan.filter(ImageFilter.GaussianBlur(2.5)))
    assert any("blurred" in w for w in warnings)
    _, warnings = assess_image(scan.resize((400, 566)))
    assert any("low resolution" in w for w in warnings)
