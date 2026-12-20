# CBAM document extractor

The first component of the CBAM carbon copilot. It reads the documents an Indian steel exporter already has (DISCOM electricity bills, fuel invoices, billet and scrap purchase invoices, production registers, Tally or other ERP sales exports) and turns them into structured activity data for embedded-emissions calculations. Every number keeps its page, its bounding box (or spreadsheet cell), the exact text it was read from, and a confidence, so an accredited verifier can trace it back to the source.

First target customers are steel re-rollers in Ludhiana and Mandi Gobindgarh, so the schemas and checks are tuned to their paperwork.

## How it works

```
file ──► load ──► classify ──► extract ──► ground ──► validate ──► score ──► CBAM records
        (PDF,     (Claude     (Claude      (find the   (meter     (review   (ElectricityRecord,
        scan,     Haiku 5.5)  Opus 5.5,    quote on    maths,     flags)    ActivityRecord,
        Excel,                schema-      the page)   GSTIN,               PrecursorInput,
        CSV)                  validated)               HSN, units)          GoodOutput, GoodSale)
```

1. **Load** (`loaders.py`). PDFs are rasterised by us at the size Claude processes images, so the pixel boxes Claude returns map 1:1 to the page, and the PDF text layer is kept with word positions. Photos and scans are resized the same way. Excel and CSV files become a cell-addressed text grid (`E4=87.312`).
2. **Classify** (`llm.py`). A cheap call to `claude-haiku-5-5` decides the document type. Skip it with `--doc-type`.
3. **Extract** (`llm.py`, `documents.py`). `claude-opus-5-5` with adaptive thinking fills a typed Pydantic schema through structured outputs (`messages.parse`), so the response always validates. Each field returns its value, the printed unit, a verbatim quote, the page, a pixel box or cell, and the model's confidence. Refusals fall back to another model server-side (`fallbacks: "default"`); turn that off with `--no-fallbacks`.
4. **Ground** (`grounding.py`). We do not take the model's word for where a number came from. For PDFs with text we search the page for the quote and take the box from the PDF itself; failing that, we look for the number alone. For scans we keep Claude's box. For spreadsheets we check that the cell holds the value. If nothing matches, the field is `ungrounded`.
5. **Validate** (`validation.py`). Deterministic checks a verifier would run: (current − previous reading) × MF equals billed kWh, quantity × rate equals the line value, GSTIN format and checksum, HSN heading fits the material (coal 2701, billets 7207, scrap 7204 …), billing period length, convertible units, GCV printed without NCV.
6. **Score.** Field confidence = model confidence × grounding weight (1.0 for a found quote or matching cell, 0.9 number only, 0.85 scan box, 0.5 ungrounded) × 0.6 if the value is not in its own quote × 0.5 if it fails a check (0.85 for a warning). Fields under the review threshold (default 0.8), fields failing a check, and missing required fields are marked `needs_review`.
7. **Map to CBAM records** (`records.py`, `units.py`). Units are normalised (MT, Kgs, Qtl → t; Ltr → kL; kWh → MWh; SCM → Sm³). Records follow the dossier's data model; each carries references to the fields it came from, the lowest confidence among them, and a `data_quality` flag.

### Real factory paperwork

The paperwork a re-roller hands over is rarely a clean PDF. Version 0.2 handles:

| Situation | What happens |
|---|---|
| Handwritten (kachha) registers and slips | Claude reads them and marks each value `handwritten`; a struck-through figure is reported as the final figure and marked `corrected` (always reviewed); a ditto mark or "do" is resolved to the row above and marked `ditto`. Legibility lowers confidence (printed 1.0, faint 0.9, handwritten 0.9, ditto 0.85, stamped 0.8, corrected 0.6). |
| Stamps and signatures over text | Marked `stamped_over`, confidence lowered; Claude is told to mark a value not found rather than guess when it cannot read it. |
| Blurry, dark or faded phone photos | `assess_image` measures sharpness, paper level, ink contrast and resolution; warnings go into `input_warnings` and review reasons, and values on that page lose 15% confidence. |
| Hindi / Punjabi | Devanagari and Gurmukhi digits are matched as numbers, Hindi and Punjabi month names as months, and text printed only in those scripts is accepted as a transliteration (with a note) instead of failing grounding. |
| Broken PDF text layers | `(cid:…)` and private-use glyphs (old Hindi fonts) are detected; if most quotes on a page are not in its text layer, the page is grounded like a photo. |
| One bill in several photos | `extract([part1.jpg, part2.jpg])` or `cbam-extract --as-one` loads them as one document. |
| Missing pages | Classification reads "Page 1 of 3"; fewer uploaded pages puts the document in review. |
| Bills covering several months | Bills over 40 days are split across months by days (`allocation: pro_rata_days`). |
| Several meters on one bill | `additional_meters`: each meter's arithmetic is checked, and the meters must add up to the billed units. |
| kVAh billing | `billing_basis`, `average_power_factor`; if only kVAh is printed, kWh = kVAh × PF is recorded as an estimate for review, and with no PF nothing is guessed. |
| Credit / debit notes, proformas, challans | `document_kind`: credit notes subtract quantity (unless they are only a rate difference), proformas and challans add none. |
| Freight and loading lines | `line_kind`: only `goods` lines become activity data. |
| Several plants | Ship-to address on invoices; `Installation` maps consumer numbers, addresses and plant names to plants. |
| Messy Tally / Excel exports | Title rows, two-row headings, `120.450 MT` and `68,12,000.00` stored as text, `03-Nov-26` dates, Excel serial dates, continuation rows; formulas saved without values and hidden sheets are flagged. |
| Long registers | Over 300 sheet rows or 6 pages, extraction runs in chunks with the headings repeated and entries concatenated. |
| Weighbridge (dharam kanta) slips | New document type; gross − tare = net is checked, and slips are matched to invoices (and their credit notes) by vehicle and date. |
| Scrap and non-steel items | Sales and production rows under HSN 7204 or outside chapters 72–73 get `cbam_good: false` and a warning. |
| Tariff and charge lines (v0.3) | For the energy savings finder (`../ENERGY SAVINGS FINDER`): maximum demand (MDI), sanctioned load, supply voltage, reading status (actual / estimated), night tariff option, ToD slot kVAh, and every charge line (fixed, energy, ToD surcharge and rebate, FPPAS, voltage surcharge and rebate, demand surcharge, duty, IDF, municipal tax, late payment, arrears, others). Copied as printed, never added up by the model. Checks: ToD slots add up to kVAh, printed PF matches kWh ÷ kVAh, demand plausible against contract demand. Bills recorded before v0.3 still validate, with these fields absent. |
| GSTIN misread | Valid GSTINs one look-alike character away (O/0, I/1, S/5, B/8, Z/2) are suggested in the issue, never applied. |

### Batch report: finding what is missing

```python
from cbam_extractor import Extractor, Installation, extract_batch

plants = [Installation(installation_id="unit-1", name="Ludhiana", electricity_consumer_numbers=["LS-3021-004417"],
                       address_keywords=["Focal Point"])]
report = extract_batch(Extractor(), ["bill_oct.pdf", ["bill_nov_1.jpg", "bill_nov_2.jpg"], "coal.pdf"],
                       installations=plants, period=("2026-01", "2026-12"))
print(report.summary())
```

`find_gaps` flags, and never fills in: months without an electricity bill per connection, production months without an electricity bill or fuel invoice, fuel without a net calorific value, precursors without supplier embedded emissions (SEE), records that match no plant, weighbridge slips that disagree with invoices, and every document that still needs a person. CLI: `cbam-extract FILES --report report.json [--installations plants.json] [--period 2026-01 2026-12]`.

Re-uploads are caught by file hash and by business key (supplier GSTIN + invoice number, or consumer number + billing period end), so a phone photo of a bill already uploaded as PDF is marked `duplicate`.

## Output

`Extractor.extract(path)` returns an `EvidenceDocument` (see `pipeline.py`):

| Field | Holds |
|---|---|
| `document_id`, `sha256` | Stable id and file hash for evidence integrity |
| `classification` | Type, confidence, language, and whether the user or the model chose it |
| `status` | `auto_accepted`, `needs_review`, `duplicate`, `unsupported` or `failed` |
| `review_reasons` | Plain-language reasons for review |
| `fields[]` | Every value with `page`, `box` (fractions of the page, origin top-left) or `cell`, `source_text`, `grounding`, `model_confidence`, `confidence`, `issues`, `needs_review` |
| `issues[]` | Failed checks with the fields they involve |
| `records[]` | `ElectricityRecord`, `ActivityRecord` (fuel), `PrecursorInput`, `GoodOutput`, `GoodSale` |
| `model_calls[]` | Model actually used, stop reason and tokens per call |

## Run it

```bash
cd "CBAM/DOCUMENT EXTRACTOR"
pip install -e ".[dev]"
ant auth login   # or set ANTHROPIC_API_KEY

cbam-extract samples/docs/*.pdf samples/docs/*.jpg samples/docs/*.xlsx samples/docs/*.csv --out results/
```

The command prints one line per file and exits 0 if everything was auto-accepted, 1 if anything needs review, 2 if a file failed.

From Python:

```python
from cbam_extractor import Extractor

result = Extractor().extract("bill.pdf")
for record in result.records:
    print(record.record_type, record.model_dump())
```

## Samples and tests

`samples/generate_samples.py` writes fictional documents for a Ludhiana re-roller and its second plant in Mandi Gobindgarh (all names and GSTINs are made up) into `samples/docs/`. The clean set:

| File | Kind | What it exercises |
|---|---|---|
| `electricity_bill_2026-10.pdf` | DISCOM bill | Meter maths with MF 20, solar units, Indian digit grouping |
| `electricity_bill_2026-10_scan.jpg` | Noisy scan of the same bill | No text layer, model boxes, duplicate detection |
| `coal_invoice_SCT-2026-1142.pdf` | GST e-invoice with IRN | Coal in MT, GCV printed but no NCV |
| `furnace_oil_lpg_invoice_PE-88315.pdf` | Two fuels | Furnace oil in KL, LPG in Kgs |
| `billet_invoice_MGI-T-5521.pdf` | Billet purchase | Heat numbers, MTC references, works address of the supplier installation |
| `scrap_invoice_SM-0931.pdf` | Scrap purchase | Mixed MT and Kgs lines |
| `production_register_2026-10.xlsx` | Excel register | Cell provenance, skipping the TOTAL row |
| `tally_sales_register_2026-10.csv` | Tally export | EU and non-EU buyers |

`samples/generate_messy_samples.py` adds the messy set:

| File | What it exercises |
|---|---|
| `electricity_bill_bimonthly_2meters_pa.pdf` | Punjabi / English bill, Gurmukhi digits in the date, name only in Gurmukhi, 61 days, two meters, kVAh billing |
| `production_book_kachha_2026-11.jpg` | Handwritten production book photo: Hindi heading, ditto mark, struck-through correction, total row |
| `billet_invoice_MGI-T-5521_stamped_photo.jpg` | Phone photo with a stores stamp across the quantity |
| `coke_invoice_KC-2207_unit2.pdf` | Ship-to the second plant, freight line |
| `coke_credit_note_KC-CN-0041.pdf` | Credit note for a weight shortage against that invoice |
| `weighbridge_slip_7781_PB10JK5521.jpg` | Dharam kanta slip for the same truck, party written by hand |
| `tally_sales_register_messy_2026-11.xlsx` | Tally export with title rows, two-row headings, text quantities and amounts, a continuation row, a scrap sale, subtotals, formulas without values, a hidden sheet |
| `electricity_bill_2026-10_photo_part{1,2}.jpg` | One bill photographed in two overlapping halves |

The Gurmukhi and Devanagari text uses GNU FreeSerif (`fonts-freefont-ttf`). Neither reportlab nor Pillow shapes Indic scripts, so vowel signs sit slightly off in the rendering; the characters in the text layer are correct, which is what the tests check.

It also writes `samples/model_outputs/`, the ideal extraction for each document in exactly the shape the API returns, with boxes computed from where the generator drew each string. The tests replay these through the full pipeline (real loading, grounding, validation and mapping) without calling the API, and then break them on purpose: a transposed meter reading, an invented quantity, a missing consumer number, a wrong GSTIN, a low-confidence classification, a refusal.

```bash
pytest -q                     # offline: 124 tests
pytest -m live -s             # calls Claude on the samples; needs ANTHROPIC_API_KEY
```

## Design choices

- **Grounding over self-reported boxes.** Vision models are good at reading and weaker at precise coordinates, so on text PDFs the box comes from the PDF, and the model's box is used only for scans, at a lower weight.
- **No union types in the wire schema.** Absence is `found: false` rather than `null`, which keeps the compiled grammar small and well inside the API's structured-output limits. The Python models turn absences back into `None`.
- **The model never calculates.** The prompt allows only digit-grouping removal, date formatting and transliteration. All arithmetic and unit conversion happen in code, where a verifier can read it.
- **Opus for extraction, Haiku for classification**, as the dossier suggests. Both are settings (`--model`, `--classifier-model`, `--effort`).

## Not done yet

- Everything above is tested on generated samples and recorded ideal outputs. How well Claude itself reads real handwriting, stamps and faded carbon copies can only be measured on real documents; see the real-document test plan.
- Per-DISCOM templates (PSPCL, MSEDCL …), e-invoice QR decoding, Tally XML/ODBC import, and MTC and fuel lab report schemas.
- CN code confirmation: `cn_code_suggestion` is the first eight HSN digits until the CN mapper confirms it.
- Storage (Postgres, S3) and a review UI that draws `box` on the page.
