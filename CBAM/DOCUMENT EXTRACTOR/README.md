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

`samples/generate_samples.py` writes eight fictional documents for one month at a Ludhiana re-roller (all names and GSTINs are made up) into `samples/docs/`:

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

It also writes `samples/model_outputs/`, the ideal extraction for each document in exactly the shape the API returns, with boxes computed from where the generator drew each string. The tests replay these through the full pipeline (real loading, grounding, validation and mapping) without calling the API, and then break them on purpose: a transposed meter reading, an invented quantity, a missing consumer number, a wrong GSTIN, a low-confidence classification, a refusal.

```bash
pytest -q                     # offline: 76 tests
pytest -m live -s             # calls Claude on the samples; needs ANTHROPIC_API_KEY
```

## Design choices

- **Grounding over self-reported boxes.** Vision models are good at reading and weaker at precise coordinates, so on text PDFs the box comes from the PDF, and the model's box is used only for scans, at a lower weight.
- **No union types in the wire schema.** Absence is `found: false` rather than `null`, which keeps the compiled grammar small and well inside the API's structured-output limits. The Python models turn absences back into `None`.
- **The model never calculates.** The prompt allows only digit-grouping removal, date formatting and transliteration. All arithmetic and unit conversion happen in code, where a verifier can read it.
- **Opus for extraction, Haiku for classification**, as the dossier suggests. Both are settings (`--model`, `--classifier-model`, `--effort`).

## Not done yet

- Hindi and Punjabi documents are handled by the prompt but there is no sample for them yet (the build machine had no Devanagari or Gurmukhi font).
- Per-DISCOM templates (PSPCL, MSEDCL …), e-invoice QR decoding, Tally XML/ODBC import, and MTC and fuel lab report schemas.
- CN code confirmation: `cn_code_suggestion` is the first eight HSN digits until the CN mapper confirms it.
- Storage (Postgres, S3) and a review UI that draws `box` on the page.
