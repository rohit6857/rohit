# CBAM reporting platform

The complete CBAM tool for Indian steel exporters, built on the document extractor in `../DOCUMENT EXTRACTOR`. A factory uploads its bills, checks what was read, gets its billet supplier's data through a link, and downloads three things: the communication for its EU buyer (Excel), a summary PDF, and an evidence pack for the verifier.

```
upload bills ─► extractor ─► review screen ─► data points ─┐
supplier link (billet maker fills in or works out its SEE) ─┼─► engine ─► checks ─► Excel + PDF + evidence pack
settings (goods, precursors, stocks, price, rate) ──────────┘                    └► savings dashboard
```

## What "accurate" means here

Under CBAM only an **accredited verifier** can verify emissions. The tool does not replace that. It makes sure that what reaches the verifier is right and easy to check:

1. **Same answer as the hand calculation.** The engine reproduces the hand-built worked example (`examples/CBAM_worked_example_TMT_7214.xlsx`, TMT rebar from a Ludhiana re-roller) to 12 significant figures: every cell of sheets 4, 5 and 6, including the cost path to 2034 (`tests/test_worked_example.py`).
2. **Same answer three ways.** Every calculation is also redone in plain arithmetic, without the engine (check `X01`, run on every report and on 60 randomly generated plants in the tests). The Excel output rebuilds the whole method as live formulas; the tests recalculate it in LibreOffice and compare every result with the engine (`tests/test_reports.py`).
3. **Official values, not copied numbers.** Default values and benchmarks are loaded from the Commission's own workbooks by `tools/refresh_reference.py` (default values per Impl. Reg. 2025/2621 as corrected by 2026/1740; benchmarks per Impl. Reg. 2025/2620). A CN code that is too short to pick one value (e.g. "7207") is refused, not guessed.
4. **Checks a verifier would run** (`engine/checks.py`), each in plain words with what to do:
   - *trace*: every input has a document, a supplier communication or a published table behind it; assumptions are listed; documents not yet reviewed block the report
   - *balance*: opening + received − closing stock; rolling yield (more steel out than billets in is an error)
   - *range*: NCV and emission factor inside IPCC ranges; coal kg/t and kWh/t inside the BEE (2022) survey of Punjab re-rollers; own emissions per tonne; supplier SEE plausible for its route
   - *rules*: unverified supplier data cannot be declared; shipments cannot exceed production; de minimis; quarter without an official price
5. **Every number traced.** Each value is a traced quantity that keeps its formula and links to its inputs, down to the file (SHA-256), page, cell and quoted text. The dashboard's "how every number was worked out" page and the evidence pack's `calculation.json` / `trace.csv` let anyone walk it.

## The method (definitive period, iron and steel)

```
fuel emissions  = AD [t] × NCV [GJ/t] / 1000 × EF [tCO2/TJ] × OxF
AttrEm          = max(0, DirEm + imported heat − exported heat − on-site power)
ae              = AttrEm / AL                       m_i = M_i / AL
SEE             = ae + Σ m_i × SEE_i                (Guidance No. 3 eq. 59-63)
SEFA, defaults  = CF × CSCF × BM_B(good, route of the default value)
SEFA, actual    = CF × CSCF × (BM_A(good) + Σ m_i × BM_i)
certificates/t  = max(0, SEE − SEFA − carbon price paid deduction)
```

Three scenarios are always shown: (1) EU default values, (2) own data with default billets, (3) own data with the supplier's data. Indirect emissions do not count for steel; electricity is recorded for information.

### What changed against the hand-built workbook

The workbook left two benchmark values as placeholders. With the official benchmarks workbook loaded, the tool uses:

| Benchmark | Workbook | Official (2025/2620) |
|---|---|---|
| Column A, 7214 20 00 (own rolling step) | 0 (placeholder) | **0.038** |
| Billet 7207 11 16, scrap route E, with supplier data | 0.066 (Column B) | **0.065** (Column A) |

So the fully-actual cost for the example falls from **€9.83/t to €6.86/t**, and own data with default billets from €303.07/t to €300.02/t. The default-values scenario (€277.18/t) does not change. `cbam-report example --workbook-benchmarks` reproduces the workbook exactly.

### Points to confirm with a verifier

- Mark-up on default **precursor** values: applied by default (conservative); a switch in settings turns it off.
- Supplier SEFA: when the supplier gives its production route, Column A for that route is used; a supplier that itself buys DRI or pig iron should give its own benchmark figure (field on the supplier form).
- Template: the Excel follows the field list of the Commission's communication template v2.1.1 (13 Dec 2024, the latest on the Commission page on 14 Dec 2026). Sheet `7_Template_map` says where each value goes in that template; automatic filling of the official template is not done yet.
- Q4 2026 certificate price is published around 4 Jan 2027; until then shipments in Q4 use the latest published price and a warning says so.

## Run it

```bash
cd "CBAM/PLATFORM"
pip install -e ".[dev]"
pip install -e "../DOCUMENT EXTRACTOR"      # optional: automatic reading of documents

cbam-report example out/                    # reports for the worked example
cbam-report quote-example out/              # sample order quote: exporter worksheet + one-page buyer statement
cbam-report seed-demo                       # demo@example.in / demo-password, filled from the worked example
cbam-report serve                           # http://127.0.0.1:8000
```

Settings (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `CBAM_STORAGE` | `./data` | uploaded files, reports and the SQLite database |
| `DATABASE_URL` | SQLite in `CBAM_STORAGE` | e.g. `postgresql+psycopg://user:pass@host/cbam` |
| `CBAM_SECRET` | random per start | session signing key; set it in production |
| `CBAM_HTTPS_ONLY` | off | `1` to send the session cookie over HTTPS only |
| `CBAM_EXTRACTOR` | `claude` if `ANTHROPIC_API_KEY` is set, else `off` | `replay:<folder>` replays recorded extractions (demo) |

## The app

| Page | What it does |
|---|---|
| Sign up / log in | Email and password (scrypt hashes), signed session cookie, CSRF token on every form |
| Factories | One workspace per installation; owner, editor and viewer roles; nobody sees a factory they are not a member of |
| Documents | Upload PDFs, phone photos, Excel and Tally exports; re-uploads caught by hash; the extractor runs in the background |
| Review | The document beside the values read from it, with the quoted text, page and confidence; changing a value read from a document needs a reason, keeps the original and goes in the audit log |
| Data | Every number used, with its source; add stocks, lab NCVs, carburiser, manual entries |
| Suppliers | A link for the billet maker: enter its SEE, or its annual totals and the tool works it out with the same engine; upload the verification statement; you accept it before it is used |
| Dashboard | Cost per tonne in the three scenarios, the saving on what was shipped, the cost path to 2034, the checks, and month-by-month data coverage |
| Reports | Excel + PDF + evidence pack, marked DRAFT while any check is an error; audit log |

## The product pages (customer-facing)

| Page | Who | What it does |
|---|---|---|
| `/` | anyone | Landing page; signed-in users see their factories |
| `/check` | anyone, no login | **Free CBAM cost check** for any CBAM good from any country: buyer's cost with EU defaults and with your own data, every step shown, cost path to 2034, WhatsApp share link (the URL keeps the inputs) |
| `/rules` | anyone | Every EU rule applied, with its legal source |
| `/passports` | supplier (login) | **Supplier carbon passport**: enter emissions once, get a link and QR code; `/p/{token}` is public and shows emissions, route and verification status only. "Statement on file" = verifier named + statement uploaded; the tool does not check the statement |
| `/f/{id}/suppliers` | exporter | "Use a carbon passport": paste a passport link, its data arrives as *submitted* and is used only after you accept it |
| `/f/{id}/quote` | exporter | **Order quote** from the factory's data: buyer's CBAM bill three ways, net if you absorb it, lowest acceptable price; buyer statement PDF (with contract wording) and internal worksheet PDF |
| `/f/{id}/energy` | factory | **Energy savings finder** on a CSV of electricity bills (or the sample bills); PDF and WhatsApp text |

### All CBAM sectors (`engine/goods.py`)

The reference tables now hold every sector in the Commission's workbook (cement, fertilisers, aluminium, hydrogen, iron and steel: 11,930 default values incl. Annex IV, 1,804 benchmarks). Rules in `reference/rules.json`:

- indirect emissions count for cement and fertilisers only (Reg. 2023/956 Annex II)
- mark-up on defaults: 10/20/30 % for 2026/2027/2028+; fertilisers 1 %; electricity none
- where a country has no value ('-' or not listed), the highest default value (Annex IV) is used
- benchmark suffix (1) for 2026-27, (2) for 2028-30 (now also in the full factory engine)
- 50 t de minimis (not hydrogen or electricity); carbon price paid deducted (Art. 9; India: 0)
- with an actual SEE the quick estimate uses Column B for the stated route; the exact figure (Column A + precursors) comes from the full factory calculation

Not covered: electricity as a CBAM good (Annex III values; not exported from India to the EU).
Points to confirm: Annex IV as fallback for countries with '-' values; route letter meanings F/G/H/J.

## Hosting (private test link)

`CBAM/Dockerfile` builds the whole app (platform + extractor + energy savings finder). `render.yaml` at the repository root deploys it on [Render](https://render.com) in Singapore: the smallest paid instance (USD 7 a month) plus a 1 GB disk (USD 0.25 a month) that keeps the SQLite database and uploads across restarts.

1. Render: sign up with GitHub, **New > Blueprint**, pick this repository and branch.
2. Fill in when asked: `CBAM_INVITE_CODE` (only people with it can sign up), `CBAM_DEMO_PASSWORD` (optional demo account `demo@example.in` with the worked example), `CBAM_PUBLIC_URL` (the `https://….onrender.com` address, after the first deploy), `ANTHROPIC_API_KEY` (optional, reads uploaded bills).
3. `CBAM_SECRET` is generated by Render. Keep it: changing it logs everyone out and voids reset links.

### Testing for free

**On your own computer** (no account, nothing to pay): install Python 3.10+ ([python.org](https://www.python.org/downloads/); on Windows tick "Add python.exe to PATH"), download this repository as a ZIP and unzip it, then double-click `CBAM/run_local.bat` (Windows) or run `bash CBAM/run_local.sh` (Mac). The first run installs everything into `CBAM/.venv` (a few minutes), creates the demo account and opens http://127.0.0.1:8000 (demo@example.in / demo-password). Data stays in `CBAM/local-data`.

**Free test host** (Render free web service + Neon free Postgres): free Render services sleep after 15 minutes without visitors (about a minute to wake), cannot attach a disk, and lose files on every restart, so the database goes to Neon's free plan (1 GB, no expiry) instead of Render's free Postgres (deleted after 30 days).

1. [Neon](https://neon.com): sign up, create a project (region: Singapore if offered), copy the connection string.
2. Render: New > Web Service > this repository, branch `master`, Language **Docker**, Root Directory `CBAM`, Instance type **Free**, Health check path `/healthz`.
3. Environment: `DATABASE_URL` = the Neon string, `CBAM_SECRET` = any long random text, `CBAM_INVITE_CODE`, `CBAM_DEMO_PASSWORD`.

Accounts, factories, data points, passports and supplier responses are in the database and survive. Files do not: uploaded documents, generated reports and quote PDFs, passport statement PDFs and energy scans disappear when the service sleeps, so download them straight away. Move to the paid blueprint (disk) or add S3 storage before real customers use it.

Hosting settings in addition to the table above:

| Variable | Meaning |
|---|---|
| `CBAM_INVITE_CODE` | sign-up asks for this code; the site also asks search engines not to index it |
| `CBAM_PRIVATE` | `1`/`0` to force the no-index setting either way |
| `CBAM_PUBLIC_URL` | address used in reset emails and `reset-link` |
| `CBAM_DEMO_PASSWORD` | `cbam-report start` creates the demo account once with this password |
| `CBAM_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM` | mail for password-reset emails; without them, run `cbam-report reset-link EMAIL` in the Render shell and send the link yourself |
| `PORT`, `HOST` | set by the host; `start` binds 0.0.0.0 and trusts the proxy's `X-Forwarded-*` headers so links and QR codes use https |

`/healthz` is the health check. Back up `/data/cbam.db` before upgrades (Render: disk snapshots are daily). For more than one instance, switch `DATABASE_URL` to Postgres and file storage to S3 (not done yet).

## Layout

```
src/cbam_platform/
  engine/       trace.py (traced numbers), model.py (inputs), reference.py (published values),
                calculate.py (the method), checks.py (accuracy checks)
  reference/    default_values.csv, benchmarks.csv (from the Commission's workbooks), rules.json, sources.json
  reports/      workbook.py (Excel), pdf.py (summary), evidence.py (zip for the verifier)
  ingest.py     extractor records -> data points
  app/          FastAPI app, database, templates
  demo.py       worked example workbook -> inputs
tools/refresh_reference.py   rebuild reference tables from new Commission workbooks
tests/          136 tests
```

## Order quote (sample)

`reports/quote.py` turns the same calculation into a quote aid for one order, before the exporter prices it. The sample (`cbam-report quote-example`) is the worked-example mill quoting 500 t of TMT to a German buyer for import in Q1 2027 (2027 CBAM factor 0.95 and default mark-up 20%), with the billet supplier's data marked not yet verified:

- **Exporter worksheet** (internal): the buyer's CBAM bill three ways (EUR 157,569 on defaults, EUR 169,821 with own data but default billets, EUR 3,540 with own and supplier data), the net price if the buyer asks the exporter to absorb CBAM, the lowest CBAM-inclusive price to accept, and the order's CBAM at other certificate prices.
- **Buyer statement** (one page, sent with the quotation): embedded emissions and CBAM cost with the factory's data versus EU defaults, marked ESTIMATE until verified, and suggested clauses on who pays CBAM, an emissions guarantee with a fallback if verification fails, and carbon price changes.

`tests/test_quote.py` redoes the figures by hand and checks nothing internal reaches the buyer page. Price, floor and buyer are illustrative; there is no input form yet.

## Not done yet

- Filling the Commission's official template workbook cell by cell (the map is there; the template's own formulas would then be a fourth cross-check).
- More than one production process per factory in the app (the engine supports it).
- Email sending of supplier links and password reset; file storage on S3.
- Real-document trials: the extractor is tested on generated samples only.
