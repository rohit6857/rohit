"""Generate a year of sample PSPCL-style bills for a fictional Ludhiana forging unit, and the ideal extractions.

All names and numbers are made up; the DISCOM on the bill is fictional and only the tariff follows PSPCL's
published schedule. The charges are worked out here by hand-written arithmetic, separately from the
package's recalculation, so the tests compare two independent calculations.

Planted for the checks to find:
* power factor 0.89-0.92 all year (APFC panel needed);
* contract demand 400 kVA against a highest demand of 300 kVA;
* Oct 2026: fixed charges billed on the full 400 kVA instead of 80% (₹16,800 overcharge);
* Aug 2026: late payment surcharge;
* Mar 2026: estimated reading;
* ToD peak use from June to October.

Writes samples/docs/*.pdf, samples/model_outputs/*.json (what a perfect extraction returns) and
samples/site.json (production and DG log for the usage checks).

Run:  python samples/generate_bills.py
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

HERE = Path(__file__).resolve().parent
EXTRACTOR = HERE.parents[1] / "DOCUMENT EXTRACTOR"
sys.path.insert(0, str(EXTRACTOR / "samples"))
sys.path.insert(0, str(EXTRACTOR / "src"))
from generate_samples import NULL_NUM, NULL_TXT, Page, dt, inr, num, txt  # noqa: E402

DOCS = HERE / "docs"
OUT = HERE / "model_outputs"
CONSUMER = "LS-SAMPLE-2207"
CD = 400

# month start, max demand kVA, kWh, power factor
MONTHS = [
    (date(2025, 12, 1), 252, 70_400, 0.915),
    (date(2026, 1, 1), 248, 69_800, 0.918),
    (date(2026, 2, 1), 255, 71_900, 0.912),
    (date(2026, 3, 1), 262, 73_500, 0.910),
    (date(2026, 4, 1), 276, 76_200, 0.905),
    (date(2026, 5, 1), 291, 80_700, 0.898),
    (date(2026, 6, 1), 300, 83_100, 0.893),
    (date(2026, 7, 1), 296, 82_400, 0.894),
    (date(2026, 8, 1), 288, 80_100, 0.897),
    (date(2026, 9, 1), 279, 78_000, 0.901),
    (date(2026, 10, 1), 270, 75_300, 0.906),
    (date(2026, 11, 1), 258, 72_200, 0.911),
]
SHARE_NIGHT, SHARE_PEAK = 0.08, 0.14
FPPAS_PER_KVAH = 0.12
ED_SHARE, IDF_SHARE = 0.13, 0.05  # fictional duty rates for the sample


def rates(d: date) -> tuple[float, float]:
    """LS general industry 100-1000 kVA: (fixed Rs/kVA/month, energy Rs/kVAh)."""
    return (210, 6.60) if d < date(2026, 4, 1) else (210, 5.90)


def in_peak_season(d: date) -> bool:
    return (6, 16) <= (d.month, d.day) <= (10, 15)


def night_rebate(d: date, energy: float) -> float:
    md = (d.month, d.day)
    if (4, 1) <= md <= (6, 15):
        r = 0.50
    elif md >= (10, 16) or md <= (3, 31):
        r = 1.00
    else:
        r = 0.0
    return max(0.0, min(r, energy - 5.50))


def next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def bill_numbers(start: date, md: float, kwh: float, pf: float) -> dict:
    end = next_month(start)
    days = (end - start).days
    kvah = round(kwh / pf)
    night, peak = round(kvah * SHARE_NIGHT), round(kvah * SHARE_PEAK)
    normal = kvah - night - peak
    fixed_rate, energy_rate = rates(start)
    billed_kva = max(0.8 * CD, min(md, CD))
    if start == date(2026, 10, 1):
        billed_kva = CD  # planted error: fixed charges on full contract demand
    fixed = fixed_rate * billed_kva
    energy = kvah * energy_rate
    peak_days = sum(in_peak_season(start + timedelta(days=i)) for i in range(days))
    tod_s = peak * 2.0 * peak_days / days
    tod_r = sum(night_rebate(start + timedelta(days=i), energy_rate) for i in range(days)) * night / days
    fppas = kvah * FPPAS_PER_KVAH
    base = fixed + energy + tod_s - tod_r + fppas
    ed, idf = base * ED_SHARE, base * IDF_SHARE
    lps = 9_850.0 if start == date(2026, 8, 1) else 0.0
    r2 = lambda x: round(x, 2)  # noqa: E731
    return dict(start=start, end=end, days=days, kwh=kwh, kvah=kvah, pf=round(kwh / kvah, 3), md=md,
                night=night, peak=peak, normal=normal, fixed=r2(fixed), energy=r2(energy), tod_s=r2(tod_s),
                tod_r=r2(tod_r), fppas=r2(fppas), ed=r2(ed), idf=r2(idf), lps=lps,
                estimated=start == date(2026, 3, 1))


def make_bill(n: dict, prev_reading: int) -> tuple[str, dict, int]:
    name = f"sample_bill_{n['start']:%Y-%m}"
    path = DOCS / f"{name}.pdf"
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    p = Page(c)
    mf = 10
    cur_reading = prev_reading + round(n["kwh"] / mf)
    kwh = (cur_reading - prev_reading) * mf
    p.text(36, 800, "SAMPLE STATE POWER CORPORATION LTD", 13, bold=True, key="discom")
    p.text(36, 786, "Fictional DISCOM for testing (tariff as PSPCL schedule) - Focal Point Division, Ludhiana", 8)
    p.text(410, 800, "ENERGY BILL (LS)", 11, bold=True)
    p.line(778)
    y = 760
    p.text(36, y, "Account No:", key="l_cons"); p.text(120, y, CONSUMER, key="cons")
    p.text(330, y, "Bill No:", key="l_bill"); p.text(390, y, f"FP/LS/{n['start']:%y%m}/4471", key="bill")
    y -= 15
    p.text(36, y, "Name:", key="l_name"); p.text(120, y, "Sample Forgings (Fictional)", key="name")
    issue = n["end"] + timedelta(days=3)
    p.text(330, y, "Bill Date:", key="l_bdate"); p.text(390, y, f"{issue:%d/%m/%Y}", key="bdate")
    y -= 15
    p.text(36, y, "Address:", key="l_addr"); p.text(120, y, "Plot 12, Focal Point Phase V, Ludhiana", key="addr")
    due = issue + timedelta(days=10)
    p.text(330, y, "Due Date:", key="l_due"); p.text(390, y, f"{due:%d/%m/%Y}", key="due")
    y -= 15
    p.text(36, y, "Category:", key="l_cat"); p.text(120, y, "LS General Industry", key="cat")
    p.text(330, y, "Contract Demand:", key="l_cd"); p.text(420, y, f"{CD} kVA", key="cd")
    y -= 15
    p.text(36, y, "Sanctioned Load:", key="l_sl"); p.text(120, y, "455.000 kW", key="sl")
    p.text(330, y, "Supply Voltage:", key="l_sv"); p.text(420, y, "11 KV", key="sv")
    p.line(y - 8)
    y -= 28
    p.text(36, y, "METER READINGS", 10, bold=True)
    status = "Estimated (E)" if n["estimated"] else "Actual (O)"
    p.text(330, y, "Reading Status:", key="l_rs"); p.text(420, y, status, key="rs")
    y -= 16
    p.text(36, y, "Meter No:", key="l_meter"); p.text(120, y, "SM-0042871", key="meter")
    p.text(330, y, "MF:", key="l_mf"); p.text(360, y, str(mf), key="mf")
    y -= 15
    p.text(36, y, f"Previous Reading ({n['start']:%d/%m/%Y}):", key="l_prev"); p.right(330, y, inr(prev_reading)[:-3], key="prev")
    y -= 15
    p.text(36, y, f"Current Reading ({n['end']:%d/%m/%Y}):", key="l_cur"); p.right(330, y, inr(cur_reading)[:-3], key="cur")
    y -= 15
    p.text(36, y, "kWh Consumed:", key="l_kwh"); p.right(330, y, inr(kwh)[:-3], key="kwh")
    y -= 15
    p.text(36, y, "kVAh Consumed:", key="l_kvah"); p.right(330, y, inr(n["kvah"])[:-3], key="kvah")
    y -= 15
    p.text(36, y, "Average PF:", key="l_pf"); p.right(330, y, f"{kwh / n['kvah']:.3f}", key="pf")
    y -= 15
    p.text(36, y, "MDI (kVA):", key="l_md"); p.right(330, y, f"{n['md']:.2f}", key="md")
    y -= 15
    p.text(36, y, "kVAh Night (22-06):", key="l_night"); p.right(330, y, inr(n["night"])[:-3], key="night")
    y -= 15
    p.text(36, y, "kVAh Peak (18-22):", key="l_peak"); p.right(330, y, inr(n["peak"])[:-3], key="peak")
    y -= 15
    p.text(36, y, "kVAh Normal:", key="l_normal"); p.right(330, y, inr(n["normal"])[:-3], key="normal")
    p.line(y - 8)
    y -= 28
    p.text(36, y, "CHARGES (Rs.)", 10, bold=True)
    lines = [("Fixed Charges", "fixed"), ("Energy Charges", "energy"), ("ToD Surcharge", "tod_s"),
             ("ToD Rebate", "tod_r"), ("FPPAS", "fppas"), ("Electricity Duty", "ed"), ("IDF", "idf")]
    if n["lps"]:
        lines.append(("Late Payment Surcharge", "lps"))
    for label, k in lines:
        y -= 15
        p.text(36, y, label + ":", key=f"l_{k}"); p.right(330, y, inr(n[k]), key=k)
    total = n["fixed"] + n["energy"] + n["tod_s"] - n["tod_r"] + n["fppas"] + n["ed"] + n["idf"] + n["lps"]
    y -= 18
    p.text(36, y, "Net Amount Payable:", bold=True, key="l_total"); p.right(330, y, inr(total), key="total")
    c.showPage(); c.save()

    def money(k, unit="Rs."):
        return num(n[k], unit, p.ev(f"l_{k}", k))

    data = {
        "discom_name": txt("Sample State Power Corporation Ltd", p.ev("discom")),
        "consumer_number": txt(CONSUMER, p.ev("l_cons", "cons")),
        "consumer_name": txt("Sample Forgings (Fictional)", p.ev("l_name", "name")),
        "premises_address": txt("Plot 12, Focal Point Phase V, Ludhiana", p.ev("l_addr", "addr")),
        "bill_number": txt(f"FP/LS/{n['start']:%y%m}/4471", p.ev("l_bill", "bill")),
        "bill_date": dt(issue.isoformat(), p.ev("l_bdate", "bdate")),
        "billing_period_start": dt(n["start"].isoformat(), p.ev("l_prev")),
        "billing_period_end": dt(n["end"].isoformat(), p.ev("l_cur")),
        "tariff_category": txt("LS General Industry", p.ev("l_cat", "cat")),
        "contract_demand_kva": num(CD, "kVA", p.ev("l_cd", "cd")),
        "meter_number": txt("SM-0042871", p.ev("l_meter", "meter")),
        "multiplying_factor": num(mf, None, p.ev("l_mf", "mf")),
        "previous_reading_kwh": num(prev_reading, None, p.ev("l_prev", "prev")),
        "current_reading_kwh": num(cur_reading, None, p.ev("l_cur", "cur")),
        "units_consumed_kwh": num(kwh, "kWh", p.ev("l_kwh", "kwh")),
        "units_consumed_kvah": num(n["kvah"], "kVAh", p.ev("l_kvah", "kvah")),
        "billing_basis": "kvah",
        "average_power_factor": num(round(kwh / n["kvah"], 3), None, p.ev("l_pf", "pf")),
        "additional_meters": [],
        "open_access_units_kwh": NULL_NUM,
        "captive_or_solar_units_kwh": NULL_NUM,
        "total_amount_inr": num(round(total, 2), "Rs.", p.ev("l_total", "total")),
        "sanctioned_load_kw": num(455, "kW", p.ev("l_sl", "sl")),
        "maximum_demand_kva": num(n["md"], "kVA", p.ev("l_md", "md")),
        "supply_voltage_kv": num(11, "KV", p.ev("l_sv", "sv")),
        "reading_status": "estimated" if n["estimated"] else "actual",
        "tariff_option": "normal",
        "kvah_night": num(n["night"], "kVAh", p.ev("l_night", "night")),
        "kvah_peak": num(n["peak"], "kVAh", p.ev("l_peak", "peak")),
        "kvah_normal": num(n["normal"], "kVAh", p.ev("l_normal", "normal")),
        "fixed_charges_inr": money("fixed"),
        "energy_charges_inr": money("energy"),
        "tod_surcharge_inr": money("tod_s"),
        "tod_rebate_inr": money("tod_r"),
        "fppas_inr": money("fppas"),
        "voltage_surcharge_inr": NULL_NUM,
        "voltage_rebate_inr": NULL_NUM,
        "demand_surcharge_inr": NULL_NUM,
        "electricity_duty_inr": money("ed"),
        "idf_inr": money("idf"),
        "municipal_tax_inr": NULL_NUM,
        "late_payment_surcharge_inr": money("lps") if n["lps"] else NULL_NUM,
        "arrears_inr": NULL_NUM,
        "current_charges_inr": NULL_NUM,
        "other_charges": [],
        "due_date": dt(due.isoformat(), p.ev("l_due", "due")),
    }
    assert NULL_TXT  # imported for symmetry with the extractor's generator
    return name, data, cur_reading


def site() -> dict:
    tonnes = {"2025-12": 182, "2026-01": 180, "2026-02": 141, "2026-03": 190, "2026-04": 196, "2026-05": 208,
              "2026-06": 214, "2026-07": 212, "2026-08": 206, "2026-09": 201, "2026-10": 194, "2026-11": 186}
    return {
        "name": "Sample Forgings (Fictional), Ludhiana",
        "industry": "general",
        "sector": "forging",
        "production": [{"month": m, "tonnes": t} for m, t in tonnes.items()],
        "dg": [
            {"month": "2026-05", "diesel_litres": 1150, "kwh_generated": 2990, "diesel_inr": 102_350},
            {"month": "2026-06", "diesel_litres": 1420, "kwh_generated": 3690, "diesel_inr": 126_380},
            {"month": "2026-07", "diesel_litres": 980, "kwh_generated": 2550, "diesel_inr": 87_220},
        ],
    }


def main() -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    reading = 1_204_310
    truth = []
    for start, md, kwh, pf in MONTHS:
        n = bill_numbers(start, md, kwh, pf)
        name, data, reading = make_bill(n, reading)
        (OUT / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        truth.append({k: (v.isoformat() if isinstance(v, date) else v) for k, v in n.items()})
    (HERE / "site.json").write_text(json.dumps(site(), indent=2) + "\n")
    (HERE / "bill_truth.json").write_text(json.dumps(truth, indent=2) + "\n")
    print(f"Wrote {len(MONTHS)} bills to {DOCS}")


if __name__ == "__main__":
    main()
