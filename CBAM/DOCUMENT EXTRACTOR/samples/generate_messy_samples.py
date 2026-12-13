"""Messy samples: the paperwork a real re-roller hands over, not the clean version.

Everything is fictional. Each document targets a gap found in the audit:

* a bilingual Punjabi / English bill, two months long, two meters, billed on kVAh,
  with the bill date in Gurmukhi digits
* a handwritten (kachha) production book photographed on a phone, with a
  struck-through correction, a ditto mark and a total row
* a photo of the billet invoice with a stores stamp across the quantity
* a coke invoice delivered to a second plant (ship-to Unit-II) with a freight line,
  its credit note for a weight shortage, and the weighbridge slip of the truck
* a Tally sales export the way people actually send it: title rows, two-row
  headings, quantities as text with units, Indian-grouped amounts as text,
  a continuation row, a scrap sale, subtotals, formulas without saved values
  and a hidden sheet
* the scanned electricity bill split into two photos (top half, bottom half)

Run through ``generate_samples.py``, which calls ``main()`` here.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from generate_samples import (
    BUYER,
    DOCS,
    NULL_NUM,
    NULL_TXT,
    PX_H,
    PX_W,
    ZERO_BOX,
    Page,
    _invoice,
    _line_fields,
    dt,
    inr,
    inr_int,
    num,
    save,
    txt,
)


from cbam_extractor.loaders import resized_size  # noqa: E402
from cbam_extractor.validation import gstin_check_char  # noqa: E402

FONT_DIR = Path("/usr/share/fonts/truetype/freefont")
SERIF = str(FONT_DIR / "FreeSerif.ttf")  # covers Latin, Devanagari and Gurmukhi
SERIF_ITALIC = str(FONT_DIR / "FreeSerifItalic.ttf")
MONO = str(FONT_DIR / "FreeMonoBold.ttf")

UNIT2 = {"name": "Gobind Steel Re-Rolling Mills (Unit-II)", "address": "Plot 7, Industrial Area, Mandi Gobindgarh 147301"}


def _gstin(first14: str) -> str:
    return first14 + gstin_check_char(first14)


def _pix_ev(box: tuple[float, float, float, float], quote: str, page: int = 1) -> dict:
    x0, y0, x1, y1 = box
    return {"page": page, "source_text": quote,
            "box": {"x0": round(x0, 1), "y0": round(y0, 1), "x1": round(x1, 1), "y1": round(y1, 1)}, "cell": ""}


# --------------------------------------------------------------------------- bilingual bi-monthly bill


def bilingual_bimonthly_bill() -> dict:
    pdfmetrics.registerFont(TTFont("FreeSerif", SERIF))
    G = "FreeSerif"
    path = DOCS / "electricity_bill_bimonthly_2meters_pa.pdf"
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    p = Page(c)
    p.text(36, 800, "ਨਮੂਨਾ ਪਾਵਰ ਕਾਰਪੋਰੇਸ਼ਨ ਲਿਮਿਟਿਡ", 14, key="discom_pa", font=G)
    p.text(36, 784, "SAMPLE POWER CORPORATION LTD", 9, key="discom")
    p.text(380, 800, "ਬਿਜਲੀ ਬਿੱਲ / ELECTRICITY BILL", 10, font=G)
    p.line(774)
    y = 756
    p.text(36, y, "ਖਾਤਾ ਨੰ. / Account No:", key="l_cons", font=G); p.text(170, y, "3002-LS-118845", key="cons")
    p.text(330, y, "ਬਿੱਲ ਮਿਤੀ / Bill Date:", key="l_bdate", font=G); p.text(450, y, "੦੨/੧੧/੨੦੨੬", key="bdate", font=G)
    y -= 16
    p.text(36, y, "ਨਾਮ / Name:", key="l_name", font=G)
    p.text(170, y, "ਗੋਬਿੰਦ ਸਟੀਲ ਰੀ-ਰੋਲਿੰਗ ਮਿਲਜ਼ (ਯੂਨਿਟ-II)", key="name", font=G)
    y -= 16
    p.text(36, y, "ਪਤਾ / Address:", key="l_addr", font=G); p.text(170, y, UNIT2["address"], key="addr")
    y -= 16
    p.text(36, y, "Bill No:", key="l_bill"); p.text(170, y, "MGG/LS/26/10/40552", key="bill")
    p.text(330, y, "Category:", key="l_cat"); p.text(390, y, "LS Industrial (kVAh billing)", key="cat")
    y -= 16
    p.text(36, y, "ਬਿੱਲ ਦੀ ਮਿਆਦ / Billing Period:", key="l_period", font=G)
    p.text(200, y, "28/08/2026 - 28/10/2026 (61 days)", key="period")
    p.line(y - 8)
    y -= 26
    cols = [36, 150, 200, 290, 380]
    for x, h in zip(cols, ["Meter No", "MF", "Previous", "Current"]):
        p.text(x, y, h, 8, bold=True)
    p.right(520, y, "Units (kWh)", 8)
    meters = [("PSM-90011873", 10, 210400, 262900, 525000), ("PSM-90011874", 1, 88120, 123320, 35200)]
    for i, (no, mf, prev, cur, kwh) in enumerate(meters):
        y -= 15
        p.text(cols[0], y, no, key=f"m{i}_no")
        p.text(cols[1], y, str(mf), key=f"m{i}_mf")
        p.text(cols[2], y, inr_int(prev), key=f"m{i}_prev")
        p.text(cols[3], y, inr_int(cur), key=f"m{i}_cur")
        p.right(520, y, inr_int(kwh), key=f"m{i}_kwh")
    p.line(y - 8)
    y -= 24
    p.text(36, y, "ਕੁੱਲ ਯੂਨਿਟ / Total Units (kWh):", key="l_units", font=G); p.right(520, y, "5,60,200", key="units")
    y -= 15
    p.text(36, y, "Total kVAh:", key="l_kvah"); p.right(520, y, "5,89,684", key="kvah")
    y -= 15
    p.text(36, y, "Average Power Factor:", key="l_pf"); p.right(520, y, "0.950", key="pf")
    y -= 15
    p.text(36, y, "Energy charges billed on kVAh @ Rs 7.05 per kVAh", 8, key="basis")
    y -= 22
    total = 4327407.0
    p.text(36, y, "ਕੁੱਲ ਰਕਮ / Total Payable (Rs.):", key="l_total", font=G); p.right(520, y, inr(total), key="total")
    p.text(36, 60, "This is a fictional sample document generated for software testing.", 7)
    c.showPage(); c.save()

    def meter(i: int) -> dict:
        no, mf, prev, cur, kwh = meters[i]
        return {
            "meter_number": txt(no, p.ev(f"m{i}_no")),
            "multiplying_factor": num(mf, None, p.ev(f"m{i}_mf")),
            "previous_reading_kwh": num(prev, None, p.ev(f"m{i}_prev")),
            "current_reading_kwh": num(cur, None, p.ev(f"m{i}_cur")),
            "units_kwh": num(kwh, "kWh", p.ev(f"m{i}_kwh")),
        }

    m0 = meter(0)
    data = {
        "discom_name": txt("Sample Power Corporation Ltd", p.ev("discom")),
        "consumer_number": txt("3002-LS-118845", p.ev("l_cons", "cons")),
        # Printed only in Gurmukhi: the value is a transliteration.
        "consumer_name": txt("Gobind Steel Re-Rolling Mills (Unit-II)", p.ev("l_name", "name"), 0.9),
        "premises_address": txt(UNIT2["address"], p.ev("l_addr", "addr")),
        "bill_number": txt("MGG/LS/26/10/40552", p.ev("l_bill", "bill")),
        "bill_date": dt("2026-11-02", p.ev("l_bdate", "bdate"), 0.93),
        "billing_period_start": dt("2026-08-28", p.ev("l_period", "period")),
        "billing_period_end": dt("2026-10-28", p.ev("l_period", "period")),
        "tariff_category": txt("LS Industrial (kVAh billing)", p.ev("l_cat", "cat")),
        "contract_demand_kva": NULL_NUM,
        "meter_number": m0["meter_number"],
        "multiplying_factor": m0["multiplying_factor"],
        "previous_reading_kwh": m0["previous_reading_kwh"],
        "current_reading_kwh": m0["current_reading_kwh"],
        "units_consumed_kwh": num(560200, "kWh", p.ev("l_units", "units")),
        "units_consumed_kvah": num(589684, "kVAh", p.ev("l_kvah", "kvah")),
        "billing_basis": "kvah",
        "average_power_factor": num(0.95, None, p.ev("l_pf", "pf")),
        "additional_meters": [meter(1)],
        "open_access_units_kwh": NULL_NUM,
        "captive_or_solar_units_kwh": NULL_NUM,
        "total_amount_inr": num(total, "Rs.", p.ev("l_total", "total")),
    }
    save(path.stem, data)
    return data


# --------------------------------------------------------------------------- handwritten register photo


class _Sheet:
    """A PIL image that remembers where each string was written, with a slightly unsteady hand."""

    def __init__(self, size: tuple[int, int], seed: int, paper=(246, 241, 226)):
        self.img = Image.new("RGB", size, paper)
        self.draw = ImageDraw.Draw(self.img)
        self.rng = random.Random(seed)
        self.boxes: dict[str, tuple[float, float, float, float]] = {}
        self.texts: dict[str, str] = {}

    def write(self, x: float, y: float, s: str, key: str, font: ImageFont.FreeTypeFont, ink=(28, 40, 130),
              wobble: float = 3.0) -> None:
        x += self.rng.uniform(-wobble, wobble)
        y += self.rng.uniform(-wobble, wobble)
        self.draw.text((x, y), s, font=font, fill=ink)
        self.boxes[key] = self.draw.textbbox((x, y), s, font=font)
        self.texts[key] = s

    def ev(self, *keys: str) -> dict:
        bs = [self.boxes[k] for k in keys]
        return _pix_ev((min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)),
                       " ".join(self.texts[k] for k in keys))


def handwritten_register() -> dict:
    out = DOCS / "production_book_kachha_2026-11.jpg"
    sh = _Sheet((1600, 1100), seed=11)
    d = sh.draw
    for y in range(150, 1100, 62):  # ruled lines
        d.line((0, y + 48, 1600, y + 48), fill=(160, 180, 215), width=2)
    d.line((110, 0, 110, 1100), fill=(205, 90, 90), width=3)  # margin
    hand = ImageFont.truetype(SERIF_ITALIC, 38)
    head = ImageFont.truetype(SERIF, 44)
    sh.write(140, 40, "उत्पादन रजिस्टर  नवंबर 2026", "title", head)
    sh.write(980, 50, "Gobind Steel (Unit-II)", "plant", hand)
    cols = [140, 420, 800, 1050, 1330]
    for x, h in zip(cols, ["Date", "Item", "Billet (MT)", "Prod. (MT)", "Hrs"]):
        sh.write(x, 150, h, f"h_{h}", hand)
    rows = [
        ("01/11/26", "TMT 12mm", "92.40", "88.25", "21.5"),
        ("02/11/26", "do", "90.10", "86.05", "21.0"),
        ("03/11/26", "TMT 16mm", "95.30", "91.02", "22.5"),
        ("04/11/26", "TMT 16mm", "88.00", "84.10", "20.0"),
        ("05/11/26", "Angle 50x5", "60.00", "57.30", "15.5"),
    ]
    y = 212
    for i, row in enumerate(rows):
        for j, (x, value) in enumerate(zip(cols, row)):
            if i == 2 and j == 3:
                # Struck-through first figure, corrected figure written beside it.
                sh.write(x, y, "84.50", "r2_wrong", hand)
                b = sh.boxes["r2_wrong"]
                d.line((b[0] - 4, (b[1] + b[3]) / 2, b[2] + 4, (b[1] + b[3]) / 2 - 4), fill=(28, 40, 130), width=4)
                sh.write(b[2] + 18, y - 6, value, f"r{i}c{j}", hand)
            else:
                sh.write(x, y, value, f"r{i}c{j}", hand)
        y += 62
    for j, (x, value) in enumerate(zip(cols, ("Total", "", "425.80", "406.72", "100.5"))):
        if value:
            sh.write(x, y + 10, value, f"tot{j}", hand)
    img = sh.img.filter(ImageFilter.GaussianBlur(0.7))
    px = img.load()
    rng = random.Random(5)
    for _ in range(img.size[0] * img.size[1] // 90):
        x, yy = rng.randrange(img.size[0]), rng.randrange(img.size[1])
        r, g, b = px[x, yy]
        k = rng.randint(-18, 18)
        px[x, yy] = (max(0, min(255, r + k)), max(0, min(255, g + k)), max(0, min(255, b + k)))
    assert resized_size(*img.size) == img.size
    img.save(out, quality=80)

    entries = []
    items = ["TMT 12mm", "TMT 12mm", "TMT 16mm", "TMT 16mm", "Angle 50x5"]
    for i, (date_s, item, billet, prod, hrs) in enumerate(rows):
        dd, mm, yy = date_s.split("/")
        prod_ev = sh.ev("r2_wrong", f"r{i}c3") if i == 2 else sh.ev(f"r{i}c3")
        entries.append({
            "date": dt(f"20{yy}-{mm}-{dd}", sh.ev(f"r{i}c0"), 0.9, "handwritten"),
            "product_description": txt(items[i], sh.ev(f"r{i}c1"), 0.8 if item == "do" else 0.9,
                                       "ditto" if item == "do" else "handwritten"),
            "hsn_code": NULL_TXT,
            "quantity_produced": num(float(prod), "MT", prod_ev, 0.8 if i == 2 else 0.9,
                                     "corrected" if i == 2 else "handwritten"),
            "input_material_consumed": num(float(billet), "MT", sh.ev(f"r{i}c2"), 0.9, "handwritten"),
            "furnace_hours": num(float(hrs), "Hrs", sh.ev(f"r{i}c4"), 0.9, "handwritten"),
        })
    data = {
        "plant_name": txt("Gobind Steel (Unit-II)", sh.ev("plant"), 0.88, "handwritten"),
        "period_start": NULL_TXT,
        "period_end": NULL_TXT,
        "entries": entries,
    }
    save(out.stem, data)
    return data


# --------------------------------------------------------------------------- stamped invoice photo


def _move_boxes(obj, fx: float, fy: float, dy: float = 0.0):
    if isinstance(obj, dict):
        if set(obj) == {"x0", "y0", "x1", "y1"}:
            if not any(obj.values()):
                return obj
            return {"x0": round(obj["x0"] * fx, 1), "y0": round(obj["y0"] * fy + dy, 1),
                    "x1": round(obj["x1"] * fx, 1), "y1": round(obj["y1"] * fy + dy, 1)}
        return {k: _move_boxes(v, fx, fy, dy) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_move_boxes(v, fx, fy, dy) for v in obj]
    return obj


def stamped_invoice_photo(billet_data: dict) -> dict:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(DOCS / "billet_invoice_MGI-T-5521.pdf"))
    img = pdf[0].render(scale=140 / 72).to_pil().convert("RGB")
    pdf.close()
    tw, th = resized_size(*img.size)
    fx, fy = tw / PX_W, th / PX_H
    data = _move_boxes(json.loads(json.dumps(billet_data)), fx, fy)
    q = data["lines"][0]["quantity"]["evidence"]["box"]
    cx, cy = (q["x0"] + q["x1"]) / 2, (q["y0"] + q["y1"]) / 2

    # Round stores stamp in violet ink, rotated, centred on the quantity.
    stamp = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    ink = (95, 45, 150, 170)
    sd.ellipse((10, 10, 290, 290), outline=ink, width=7)
    sd.ellipse((40, 40, 260, 260), outline=ink, width=3)
    f = ImageFont.truetype(SERIF, 34)
    for text, yy in (("RECEIVED", 95), ("STORES", 140), ("09 OCT 2026", 185)):
        w = sd.textlength(text, font=f)
        sd.text((150 - w / 2, yy), text, font=f, fill=ink)
    stamp = stamp.rotate(17, resample=Image.BICUBIC, expand=False)
    img = img.convert("RGBA")
    img.alpha_composite(stamp, (int(cx - 150), int(cy - 150)))
    img = img.convert("RGB")
    # Phone photo: warm cast, slight shadow towards the bottom, mild blur.
    shade = Image.linear_gradient("L").resize(img.size)
    img = Image.composite(img, Image.new("RGB", img.size, (150, 140, 120)), shade.point(lambda v: 255 - v // 5))
    img = img.filter(ImageFilter.GaussianBlur(0.5))
    out = DOCS / "billet_invoice_MGI-T-5521_stamped_photo.jpg"
    img.save(out, quality=78)
    assert resized_size(*img.size) == (tw, th)

    data["lines"][0]["quantity"].update(legibility="stamped_over", confidence=0.8)
    save(out.stem, data)
    return data


# --------------------------------------------------------------------------- coke invoice, credit note, weighbridge

KARTAR = {"name": "Kartar Coke Suppliers (Sample)", "address": "Plot 22, Sirhind Road, Mandi Gobindgarh 147301, Punjab",
          "gstin": _gstin("03AAKFK2207N1Z")}


def coke_invoice() -> dict:
    path = DOCS / "coke_invoice_KC-2207_unit2.pdf"
    lines = [
        {"description": "Low Ash Metallurgical Coke 25-80 mm", "grade": "25-80 mm", "hsn": "27040030",
         "qty": 24.6, "qty_s": "24.600", "unit": "MT", "rate": 38500.0, "value": 947100.0},
        {"description": "Freight Charges (to Mandi Gobindgarh)", "kind": "freight", "grade": "", "hsn": "996511",
         "qty": 1.0, "qty_s": "1", "unit": "Trip", "rate": 6500.0, "value": 6500.0},
    ]
    p, base = _invoice(path, KARTAR, BUYER, "KC/2207", "06/11/2026", None, "3412 7811 2045", "PB10JK5521", lines,
                       ship_to=UNIT2)
    freight = {**_line_fields(p, 1, lines[1]), "fuel_type": "other"}
    freight["grade"] = NULL_TXT
    data = {
        "parties": base["parties"],
        "lines": [{**_line_fields(p, 0, lines[0]), "fuel_type": "coke"}, freight],
        "gross_calorific_value": NULL_NUM,
        "net_calorific_value": NULL_NUM,
        "total_invoice_value_inr": num(base["grand"], "Rs.", p.ev("l_grand", "grand")),
    }
    data["lines"][0]["grade"] = txt("25-80 mm", p.ev("d0"), 0.85)
    save(path.stem, data)
    return data


def coke_credit_note() -> dict:
    path = DOCS / "coke_credit_note_KC-CN-0041.pdf"
    lines = [{"description": "Weight shortage on KC/2207 (LAM Coke)", "grade": "LAM Coke", "hsn": "27040030",
              "qty": 0.38, "qty_s": "0.380", "unit": "MT", "rate": 38500.0, "value": 14630.0}]
    p, base = _invoice(path, KARTAR, BUYER, "KC/CN/0041", "09/11/2026", None, None, None, lines,
                       title="CREDIT NOTE", ship_to=UNIT2, ref="KC/2207")
    data = {
        "parties": base["parties"],
        "lines": [{**_line_fields(p, 0, lines[0]), "fuel_type": "coke"}],
        "gross_calorific_value": NULL_NUM,
        "net_calorific_value": NULL_NUM,
        "total_invoice_value_inr": num(base["grand"], "Rs.", p.ev("l_grand", "grand")),
    }
    data["lines"][0]["grade"] = txt("LAM Coke", p.ev("d0"), 0.85)
    save(path.stem, data)
    return data


def weighbridge_slip() -> dict:
    out = DOCS / "weighbridge_slip_7781_PB10JK5521.jpg"
    sh = _Sheet((1000, 1250), seed=23, paper=(238, 236, 228))
    mono = ImageFont.truetype(MONO, 34)
    big = ImageFont.truetype(MONO, 40)
    hand = ImageFont.truetype(SERIF_ITALIC, 42)
    ink = (60, 60, 70)
    sh.write(60, 60, "SHRI GURU KIRPA DHARAM KANTA", "wb_name", big, ink, wobble=1)
    sh.write(160, 115, "Sirhind Road, Mandi Gobindgarh", "wb_addr", mono, ink, wobble=1)
    sh.draw.line((40, 175, 960, 175), fill=ink, width=3)
    rows = [("Slip No", "7781", "slip"), ("Date", "06/11/2026", "date"), ("Vehicle No", "PB10JK5521", "veh"),
            ("Material", "COKE", "mat"), ("Gross Wt", "39820 Kg", "gross"), ("Tare Wt", "15600 Kg", "tare"),
            ("Net Wt", "24220 Kg", "net")]
    y = 220
    for label, value, key in rows:
        sh.write(60, y, f"{label:<11}:", f"l_{key}", mono, ink, wobble=1)
        sh.write(420, y, value, key, mono, ink, wobble=1)
        y += 75
        if key == "veh":
            sh.write(60, y, "Party      :", "l_party", mono, ink, wobble=1)
            sh.write(420, y - 6, "Kartar Coke", "party", hand)  # filled in by hand
            y += 75
    sh.write(60, y + 60, "Operator sign: ______", "sign", mono, ink, wobble=1)
    img = sh.img.filter(ImageFilter.GaussianBlur(0.6))
    assert resized_size(*img.size) == img.size
    img.save(out, quality=82)
    data = {
        "weighbridge_name": txt("Shri Guru Kirpa Dharam Kanta", sh.ev("wb_name"), 0.95),
        "slip_number": txt("7781", sh.ev("l_slip", "slip"), 0.95),
        "slip_date": dt("2026-11-06", sh.ev("l_date", "date"), 0.95),
        "vehicle_number": txt("PB10JK5521", sh.ev("l_veh", "veh"), 0.95),
        "party_name": txt("Kartar Coke", sh.ev("l_party", "party"), 0.85, "handwritten"),
        "material": txt("COKE", sh.ev("l_mat", "mat"), 0.95),
        "gross_weight": num(39820, "Kg", sh.ev("l_gross", "gross"), 0.95),
        "tare_weight": num(15600, "Kg", sh.ev("l_tare", "tare"), 0.95),
        "net_weight": num(24220, "Kg", sh.ev("l_net", "net"), 0.95),
    }
    save(out.stem, data)
    return data


# --------------------------------------------------------------------------- messy Tally export


def messy_tally_export() -> dict:
    import openpyxl

    path = DOCS / "tally_sales_register_messy_2026-11.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales Register"
    sheet = ws.title
    ws.append(["Gobind Steel Re-Rolling Mills (Sample)"])
    ws.append(["Sales Register"])
    ws.append(["1-Nov-2026 to 30-Nov-2026"])
    ws.append([])
    ws.append(["Date", "Particulars", "Country", "Vch Type", "Vch No.", "Item Details", None, "Quantity", "Value",
               "Rate"])
    ws.append([None, None, None, None, None, "Name", "HSN", None, None, None])
    data_rows = [
        ["03-Nov-26", "Rhein Stahlhandel GmbH (Sample)", "Germany", "Export Sales", "GSRM/EXP/118",
         "TMT Bar Fe 500D 12 mm", "72142090", "120.450 MT", "68,12,000.00"],
        [],
        ["05-Nov-26", "Doaba Builders (Sample)", "India", "Sales", "GSRM/DOM/902", "TMT Bar Fe 500D 16 mm",
         "72142090", "35.000 MT", "19,25,000.00"],
        [None, None, None, None, None, "TMT Bar Fe 500D 12 mm", "72142090", "12.500 MT", "6,87,500.00"],
        ["12-Nov-26", "Sukhmani Metals (Sample)", "India", "Sales", "GSRM/DOM/915", "MS Scrap (end cuttings)",
         "72044100", "4.250 MT", "1,40,250.00"],
        ["18-Nov-26", "Maas Staal B.V. (Sample)", "Netherlands", "Export Sales", "GSRM/EXP/119", "MS Angle 50x50x5",
         "72162100", "64.200 MT", "37,11,000.00"],
        [None, "Sub Total", None, None, None, None, None, "236.400 MT", "1,32,75,750.00"],
        [],
        [None, "Grand Total", None, None, None, None, None, "236.400 MT", "1,32,75,750.00"],
    ]
    for r in data_rows:
        ws.append(r)
    # Rate column as formulas: openpyxl saves them without computed values, like some ERP exporters do.
    for r, qty in ((7, 120.45), (9, 35.0), (10, 12.5), (11, 4.25), (12, 64.2)):
        ws[f"J{r}"] = f"=ROUND(1/{qty},6)"
    old = wb.create_sheet("Old draft")
    old.append(["03-Nov-26", "Rhein Stahlhandel GmbH (Sample)", "120.000 MT"])
    old.sheet_state = "hidden"
    wb.save(path)

    def cell(ref, quote, conf=0.97):
        return {"page": 1, "source_text": quote, "box": ZERO_BOX, "cell": f"{sheet}!{ref}"}

    def entry(r, date_row=None, conf_date=0.95):
        rr = date_row or r
        row = data_rows[r - 7]
        head = data_rows[rr - 7]
        dd, mon, yy = head[0].split("-")
        iso = f"20{yy}-11-{int(dd):02d}"
        qty, unit = row[7].split()
        return {
            "voucher_date": dt(iso, cell(f"A{rr}", head[0]), conf_date),
            "voucher_number": txt(head[4], cell(f"E{rr}", head[4]), 0.97 if not date_row else 0.88),
            "buyer_name": txt(head[1], cell(f"B{rr}", head[1]), 0.97 if not date_row else 0.88),
            "destination_country": txt(head[2], cell(f"C{rr}", head[2]), 0.97 if not date_row else 0.88),
            "product_description": txt(row[5], cell(f"F{r}", row[5])),
            "hsn_code": txt(row[6], cell(f"G{r}", row[6])),
            "quantity": num(float(qty), unit, cell(f"H{r}", row[7])),
            "value_inr": num(float(row[8].replace(",", "")), "INR", cell(f"I{r}", row[8])),
        }

    data = {
        "company_name": txt("Gobind Steel Re-Rolling Mills (Sample)", cell("A1", "Gobind Steel Re-Rolling Mills (Sample)")),
        "period_start": dt("2026-11-01", cell("A3", "1-Nov-2026 to 30-Nov-2026"), 0.9),
        "period_end": dt("2026-11-30", cell("A3", "1-Nov-2026 to 30-Nov-2026"), 0.9),
        "entries": [entry(7), entry(9), entry(10, date_row=9, conf_date=0.88), entry(11), entry(12)],
    }
    save(path.stem, data)
    return data


# --------------------------------------------------------------------------- bill in two photos


def two_photo_bill() -> dict:
    """The scanned bill photographed in two overlapping halves, at phone resolution."""
    scan = Image.open(DOCS / "electricity_bill_2026-10_scan.jpg")
    w, h = scan.size
    top_end, bottom_start = 480, 430  # the halves overlap, as hand-held photos do
    grids = []
    for n, (y0, y1) in enumerate(((0, top_end), (bottom_start, h)), start=1):
        part = scan.crop((0, y0, w, y1))
        part = part.resize((part.width * 2, part.height * 2), Image.LANCZOS)
        part.save(DOCS / f"electricity_bill_2026-10_photo_part{n}.jpg", quality=85)
        tw, th = resized_size(*part.size)  # what the loader will send to Claude
        grids.append((y0, 2 * tw / part.width, 2 * th / part.height))
    data = json.loads((DOCS.parent / "model_outputs" / "electricity_bill_2026-10_scan.json").read_text())

    def split(obj):
        if isinstance(obj, dict):
            if "source_text" in obj and obj.get("page") == 1 and any(obj["box"].values()):
                b = obj["box"]
                page = 1 if b["y1"] <= top_end else 2
                y0, fx, fy = grids[page - 1]
                return dict(obj, page=page, box={"x0": round(b["x0"] * fx, 1), "y0": round((b["y0"] - y0) * fy, 1),
                                                 "x1": round(b["x1"] * fx, 1), "y1": round((b["y1"] - y0) * fy, 1)})
            return {k: split(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [split(v) for v in obj]
        return obj

    data = split(data)
    save("electricity_bill_2026-10_photo_part1", data)
    return data


def main(billet_data: dict) -> None:
    bilingual_bimonthly_bill()
    handwritten_register()
    stamped_invoice_photo(billet_data)
    coke_invoice()
    coke_credit_note()
    weighbridge_slip()
    messy_tally_export()
    two_photo_bill()
