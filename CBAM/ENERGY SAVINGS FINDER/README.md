# Energy savings finder

Reads a factory's electricity bills and works out what it is overpaying, in rupees, with the working shown. It is the "Bijli Bill Doctor" product: sold on its own to any factory on a Punjab large or medium supply connection, and given to CBAM customers as a free extra. It reuses the CBAM document extractor (`../DOCUMENT EXTRACTOR`) to read the bills.

```
bill PDFs / photos ─► extractor (v0.3 bill fields) ─► Bill ─┐
bills typed into a CSV ─────────────────────────────► Bill ─┼─► recalculate each bill ─► checks ─► report (PDF, Markdown, JSON)
site settings (industry, sector, production, DG log) ───────┘   at the PSPCL tariff
```

## What it finds, and how sure each answer is

A bill can answer some questions exactly and others only point at them. Every finding says which:

| Kind | Meaning | Checks |
|---|---|---|
| **Exact** | Worked out from the bill and the published tariff alone, and the tariff file reproduces these bills | Power factor (kVAh billing), contract demand, night tariff, late payment surcharge, demand surcharge |
| **Estimate** | Rests on a stated assumption: fewer than 12 months of bills, demand at the time of peak, day use under the night tariff limit | Same checks when the data is thin; demand-charge part of power factor |
| **Needs a check** | Money is visibly lost, but where or exactly how much needs a site visit or PSPCL | Bill lines that do not match the tariff, estimated readings, wrong category, meter arithmetic, voltage surcharge, evening peak use, kWh per tonne, DG diesel per unit |
| **Nothing to save** | Checked and fine; screens a factory out in minutes | Power factor already good, contract demand fits, night tariff does not fit |

The headline ("You can save about ₹X a year") counts only exact and estimated tariff fixes and avoidable charges. Flags are shown as a separate range.

## How it works

### 1. Reading the bill (`../DOCUMENT EXTRACTOR`, v0.3)

The CBAM extractor already read consumer number, period, contract demand, kWh, kVAh, power factor and meters. v0.3 adds what the savings checks need: maximum demand (MDI), sanctioned load, supply voltage, reading status (actual or estimated), night tariff option, kVAh by time-of-day slot (night 10 PM–6 AM, peak 6–10 PM, normal), and every charge line (fixed, energy, ToD surcharge and rebate, FPPAS, voltage surcharge and rebate, demand surcharge, electricity duty, IDF, municipal tax, late payment, arrears, others).

The rules that make the CBAM extractor auditable apply unchanged: Claude copies each value with its quote, page and box; the box is checked against the PDF's own text; the model never adds or calculates; and new checks catch misreads (ToD slots must add up to kVAh, a printed power factor must equal kWh ÷ kVAh, demand must be plausible against contract demand). Values below the confidence threshold go to review, and any finding that rests on one is marked "check before sending".

`ingest.py` turns an extraction into a `Bill`, keeping every value's page, quote and confidence. Units are normalised (MWh → kWh, MVA → kVA, a maximum demand printed in kW → kVA with the bill's power factor); any other unit is flagged. Bills can also be typed into a CSV with the same field names, which is how the first scans are done by hand.

### 2. The tariff file (`src/energy_savings/tariffs/pspcl_<year>.json`)

One file per financial year, so bills on either side of 1 April use the right rates. Each file holds the categories by contract demand band (MS, LS general, LS PIU) with fixed ₹/kVA/month and energy ₹/kVAh, the 80% fixed-charge rule, the night tariff, the ToD seasons, the demand surcharge, and its sources.

| | FY 2025-26 | FY 2026-27 |
|---|---|---|
| LS general 100–1000 kVA | ₹210/kVA, ₹6.60/kVAh | ₹210/kVA, ₹5.90/kVAh |
| LS general above 1000 kVA | ₹280/kVA, ₹6.70/kVAh | ₹280/kVA, ₹6.00/kVAh |
| MS | ₹145/kVA, ₹6.25/kVAh (above 20 kVA) | ₹130/kVA, ₹5.83/kVAh (above 50 kVA) |
| Night tariff (10 PM–6 AM) | ₹5.50/kVAh, 50% fixed | ₹5.50/kVAh, 50% fixed |
| ToD peak (16 Jun–15 Oct, 6–10 PM) | +₹2.00/kVAh | +₹2.00/kVAh |

Sources: [PSPCL Annexure A, FY 2026-27](https://docs.pspcl.in/docs/cecommercial2620260409130617682.pdf) (both years' rates and the 80% rule), [PSPCL ToD circular FY 2025-26](https://docs.pspcl.in/docs/cecommercial2520250329183246514.pdf), [PSPCL night tariff circular 09/2025](https://docs.pspcl.in/docs/cecommercial2520250329184814933.pdf), and press reports of the FY 2026-27 order for ToD and night tariff continuing.

Values not confirmed for FY 2026-27 are marked `verified: false` and listed under "Before sending" in every report that uses them: the ToD night rebate amounts and the ₹5.50 floor on them, the night tariff's 10% day-use limit, and the demand surcharge rate (₹750/kVA, from the FY 2023-24 conditions). **Check these against one real 2026-27 bill before the first paid scan.** Add the FY 2027-28 file when the April 2027 order comes out; a bill with no tariff file is reported, not guessed.

### 3. Recalculating the bill (`simulate.py`)

Every saving is *bill now − bill after the fix*, both recalculated here from the same tariff:

```
billed demand  = max(80% × contract demand, max demand), capped at contract demand
fixed          = rate(category) × billed demand × months       (× 50% on the night tariff)
energy         = kVAh × rate                                   (night tariff: night kVAh × 5.50 + rest × rate)
ToD            = peak kVAh × 2.00 in season − night kVAh × rebate (rate after rebate ≥ 5.50)
FPPAS, voltage = the bill's own amounts as rates per kVAh / share of energy, so they scale with the units
```

The period is walked day by day, so a bill crossing 1 April or 16 June is split by days. A monthly bill is one month of fixed charges whatever its length (28–31 days), a two-month bill two.

Recalculating the bill *as it stands* and comparing with the printed lines (2% or ₹100 tolerance) does two jobs. It finds billing errors. And it shows whether the tariff file explains this factory's bills: a saving is only called exact when at least 75% of the bills match on the lines that saving depends on (energy and ToD lines for power factor, the fixed charge line for contract demand). One or two bills out of line are reported as billing errors and do not spoil the rest.

### 4. The checks (`checks.py`)

- **Power factor.** kVAh = kWh ÷ PF, so at the target PF (0.98, settable) each bill's kVAh is kWh ÷ 0.98. The saving is the recalculated difference, which carries ToD, FPPAS and voltage charges along. A lower PF also raises maximum demand in kVA; that part is shown only as the top of the range, because it assumes the PF at peak equals the month's average. Capacitor size: kVAr = peak kW × (tan φ₁ − tan φ₂), rounded up to 25 kVAr, with a cost range and payback.
- **Contract demand.** Fixed charges never fall below 80% of contract demand, so the most worth cutting to is highest demand ÷ 0.8 (25% headroom over the highest peak), rounded up to 5 kVA, never below the smallest MS band. If the cut changes the category, the new category's rates are used. If demand went above the contract, it compares the surcharge paid with the cost of a higher contract instead.
- **Night tariff.** Needs kVAh by slot. The rule allows at most 10% of night units between 10 AM and 10 PM; the bill's day and peak slots include 6–10 AM, so they are an upper bound. A month under the limit is a sure saving; a month over it is a possible one until the meter's hourly (MRI) data confirms it.
- **Billing.** Recalculation mismatches, late payment surcharge, voltage surcharge, estimated readings, category against contract demand and industry type, meter arithmetic failures from the extractor, missing months.
- **Usage flags.** Evening peak surcharge paid in June–October (scaled to one season). kWh per tonne against the BEE (2022) survey range for re-rolling (70–170 kWh/t, coal 62–200 kg/t), and against the factory's own typical month for every sector. DG set kWh per litre against 2.8–3.4 (BEE Guide Book 3, Table 9.5), over the logged months only, since DG use follows power cuts.

Duty and taxes: savings are charges before duty. The report adds the bill's own duty share (ED + IDF + municipal tax ÷ the charges they sit on) to give a "with taxes" figure, rather than assuming a rate.

Fixes interact (a better power factor lowers demand, a lower contract changes what that is worth), so the headline is one recalculation with all tariff fixes applied, not the sum of the rows.

### 5. The report (`report.py`)

`energy_scan.pdf` (page 1 for the owner, then how every number was worked out), `energy_scan.md` (for WhatsApp and review) and `energy_scan.json` (for a dashboard). Every finding lists its steps with the numbers, the bill values used with page and quote, its assumptions, and what to do.

## Run it

```bash
cd "CBAM/ENERGY SAVINGS FINDER"
pip install -e "../DOCUMENT EXTRACTOR" -e ".[dev]"

energy-scan bills/*.pdf --site site.json --out report/   # reads the bills with Claude (needs ANTHROPIC_API_KEY)
energy-scan results/*.json --site site.json             # extractions saved earlier (--save-extractions): no API call
energy-scan examples/worked_example_bills.csv            # bills typed into a sheet
```

`site.json` (all optional): `name`, `industry` (`general` or `piu`), `sector` (`steel_rerolling`, `forging`, …), `production` (`[{month, tonnes, coal_kg}]`), `dg` (`[{month, diesel_litres, kwh_generated, diesel_inr}]`), `target_power_factor`, `apfc_inr_per_kvar`. Exit code 0 means the report can be sent, 1 means something needs a person's check first.

## Tests

```bash
pytest -q        # 68 tests, offline
```

- `test_worked_example.py`: the planning doc's Ludhiana example (PF 0.88 → 0.98 saves ₹68,412 a month, ₹8.21 lakh a year; contract demand 500 → 350 kVA saves ₹3.02 lakh; about 100 kVAr; ₹11.23 lakh in all), checked against hand arithmetic.
- `test_samples_end_to_end.py`: 12 sample bills for a fictional forging unit (`samples/generate_bills.py`) go through the real extractor pipeline (load, ground, validate) and every check. The generator prices the bills with its own arithmetic, so the recalculation agreeing on 11 of 12 bills, and catching the planted ₹16,800 overcharge on the 12th, is two independent calculations agreeing. Every planted problem is found: low power factor, oversized contract demand, late payment, estimated reading, evening peak use, a bad month per tonne, an inefficient DG set.
- `test_tariff_and_simulate.py`: categories, bands, seasons, the rebate floor and the recalculation against hand-worked bills, including a bill across 1 April.
- `test_checks_edge_cases.py`, `test_review_regressions.py`: short histories, missing values, low-confidence values, contract demand changes, demand above contract, two connections, duplicates, units printed in kW or MWh, bills outside the tariff years, and one test for each issue an independent code review found.

## Not done yet

- **Real bills.** Everything is tested on generated bills. Before selling, run 12 months of real PSPCL bills from 3–5 factories, compare with the hand scan and an electrician's view, and confirm the `verified: false` tariff values. PSPCL's own bill layout and slot labels may need a hint in the extractor prompt.
- Other DISCOMs (tariff files and kWh-billed states, where power factor works through a penalty instead of kVAh).
- Report in Punjabi and Hindi (reportlab cannot shape Gurmukhi or Devanagari; needs an HTML-to-PDF step).
- WhatsApp intake, and monitoring with clamp-on meters for the losses a bill cannot see.
- Vehicle fuel (km per litre from trip logs).
