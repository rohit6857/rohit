"""Generate the sample documents and the ideal model outputs used by the tests.

All companies, people, GSTINs and numbers are fictional. The documents are
modelled on what a Ludhiana steel re-roller receives in a month: a DISCOM power
bill, fuel invoices (coal, furnace oil, LPG), precursor purchase invoices
(billets, scrap), a production register in Excel and a Tally sales export.

For each document the script also writes ``model_outputs/<name>.json``: what a
perfect extraction by Claude looks like, with verbatim quotes and pixel boxes
computed from where the text was drawn. Tests replay these instead of calling
the API.

Run:  python samples/generate_samples.py
"""

from __future__ import annotations

import csv
import io
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))
from cbam_extractor.loaders import resized_size  # noqa: E402

DOCS = HERE / "docs"
OUT = HERE / "model_outputs"
PAGE_W, PAGE_H = A4
# Pixel size our loader renders an A4 page at (see loaders._load_pdf).
PX_W, PX_H = resized_size(int(PAGE_W * 200 / 72), int(PAGE_H * 200 / 72))


class Page:
    """A reportlab canvas that remembers where every string was drawn."""

    def __init__(self, c: canvas.Canvas):
        self.c = c
        self.spans: dict[str, tuple[str, tuple[float, float, float, float]]] = {}

    def text(self, x: float, y: float, s: str, size: float = 9, bold: bool = False, key: str | None = None,
             font: str | None = None) -> str:
        font = font or ("Helvetica-Bold" if bold else "Helvetica")
        self.c.setFont(font, size)
        self.c.drawString(x, y, s)
        w = stringWidth(s, font, size)
        box = (x, PAGE_H - (y + size * 0.8), x + w, PAGE_H - (y - size * 0.25))
        key = key or s
        self.spans[key] = (s, box)
        return key

    def right(self, x: float, y: float, s: str, size: float = 9, key: str | None = None) -> str:
        w = stringWidth(s, "Helvetica", size)
        return self.text(x - w, y, s, size, key=key)

    def line(self, y: float) -> None:
        self.c.line(36, y, PAGE_W - 36, y)

    def ev(self, *keys: str, page: int = 1) -> dict:
        """Evidence covering one or more spans on the same line, joined by spaces."""
        texts = [self.spans[k][0] for k in keys]
        boxes = [self.spans[k][1] for k in keys]
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        sx, sy = PX_W / PAGE_W, PX_H / PAGE_H
        return {
            "page": page,
            "source_text": " ".join(texts),
            "box": {"x0": round(x0 * sx, 1), "y0": round(y0 * sy, 1), "x1": round(x1 * sx, 1), "y1": round(y1 * sy, 1)},
            "cell": "",
        }


# Outputs are written exactly as the API returns them: no nulls, absence is found=false.
ZERO_BOX = {"x0": 0, "y0": 0, "x1": 0, "y1": 0}
NO_EVIDENCE = {"page": 0, "source_text": "", "box": ZERO_BOX, "cell": ""}


def num(value, unit, ev, conf=0.96, leg="printed"):
    return {"found": True, "value": value, "unit": unit or "", "evidence": ev, "legibility": leg, "confidence": conf}


def txt(value, ev, conf=0.96, leg="printed"):
    return {"found": True, "value": value, "evidence": ev, "legibility": leg, "confidence": conf}


def dt(value, ev, conf=0.96, leg="printed"):
    return {"found": True, "value": value, "evidence": ev, "legibility": leg, "confidence": conf}


NULL_NUM = {"found": False, "value": 0, "unit": "", "evidence": NO_EVIDENCE, "legibility": "printed", "confidence": 0.0}
NULL_TXT = {"found": False, "value": "", "evidence": NO_EVIDENCE, "legibility": "printed", "confidence": 0.0}


def inr(x: float) -> str:
    """Indian digit grouping: 1245600.5 -> '12,45,600.50'."""
    neg = x < 0
    whole, frac = f"{abs(x):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + whole + "." + frac


def inr_int(x: int) -> str:
    return inr(x)[:-3]


def save(name: str, data: dict) -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- electricity bill


def electricity_bill() -> dict:
    path = DOCS / "electricity_bill_2026-10.pdf"
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    p = Page(c)
    p.text(36, 800, "SAMPLE POWER DISTRIBUTION CORPORATION LTD", 13, bold=True, key="discom")
    p.text(36, 786, "Fictional DISCOM for testing - Central Zone, Ludhiana", 8)
    p.text(400, 800, "ELECTRICITY BILL", 11, bold=True)
    p.line(778)
    y = 760
    p.text(36, y, "Consumer No:", key="l_cons"); p.text(120, y, "LS-3021-004417", key="cons")
    p.text(330, y, "Bill No:", key="l_bill"); p.text(390, y, "LDH/LS/26/10/88213", key="bill")
    y -= 15
    p.text(36, y, "Name:", key="l_name"); p.text(120, y, "Gobind Steel Re-Rolling Mills (Sample)", key="name")
    p.text(330, y, "Bill Date:", key="l_bdate"); p.text(390, y, "02/11/2026", key="bdate")
    y -= 15
    p.text(36, y, "Address:", key="l_addr"); p.text(120, y, "Plot 41, Focal Point Phase VIII, Ludhiana 141010", key="addr")
    y -= 15
    p.text(36, y, "Category:", key="l_cat"); p.text(120, y, "LS - Large Supply Industrial", key="cat")
    p.text(330, y, "Contract Demand:", key="l_cd"); p.text(420, y, "1,850 kVA", key="cd")
    p.line(y - 8)
    y -= 28
    p.text(36, y, "METER READINGS", 10, bold=True)
    y -= 16
    p.text(36, y, "Meter No:", key="l_meter"); p.text(120, y, "PSM-77120934", key="meter")
    p.text(330, y, "Multiplying Factor:", key="l_mf"); p.text(430, y, "20", key="mf")
    y -= 15
    p.text(36, y, "Previous Reading (28/09/2026):", key="l_prev"); p.right(330, y, "4,51,230", key="prev")
    y -= 15
    p.text(36, y, "Current Reading (28/10/2026):", key="l_cur"); p.right(330, y, "5,13,510", key="cur")
    y -= 15
    p.text(36, y, "Units Consumed (kWh):", key="l_units"); p.right(330, y, "12,45,600", key="units")
    y -= 15
    p.text(36, y, "kVAh Consumed:", key="l_kvah"); p.right(330, y, "13,11,158", key="kvah")
    y -= 15
    p.text(36, y, "Solar Net-Metered Units (kWh):", key="l_solar"); p.right(330, y, "18,400", key="solar")
    p.line(y - 8)
    y -= 28
    p.text(36, y, "CHARGES", 10, bold=True)
    rows = [("Energy Charges", 8_843_760.00), ("Fixed Charges", 499_500.00), ("Electricity Duty", 442_188.00),
            ("Infrastructure Development Fund", 54_792.00)]
    for label, amount in rows:
        y -= 15
        p.text(36, y, label); p.right(330, y, inr(amount), key=f"amt_{label}")
    y -= 18
    total = sum(a for _, a in rows)
    p.text(36, y, "Total Amount Payable (Rs.):", bold=True, key="l_total"); p.right(330, y, inr(total), key="total")
    y -= 30
    p.text(36, y, "Billing period: 28/09/2026 to 28/10/2026 (30 days). Pay by 16/11/2026 to avoid surcharge.", 8)
    c.showPage(); c.save()

    data = {
        "discom_name": txt("Sample Power Distribution Corporation Ltd", p.ev("discom")),
        "consumer_number": txt("LS-3021-004417", p.ev("l_cons", "cons")),
        "consumer_name": txt("Gobind Steel Re-Rolling Mills (Sample)", p.ev("l_name", "name")),
        "premises_address": txt("Plot 41, Focal Point Phase VIII, Ludhiana 141010", p.ev("l_addr", "addr")),
        "bill_number": txt("LDH/LS/26/10/88213", p.ev("l_bill", "bill")),
        "bill_date": dt("2026-11-02", p.ev("l_bdate", "bdate")),
        "billing_period_start": dt("2026-09-28", p.ev("l_prev")),
        "billing_period_end": dt("2026-10-28", p.ev("l_cur")),
        "tariff_category": txt("LS - Large Supply Industrial", p.ev("l_cat", "cat")),
        "contract_demand_kva": num(1850, "kVA", p.ev("l_cd", "cd")),
        "meter_number": txt("PSM-77120934", p.ev("l_meter", "meter")),
        "multiplying_factor": num(20, None, p.ev("l_mf", "mf")),
        "previous_reading_kwh": num(451230, None, p.ev("l_prev", "prev")),
        "current_reading_kwh": num(513510, None, p.ev("l_cur", "cur")),
        "units_consumed_kwh": num(1245600, "kWh", p.ev("l_units", "units")),
        "units_consumed_kvah": num(1311158, "kVAh", p.ev("l_kvah", "kvah")),
        "billing_basis": "kwh",
        "average_power_factor": NULL_NUM,
        "additional_meters": [],
        "open_access_units_kwh": NULL_NUM,
        "captive_or_solar_units_kwh": num(18400, "kWh", p.ev("l_solar", "solar")),
        "total_amount_inr": num(total, "Rs.", p.ev("l_total", "total")),
    }
    save(path.stem, data)
    return data


# --------------------------------------------------------------------------- invoices


def _invoice(path: Path, supplier: dict, buyer: dict, inv_no: str, inv_date: str, irn: str | None,
             eway: str | None, vehicle: str | None, lines: list[dict], extra: list[str] = (),
             title: str = "TAX INVOICE", ship_to: dict | None = None, ref: str | None = None) -> tuple[Page, dict]:
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    p = Page(c)
    p.text(230, 810, title, 13, bold=True, key="title")
    p.text(36, 790, supplier["name"], 11, bold=True, key="sup_name")
    p.text(36, 777, supplier["address"], 8, key="sup_addr")
    p.text(36, 765, "GSTIN:", 8, key="l_sup_gstin"); p.text(70, 765, supplier["gstin"], 8, key="sup_gstin")
    p.text(360, 790, "Invoice No:", key="l_inv"); p.text(420, 790, inv_no, key="inv")
    p.text(360, 776, "Invoice Date:", key="l_date"); p.text(420, 776, inv_date, key="date")
    if eway:
        p.text(360, 762, "E-Way Bill:", key="l_eway"); p.text(420, 762, eway, key="eway")
    if vehicle:
        p.text(360, 748, "Vehicle No:", key="l_veh"); p.text(420, 748, vehicle, key="veh")
    if ref:
        p.text(360, 748, "Against Inv:", key="l_ref"); p.text(420, 748, ref, key="ref")
    if irn:
        p.text(36, 735, "IRN:", 7, key="l_irn"); p.text(56, 735, irn, 7, key="irn")
    p.line(726)
    p.text(36, 712, "Bill To:", bold=True)
    p.text(36, 699, buyer["name"], key="buy_name")
    p.text(36, 686, buyer["address"], 8)
    p.text(36, 674, "GSTIN:", 8, key="l_buy_gstin"); p.text(70, 674, buyer["gstin"], 8, key="buy_gstin")
    if ship_to:
        p.text(300, 712, "Ship To / Consignee:", bold=True)
        p.text(300, 699, ship_to["name"], key="ship_name")
        p.text(300, 686, ship_to["address"], 8, key="ship_addr")
    p.line(664)
    cols = [36, 60, 250, 300, 360, 400, 470]
    y = 650
    for x, h in zip(cols, ["S.No", "Description of Goods", "HSN", "Qty", "Unit", "Rate (Rs.)", "Taxable Value"]):
        p.text(x, y, h, 8, bold=True)
    p.line(y - 6)
    for i, ln in enumerate(lines):
        y -= 18
        p.text(cols[0], y, str(i + 1), 8)
        p.text(cols[1], y, ln["description"], 8, key=f"d{i}")
        p.text(cols[2], y, ln["hsn"], 8, key=f"h{i}")
        p.text(cols[3], y, ln["qty_s"], 8, key=f"q{i}")
        p.text(cols[4], y, ln["unit"], 8, key=f"u{i}")
        p.text(cols[5], y, inr(ln["rate"]), 8, key=f"r{i}")
        p.right(560, y, inr(ln["value"]), 8, key=f"v{i}")
        if ln.get("sub"):
            y -= 11
            p.text(cols[1], y, ln["sub"], 7, key=f"s{i}")
    p.line(y - 8)
    taxable = sum(ln["value"] for ln in lines)
    igst_like = round(taxable * 0.18, 2) if lines[0].get("gst18") else round(taxable * 0.05, 2)
    rate = "18%" if lines[0].get("gst18") else "5%"
    y -= 24
    p.text(360, y, "Taxable Value:", 8); p.right(560, y, inr(taxable), 8)
    y -= 13
    p.text(360, y, f"CGST + SGST ({rate}):", 8); p.right(560, y, inr(igst_like), 8)
    y -= 15
    grand = round(taxable + igst_like, 2)
    p.text(360, y, "Invoice Total (Rs.):", 9, key="l_grand"); p.right(560, y, inr(grand), 9, key="grand")
    y -= 30
    for i, e in enumerate(extra):
        p.text(36, y, e, 8, key=f"x{i}")
        y -= 13
    p.text(36, 60, "This is a fictional sample document generated for software testing.", 7)
    c.showPage(); c.save()

    kind = {"TAX INVOICE": "tax_invoice", "CREDIT NOTE": "credit_note"}[title]
    parties = {
        "document_kind": kind,
        "note_reason": "quantity_return_or_shortage" if kind == "credit_note" else "not_a_note",
        "reference_invoice_number": txt(ref, p.ev("l_ref", "ref")) if ref else NULL_TXT,
        "supplier_name": txt(supplier["name"], p.ev("sup_name")),
        "supplier_gstin": txt(supplier["gstin"], p.ev("l_sup_gstin", "sup_gstin")),
        "supplier_address": txt(supplier["address"], p.ev("sup_addr")),
        "buyer_name": txt(buyer["name"], p.ev("buy_name")),
        "buyer_gstin": txt(buyer["gstin"], p.ev("l_buy_gstin", "buy_gstin")),
        "ship_to_name": txt(ship_to["name"], p.ev("ship_name")) if ship_to else NULL_TXT,
        "ship_to_address": txt(ship_to["address"], p.ev("ship_addr")) if ship_to else NULL_TXT,
        "invoice_number": txt(inv_no, p.ev("l_inv", "inv")),
        "invoice_date": dt("-".join(reversed(inv_date.split("/"))), p.ev("l_date", "date")),
        "irn": txt(irn, p.ev("l_irn", "irn")) if irn else NULL_TXT,
        "eway_bill_number": txt(eway, p.ev("l_eway", "eway")) if eway else NULL_TXT,
        "vehicle_number": txt(vehicle, p.ev("l_veh", "veh")) if vehicle else NULL_TXT,
    }
    return p, {"parties": parties, "grand": grand}


BUYER = {"name": "Gobind Steel Re-Rolling Mills (Sample)", "address": "Plot 41, Focal Point Phase VIII, Ludhiana 141010, Punjab",
         "gstin": "03AAHFG4321P1ZE"}


def _line_fields(p: Page, i: int, ln: dict) -> dict:
    return {
        "line_kind": ln.get("kind", "goods"),
        "description": txt(ln["description"], p.ev(f"d{i}")),
        "hsn_code": txt(ln["hsn"], p.ev(f"h{i}")),
        "grade": txt(ln["grade"], p.ev(f"s{i}") if ln.get("sub") else p.ev(f"d{i}"), 0.9),
        "quantity": num(ln["qty"], ln["unit"], p.ev(f"q{i}", f"u{i}")),
        "rate_inr": num(ln["rate"], "Rs.", p.ev(f"r{i}")),
        "taxable_value_inr": num(ln["value"], "Rs.", p.ev(f"v{i}")),
    }


def coal_invoice() -> dict:
    path = DOCS / "coal_invoice_SCT-2026-1142.pdf"
    lines = [{"description": "Imported Steam Coal (Indonesian), 0-50 mm", "sub": "Grade: GCV 5000 kcal/kg (ARB)",
              "grade": "GCV 5000 kcal/kg (ARB)", "hsn": "27011920", "qty": 48.5, "qty_s": "48.500", "unit": "MT",
              "rate": 9850.0, "value": 477725.0}]
    irn = "8f1c2a9e44b07d3365e1f0b9c2d7a6e5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d0e9"
    p, base = _invoice(path, {"name": "Shakti Coal Traders (Sample)",
                              "address": "Yard 7, G.T. Road, Mandi Gobindgarh 147301, Punjab",
                              "gstin": "03ABDFS2468Q1ZQ"},
                       BUYER, "SCT/2026-27/1142", "14/10/2026", irn, "3412 7788 9021", "PB10HK4471", lines,
                       extra=["Coal quality as per load port certificate: GCV 5000 kcal/kg (ARB). NCV not tested."])
    data = {
        "parties": base["parties"],
        "lines": [{**_line_fields(p, 0, lines[0]), "fuel_type": "coal"}],
        "gross_calorific_value": num(5000, "kcal/kg", p.ev("s0"), 0.9),
        "net_calorific_value": NULL_NUM,
        "total_invoice_value_inr": num(base["grand"], "Rs.", p.ev("l_grand", "grand")),
    }
    save(path.stem, data)
    return data


def fuel_oil_invoice() -> dict:
    path = DOCS / "furnace_oil_lpg_invoice_PE-88315.pdf"
    lines = [
        {"description": "Furnace Oil FO 180 CST", "grade": "FO 180 CST", "hsn": "27101950", "qty": 12.0,
         "qty_s": "12.000", "unit": "KL", "rate": 52400.0, "value": 628800.0, "gst18": True},
        {"description": "LPG (Bulk, Industrial)", "grade": "Bulk, Industrial", "hsn": "27111900", "qty": 1850.0,
         "qty_s": "1,850", "unit": "Kgs", "rate": 78.5, "value": 145225.0},
    ]
    p, base = _invoice(path, {"name": "Punjab Energy Distributors (Sample)",
                              "address": "SCO 18, Industrial Area-A, Ludhiana 141003, Punjab",
                              "gstin": "03AAACP9012R1Z8"},
                       BUYER, "PE/88315", "21/10/2026", None, "3412 7790 1188", "PB10GT2290", lines)
    data = {
        "parties": base["parties"],
        "lines": [{**_line_fields(p, 0, lines[0]), "fuel_type": "furnace_oil"},
                  {**_line_fields(p, 1, lines[1]), "fuel_type": "lpg"}],
        "gross_calorific_value": NULL_NUM,
        "net_calorific_value": NULL_NUM,
        "total_invoice_value_inr": num(base["grand"], "Rs.", p.ev("l_grand", "grand")),
    }
    save(path.stem, data)
    return data


def billet_invoice() -> dict:
    path = DOCS / "billet_invoice_MGI-T-5521.pdf"
    lines = [{"description": "MS Billets 100x100 mm, Fe 500D", "sub": "Heat Nos: H24-1187, H24-1188, H24-1191",
              "grade": "Fe 500D", "hsn": "72071920", "qty": 250.36, "qty_s": "250.360", "unit": "MT",
              "rate": 44200.0, "value": 11065912.0, "gst18": True}]
    sup = {"name": "Gobindgarh Ispat Pvt Ltd (Sample)",
           "address": "Works: Village Ambe Majra, Mandi Gobindgarh 147301, Punjab",
           "gstin": "03AAGCI7531M1ZF"}
    p, base = _invoice(path, sup, BUYER, "MGI/T/5521", "09/10/2026",
                       "a3b2c1d0e9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2",
                       "3412 7781 4410", "PB23J8812", lines,
                       extra=["Mill Test Certificates: MTC/2026/10/0457, MTC/2026/10/0458 (EN 10204 3.1) enclosed."])
    data = {
        "parties": base["parties"],
        "lines": [{**_line_fields(p, 0, lines[0]), "precursor_type": "billet",
                   "heat_numbers": ["H24-1187", "H24-1188", "H24-1191"]}],
        "mill_test_certificate_refs": ["MTC/2026/10/0457", "MTC/2026/10/0458"],
        "total_invoice_value_inr": num(base["grand"], "Rs.", p.ev("l_grand", "grand")),
    }
    # The grade sits inside the description line here.
    data["lines"][0]["grade"] = txt("Fe 500D", p.ev("d0"), 0.92)
    save(path.stem, data)
    return data


def scrap_invoice() -> dict:
    path = DOCS / "scrap_invoice_SM-0931.pdf"
    lines = [
        {"description": "HMS 1&2 (80:20) Melting Scrap", "grade": "HMS 1&2 (80:20)", "hsn": "72044900", "qty": 32.75,
         "qty_s": "32.750", "unit": "MT", "rate": 31500.0, "value": 1031625.0, "gst18": True},
        {"description": "Re-rollable End Cuttings", "grade": "End cuttings", "hsn": "72044100", "qty": 8400.0,
         "qty_s": "8,400", "unit": "Kgs", "rate": 33.0, "value": 277200.0},
    ]
    p, base = _invoice(path, {"name": "Sukhmani Metals (Sample)",
                              "address": "Plot 9, Dhandari Kalan, Ludhiana 141014, Punjab",
                              "gstin": "03AAFCM5678L1Z2"},
                       BUYER, "SM/0931", "24/10/2026", None, "3412 7795 6602", "PB91A3307", lines)
    data = {
        "parties": base["parties"],
        "lines": [{**_line_fields(p, 0, lines[0]), "precursor_type": "scrap", "heat_numbers": []},
                  {**_line_fields(p, 1, lines[1]), "precursor_type": "scrap", "heat_numbers": []}],
        "mill_test_certificate_refs": [],
        "total_invoice_value_inr": num(base["grand"], "Rs.", p.ev("l_grand", "grand")),
    }
    save(path.stem, data)
    return data


# --------------------------------------------------------------------------- registers


def production_log() -> dict:
    import openpyxl

    path = DOCS / "production_register_2026-10.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Oct-2026"
    ws.append(["Gobind Steel Re-Rolling Mills (Sample) - Rolling Mill Production Register, October 2026"])
    ws.append([])
    ws.append(["Date", "Product", "HSN", "Billets Charged (MT)", "Production (MT)", "Furnace Hrs"])
    rng = random.Random(7)
    rows = []
    products = [("TMT Bar Fe 500D 12 mm", "72142090"), ("TMT Bar Fe 500D 16 mm", "72142090"),
                ("MS Angle 50x50x5", "72162100")]
    d = date(2026, 10, 1)
    while d <= date(2026, 10, 10):
        name, hsn = products[d.day % 3]
        prod = round(rng.uniform(78, 96), 3)
        charged = round(prod / 0.955, 3)
        hrs = round(rng.uniform(20, 23.5), 1)
        ws.append([d, name, hsn, charged, prod, hrs])
        rows.append((d, name, hsn, charged, prod, hrs))
        d += timedelta(days=1)
    ws.append(["TOTAL", None, None, round(sum(r[3] for r in rows), 3), round(sum(r[4] for r in rows), 3),
               round(sum(r[5] for r in rows), 1)])
    for col in "ABCDEF":
        ws.column_dimensions[col].width = 22
    wb.save(path)

    sheet = "Oct-2026"

    def cell(ref, quote):
        return {"page": 1, "source_text": str(quote), "box": ZERO_BOX, "cell": f"{sheet}!{ref}"}

    entries = []
    for i, (d, name, hsn, charged, prod, hrs) in enumerate(rows):
        r = 4 + i
        entries.append({
            "date": dt(d.isoformat(), cell(f"A{r}", d.isoformat()), 0.98),
            "product_description": txt(name, cell(f"B{r}", name), 0.98),
            "hsn_code": txt(hsn, cell(f"C{r}", hsn), 0.98),
            "quantity_produced": num(prod, "MT", cell(f"E{r}", prod), 0.97),
            "input_material_consumed": num(charged, "MT", cell(f"D{r}", charged), 0.97),
            "furnace_hours": num(hrs, "h", cell(f"F{r}", hrs), 0.97),
        })
    title = ws["A1"].value
    data = {
        "plant_name": txt("Gobind Steel Re-Rolling Mills (Sample)", cell("A1", title), 0.95),
        # The register only says "October 2026"; dates are not printed, so a faithful extraction leaves them null.
        "period_start": NULL_TXT,
        "period_end": NULL_TXT,
        "entries": entries,
    }
    save(path.stem, data)
    return data


def sales_register() -> dict:
    path = DOCS / "tally_sales_register_2026-10.csv"
    rows = [
        ("03-10-2026", "GSRM/EXP/101", "Rhein Stahlhandel GmbH (Sample)", "Germany", "TMT Bar Fe 500D 12 mm", "72142090", "120.450", "MT", "6812000.00"),
        ("08-10-2026", "GSRM/EXP/102", "Acciai Veneto S.r.l. (Sample)", "Italy", "MS Angle 50x50x5", "72162100", "64.200", "MT", "3711000.00"),
        ("11-10-2026", "GSRM/DOM/877", "Doaba Builders (Sample)", "India", "TMT Bar Fe 500D 16 mm", "72142090", "35.000", "MT", "1925000.00"),
        ("17-10-2026", "GSRM/EXP/103", "Gulf Rebar Trading LLC (Sample)", "United Arab Emirates", "TMT Bar Fe 500D 16 mm", "72142090", "88.000", "MT", "4840000.00"),
        ("25-10-2026", "GSRM/EXP/104", "Maas Staal B.V. (Sample)", "Netherlands", "TMT Bar Fe 500D 12 mm", "72142090", "42.750", "MT", "2416000.00"),
    ]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Voucher No", "Party Name", "Country", "Item", "HSN/SAC", "Quantity", "Unit", "Amount (INR)"])
    w.writerows(rows)
    w.writerow(["", "", "Grand Total", "", "", "", "350.400", "MT", "19704000.00"])
    path.write_text(buf.getvalue())

    sheet = path.stem

    def cell(ref, quote):
        return {"page": 1, "source_text": quote, "box": ZERO_BOX, "cell": f"{sheet}!{ref}"}

    entries = []
    for i, (d, v, party, country, item, hsn, qty, unit, amt) in enumerate(rows):
        r = 2 + i
        iso = "-".join(reversed(d.split("-")))
        entries.append({
            "voucher_date": dt(iso, cell(f"A{r}", d), 0.97),
            "voucher_number": txt(v, cell(f"B{r}", v), 0.98),
            "buyer_name": txt(party, cell(f"C{r}", party), 0.98),
            "destination_country": txt(country, cell(f"D{r}", country), 0.98),
            "product_description": txt(item, cell(f"E{r}", item), 0.98),
            "hsn_code": txt(hsn, cell(f"F{r}", hsn), 0.98),
            "quantity": num(float(qty), unit, cell(f"G{r}", qty), 0.98),
            "value_inr": num(float(amt), "INR", cell(f"I{r}", amt), 0.98),
        })
    data = {
        "company_name": NULL_TXT,
        "period_start": dt("2026-10-03", cell("A2", rows[0][0]), 0.8),
        "period_end": dt("2026-10-25", cell("A6", rows[-1][0]), 0.8),
        "entries": entries,
    }
    save(path.stem, data)
    return data


# --------------------------------------------------------------------------- scanned copy


def scanned_bill(bill_data: dict) -> None:
    """A phone-photo style copy of the electricity bill: an image with no text layer."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(DOCS / "electricity_bill_2026-10.pdf"))
    scale = 150 / 72
    img = pdf[0].render(scale=scale).to_pil().convert("L")
    pdf.close()
    rng = random.Random(3)
    px = img.load()
    for _ in range(img.size[0] * img.size[1] // 60):
        x, y = rng.randrange(img.size[0]), rng.randrange(img.size[1])
        px[x, y] = rng.choice((90, 160, 200))
    img = img.filter(ImageFilter.GaussianBlur(0.6)).convert("RGB")
    out = DOCS / "electricity_bill_2026-10_scan.jpg"
    img.save(out, quality=72)

    # Boxes move to the pixel grid of the resized scan.
    tw, th = resized_size(*img.size)
    fx, fy = tw / PX_W, th / PX_H

    def move(obj):
        if isinstance(obj, dict):
            if set(obj) == {"x0", "y0", "x1", "y1"}:
                return {"x0": round(obj["x0"] * fx, 1), "y0": round(obj["y0"] * fy, 1),
                        "x1": round(obj["x1"] * fx, 1), "y1": round(obj["y1"] * fy, 1)}
            return {k: move(v) for k, v in obj.items()}
        return obj

    data = move(json.loads(json.dumps(bill_data)))
    # A scan reads less cleanly: lower the model's confidence on the small print.
    data["meter_number"]["confidence"] = 0.82
    save(out.stem, data)


def main() -> None:
    DOCS.mkdir(exist_ok=True)
    bill = electricity_bill()
    coal_invoice()
    fuel_oil_invoice()
    billet = billet_invoice()
    scrap_invoice()
    production_log()
    sales_register()
    scanned_bill(bill)
    import generate_messy_samples

    generate_messy_samples.main(billet)
    print(f"Wrote {len(list(DOCS.iterdir()))} documents to {DOCS} and model outputs to {OUT}")


if __name__ == "__main__":
    main()
