# CBAM compliance startup: master plan

Dec 14, 2026

## Summary

The startup helps small Ludhiana steel exporters turn their bills and registers into verified CBAM carbon numbers, so their EU buyers pay about €7 a tonne instead of about €277. The demand is real and driven by law, not by marketing. The risk is competition, so the plan wins on local, hands-on service plus a verifier-ready evidence pack.

| Item | Answer |
| --- | --- |
| Customer | Small and micro steel exporters around Ludhiana and Mandi Gobindgarh with EU buyers. Start with fastener, forging and wire exporters, then their billet and wire-rod suppliers |
| Problem | Without verified data, the EU buyer must use penalty default values. For TMT rebar that costs the buyer about €277 per tonne in 2026 |
| What we sell | An AI tool that reads bills and builds the CBAM numbers, plus a consultant (you) who collects data, chases suppliers and prepares the verifier |
| Value created | About €270 per tonne saved. A 200 t shipment saves the buyer roughly ₹54 lakh |
| Recommended price | Essentials ₹45,000 a year, Managed ₹1.2 lakh a year, supplier add-on ₹20,000 a year. The verifier's fee is separate |
| Year-1 investment | About ₹3–5 lakh in cash, plus 12 months of personal living costs |
| Break-even path | About 30 Managed clients gives about ₹36 lakh a year; ₹50 lakh needs about 40 clients or a mix with larger plants |
| Next step | Ten conversations with Ludhiana exporters in the next 30 days, using the script in the last section |

The product is already built: a document extractor ([PR 8](https://github.com/rohit6857/rohit/pull/8)) and a full reporting app with a verifier evidence pack ([PR 9](https://github.com/rohit6857/rohit/pull/9)). What is missing is testing on real factory bills and the first paying customers.

## Inception and the idea in plain language

The idea came from looking for a business where data and AI skills solve a real, paid problem for Punjab's industrial belt. Steel units in Ludhiana and Mandi Gobindgarh have a new, urgent problem with a deadline: the EU's carbon border tax.

**What CBAM is, in one paragraph.** CBAM (Carbon Border Adjustment Mechanism) is an EU rule. When steel enters the EU, the EU importer must pay for the CO2 released while making it, at roughly the EU carbon price (€82.32 per tonne of CO2 in Q3 2026). Payments apply to goods imported from 1 January 2026, and the first annual declaration and payment for 2026 is due by 30 September 2027.

**Why it hurts small exporters.** The importer can use the factory's real, verified emissions. If the factory gives nothing, the importer must use EU default values, which assume a dirty process and add a penalty mark-up (10% in 2026, 20% in 2027, 30% from 2028). Defaults make Indian steel expensive, so buyers either cut the price they pay or switch to suppliers who give data. Indian shipments have already been held up and orders lost ([Business Standard](https://www.business-standard.com/industry/news/indian-msme-exporters-hit-by-seizures-as-cbam-payment-phase-begins-126012801235_1.html)).

**Why it is a business.** Most small Punjab units use scrap and induction furnaces, which really are low-carbon, and only fuel burnt on site counts for steel, not electricity. So their true number is far below the default. The gap is worth hundreds of euros per tonne, but getting it requires paperwork they cannot do alone:

1. Collect a year of coal, fuel, billet and production bills.
2. Turn them into CO2 per tonne using the EU method.
3. Get the billet or wire-rod supplier to do the same.
4. Have an EU-accredited verifier check it, including a site visit.
5. Send the buyer the official "communication" in the EU format.

**The idea.** We do steps 1, 2, 3 and 5 with an AI tool and on-the-ground help, and we prepare the factory so step 4 passes quickly and cheaply. The factory gets a lower carbon bill for its buyer, keeps its EU orders, and can quote a better price.

## CBAM metrics and calculation

The one number that matters is SEE, the tonnes of CO2 embedded in each tonne of product. Everything else is an input to it or a step from it to euros. The worked example follows TMT rebar (CN 7214 20 00) from a fictional Ludhiana re-roller that buys billets from a scrap-based induction furnace in Mandi Gobindgarh. Plant figures are made up but checked against BEE's survey of Punjab re-rollers; rules, defaults, benchmarks and prices are real (spreadsheet).

### The metrics

| Metric | Plain meaning | Example value |
| --- | --- | --- |
| CN code | The 8-digit EU product code; decides if CBAM applies and which default is used | 7214 20 00 (TMT); billets 7207 |
| Installation | One factory site | Rolling mill, Focal Point, Ludhiana |
| Reporting period | Calendar year | 1 Jan to 31 Dec 2026 |
| Activity data | Fuel or material used: opening stock + purchases − closing stock | 1,920 t coal |
| Net calorific value (NCV) | Energy per tonne of fuel, from lab reports | 5,500 kcal/kg = 23.03 GJ/t |
| Emission factor | CO2 per unit of fuel energy (IPCC standard) | 94.6 t CO2 per TJ for coal |
| Direct emissions | CO2 from fuel burnt on site | 4,183 t CO2 |
| Indirect emissions | CO2 from grid electricity; recorded but not charged for steel | 110 kWh/t, information only |
| Activity level | Good output in tonnes | 24,000 t TMT |
| Precursor | A CBAM input used to make the product | Billets, 25,000 t |
| Specific mass of precursor | Tonnes of billet per tonne of TMT | 1.042 |
| Precursor SEE | The billet maker's own CO2 per tonne | 0.012 verified, or 4.697 default |
| SEE | CO2 per tonne of product, including precursors | 0.186 (verified) |
| Default value | EU's assumed SEE for India, plus mark-up | 4.27 × 1.10 = 4.697 |
| Benchmark and CBAM factor | Free allocation EU mills still get, deducted from the bill; factor 97.5% in 2026 falling to 0% in 2034 | Route E billet benchmark 0.065 |
| SEFA | The free-allocation deduction per tonne | 0.067 |
| Certificate price | Quarterly EU carbon price for 2026 imports | €82.32 (Q3 2026) |
| Carbon price paid | Any carbon price already paid in India; reduces the bill | ₹0 for 2026 |
| De minimis | Importers under 50 t a year are exempt | Buyer imports 1,200 t, so CBAM applies |

### The calculation, step by step

Step 1, direct emissions of each fuel:

```latex
\text{Emissions (tCO}_2\text{)} = \text{Fuel used (t)} \times \text{NCV (GJ/t)} \times \frac{\text{EF (tCO}_2\text{/TJ)}}{1000} \times \text{Oxidation factor}
```

Coal: 1,920 × 23.03 × 94.6 / 1000 × 1 = 4,183 t CO2. Divided by 24,000 t of TMT, the mill's own share is 0.174 t CO2 per tonne.

Step 2, add the precursor to get SEE:

```latex
\text{SEE} = \frac{\text{Own emissions}}{\text{Good output}} + \frac{\text{Billets used}}{\text{Good output}} \times \text{SEE}_{\text{billet}}
```

With the supplier's verified billet value: 0.174 + 1.042 × 0.012 = 0.186. With the default billet value: 0.174 + 1.042 × 4.697 = 5.067.

Step 3, certificates and cost per tonne:

```latex
\text{Cost per tonne} = \max(0,\ \text{SEE} - \text{SEFA} - \text{carbon price paid}) \times \text{Certificate price}
```

### The three answers for 2026

| Scenario | SEE (t CO2/t) | Cost to EU buyer per tonne | On 1,200 t |
| --- | --- | --- | --- |
| 1. EU default values | 4.697 | about €277 | about €332,600 |
| 2. Mill's own data, billet supplier gives nothing | 5.067 | about €303 (worse than defaults) | about €363,700 |
| 3. Mill and billet supplier both verified | 0.186 | about €7 | about €8,000 |

The fully verified figure is €6.86 per tonne after the official benchmarks (0.038 and 0.065) were loaded into the product; the hand-built workbook, with placeholders, showed €9.83. The default case is €277.18 either way.

**The lesson that shapes the business:** a re-roller cannot fix its number alone. The billet is about 96% of the result on defaults, so the billet maker's verified data is what moves the price. Every client engagement must include the supplier. The gap also widens every year as the mark-up rises and free allocation falls: by 2030 the default case is about €400 a tonne against about €12 verified, at today's carbon price.

Points still to confirm with a verifier: whether the 10% mark-up applies to default billet values (the tool assumes yes), and the official Q4 2026 price, due around 4 January 2027 (the running average was €86.37 in late November, per [cbamguide.com](https://cbamguide.com/news/2026-11-26-q4-cbam-certificate-price-tracking-above-q3/)).

## How we help exporters: AI tool plus consulting

We sell an outcome, not software: a verifier-ready CBAM report and a signed-off number the EU buyer accepts. The AI tool does the heavy paperwork so one person can serve many factories; the consulting does what software cannot, which is visiting the shop floor, persuading the billet supplier, and standing beside the owner when the verifier comes.

### What the AI tool does (already built)

| Part | What it does | Status |
| --- | --- | --- |
| Document extractor | Reads photos and PDFs of coal invoices, PSPCL bills, billet invoices, weighbridge slips, Tally exports and stock registers, including Hindi, Gurmukhi and handwriting. Flags blurry, corrected or missing items instead of guessing | [PR 8](https://github.com/rohit6857/rohit/pull/8), 120 tests pass |
| Calculation engine | Bills → emissions → SEE → cost, always in three scenarios (defaults, own data with default billets, fully verified). Every number traces to file, page and quoted text | [PR 9](https://github.com/rohit6857/rohit/pull/9), matches the hand-built workbook |
| Accuracy checks | Stock balances, yields, values outside Punjab ranges, unverified supplier data, more shipped than produced | PR 9, 136 tests pass |
| Supplier link | The billet maker types its number, or enters annual totals and the tool works it out | PR 9 |
| Outputs | EU communication workbook (Excel), one-page summary PDF for the owner, and a zipped evidence pack for the verifier with source files, trace, audit log and file hashes | PR 9; samples in cbam-platform |
| Web app | Login, a workspace per factory, review screen beside the document, savings dashboard | PR 9 |

Not built yet: auto-filling the Commission's own template file, emailing supplier links, and testing on 50–100 real factory bills.

### What the consulting does: the four-meeting engagement

The first engagement runs about six weeks, following the [CBAM playbook](https://claude.ai/artifact/VfhwxWb32ZLfe8rgTfBaUD).

1. **Explain and qualify** (45 minutes, at the factory). Show the owner the three-scenario table with their own tonnes and buyer. Ask: which EU buyers, how many tonnes, has the buyer sent a CBAM questionnaire, who supplies the billets or wire rod?
2. **Collect data** (half a day). Photograph or download 12 months of fuel and material invoices, stock and production registers, lab reports for coal NCV, and electricity bills. Upload to the tool on the spot; the gap report tells you what is still missing.
3. **Walk through the result** (1 hour). Show the owner their SEE, the rupee saving for their buyer, and every flagged item. Agree who chases the supplier and by when.
4. **Hand over to verifier and buyer.** Book the verifier, share the evidence pack, attend the site visit, then send the verified communication to the EU buyer.

After year one, the work is lighter: a quarterly data upload, an annual re-verification, and help with new buyers or new products when CBAM widens to downstream goods in 2028.

### Why exporters pay for this rather than doing it themselves

- They lack time, and the EU method is spread over several regulations and long guidance documents in English.
- The supplier's data is the hard part, and an outsider who visits both factories gets it faster.
- A clean evidence pack shortens the verifier's work, which cuts the verifier's fee.

## Market potential

The market is large nationally and big enough locally for a solo founder: even a small share of Punjab's EU-exposed units is several crore rupees a year, and the rules guarantee it grows until at least 2030.

### The national picture

- India exported 4.0 million tonnes of CBAM-covered steel to the EU in 2025: 2.59 Mt flat, 0.83 Mt long and 0.57 Mt other ([Sandbag, Aug 2026](https://sandbag.be/wp-content/uploads/04.08.2026-Sandbag-CBAM-impact-on-India-updated.pdf)).
- EU imports of iron and steel from India were worth €3.9 billion in 2024 ([Down To Earth, Oct 2026](https://www.downtoearth.org.in/economy/eus-carbon-rules-enter-implementation-phase-putting-indian-msmes-under-pressure)).
- About 180 downstream steel and aluminium products are proposed to join CBAM from 2028, pulling in many more small engineering exporters ([Sandbag](https://sandbag.be/wp-content/uploads/04.08.2026-Sandbag-CBAM-impact-on-India-updated.pdf), [Business Today](https://www.businesstoday.in/amp/industry/story/eus-new-carbon-tax-could-hit-thousands-of-indian-msmes-can-they-adapt-536301-2026-06-11)).
- An earlier estimate in this project put the India market for CBAM data and reporting services at roughly ₹130–225 crore a year ([CBAM Carbon Copilot dossier](https://claude.ai/artifact/PfPpWwtZpxRMGkLGxbzGAq)).

### The Punjab picture

Ludhiana's direct EU exposure is mainly fasteners (CN 7318, already in CBAM scope), forgings, wire and auto parts, not TMT, which is mostly sold inside India. Billet and wire-rod makers in Mandi Gobindgarh and Ludhiana are pulled in because those exporters need their precursor data. That gives two linked customer groups: the exporter who feels the pain, and the supplier whose data fixes it.

A bottom-up sizing, with assumptions to check:

| Item | Assumption | Value |
| --- | --- | --- |
| EU-exporting steel and engineering units in the Ludhiana–Mandi Gobindgarh belt | Estimate; confirm from EEPC, FIEO and DGCI&S lists | 150–400 units |
| Their billet and wire-rod suppliers who need verified data | About 1 supplier per 3 exporters | 50–130 units |
| Average yearly fee | Mix of Managed and Essentials plans (see Pricing) | about ₹1 lakh |
| Serviceable market in Punjab | Units × fee | about ₹2–5 crore a year |
| Year-2 target share | 30–40 clients | about 10% |

The unit count is the weakest number in this plan. A one-day exercise pulling HS 7318, 7326, 7217 and 7214 export records for Punjab from DGCI&S or Comtrade would firm it up.

### Why the demand is real

- **The law forces it.** Payments started on 1 January 2026; the first bill is due 30 September 2027.
- **Buyers are already asking.** At least 10 Indian shipments were held at EU ports in January 2026, and one 7,000 t order was lost ([Business Standard](https://www.business-standard.com/industry/news/indian-msme-exporters-hit-by-seizures-as-cbam-payment-phase-begins-126012801235_1.html)). Buyers now want product-level verified figures in quotes ([SMM](https://news.metal.com/newscontent/104160201-smm-analysis-cbam-costs-and-emissions-data-reshape-european-procurement-of-indian-steel)).
- **Costs keep rising.** The default mark-up goes from 10% to 30% by 2028, and free allocation falls to zero by 2034, so the saving from verified data grows each year.
- **The government is paying.** The TRACE scheme reimburses eligible certification costs for exporters (see Pricing).

Search volume is not a good signal here. Owners learn about CBAM when a buyer sends a questionnaire, or from an export council or CA, so the selling happens through those channels.

## Competitors

Funded competitors already sell almost this exact service, including to Ludhiana, so we must win on being local and hands-on, not on having an idea nobody else has. None of them publishes prices.

| Competitor | What they offer | Who they target | Price | Weak spot we can use |
| --- | --- | --- | --- | --- |
| [CarbonSettle](https://carbonsettle.com/cbam-steel-exporters-india) | Managed CBAM compliance: AI reads bills, calculates emissions, chases suppliers, makes EU XML, prepares evidence for a verifier | Indian steel exporters on all routes; lists Ludhiana (re-rolled steel, fasteners, auto parts) as one cluster | First report free; later prices not published | Remote, national service in English and Hindi; no named verifier partners |
| [CleanCarbon.ai with SEPC Carbon Cell](https://www.tribuneindia.com/news/business/sepc-set-up-by-ministry-of-commerce-and-industry-launches-carbon-cell-with-cleancarbon-ai-to-empower-indian-exporters-on-cbam-compliance/amp) | Training, tools and one-on-one support; government-backed since Aug 2025; claims 200+ exporters and 10,000+ reports | MSMEs, mainly iron and steel, across India | Not published | Scale means standard packages; little time on a small Punjab shop floor |
| [The Sustainability Cloud](https://www.thesustainabilitycloud.com/?p=30043) and other SaaS (Cero, CarbonView, Envint) | Software for emissions mapping and reports, some with consulting | Mid-size and large companies; general carbon accounting | Not published | Owner must do the data work; too complex for a 20-person unit |
| Local consultants and CAs (IndiaMART listings) | Paper-based CBAM help | Any exporter | "Get best quote" | No software, slow, no evidence pack, hard to repeat each year |
| Verifiers themselves (for example TUV Nord, SCS) | Verification, sometimes pre-audit help | Larger exporters | ₹1.5–4 lakh a year for a small plant | Cannot prepare the data they verify, because of impartiality rules |
| Doing nothing | Buyer uses default values | Exporters who hope it goes away | €277 a tonne paid by the buyer, then passed back as a lower price | Gets more expensive every year |

**What this means.** The report itself is becoming cheap or free as an entry hook. The money is in the work around it: getting the supplier's data, preparing the verifier, and repeating it every year. That is where a local founder has a natural edge.

To learn real competitor prices, ask the exporters you meet what they were quoted, and ask verifiers what they see in the market. Do not pose as a customer to get quotes.

## Strategy and edge over competitors

The strategy is to own one cluster completely before anyone else does: be the person every Ludhiana exporter and billet maker knows for CBAM, and get the first verified reports through a verifier before 30 September 2027.

### Five edges to build

1. **Local and in Punjabi.** Visit the factory, speak Punjabi and Hindi, read handwritten registers. National players serve Ludhiana from a call centre.
2. **Cluster network effect.** One billet maker in Mandi Gobindgarh supplies many re-rollers and wire makers. Verify that supplier once and every one of its customers benefits. Sign suppliers and their customers together, and each new client is cheaper to serve than the last.
3. **Verifier-ready evidence pack.** Every number traces to its source page with file hashes and an audit log. Verifiers spend less time, so the client's verifier fee falls. That saving can be larger than our whole fee, which is a strong sales line.
4. **Batch verification days.** Group 4–6 nearby clients into one verifier trip, so travel and site-visit costs are shared.
5. **Price under the national players' managed service.** A solo founder with an AI tool has low costs. Offer a lower managed price and a guarantee: if the verifier rejects our data pack, the next year is free.

### Who to sell to first

| Order | Segment | Why |
| --- | --- | --- |
| 1 | Fastener, forging and wire exporters in Ludhiana with direct EU buyers | They feel the pain directly and products are already in CBAM scope |
| 2 | Their billet and wire-rod suppliers | Needed for the number to fall; sold as a low-cost add-on paid by the exporter or the supplier |
| 3 | TMT and re-rolled steel exporters | Smaller EU volumes; good once the supplier network exists |
| 4 | Downstream engineering exporters from 2028 | About 180 new products join CBAM |

### Channels

- **Export bodies:** EEPC India regional office, FIEO, the Ludhiana fastener and hand-tool associations, and the Mandi Gobindgarh steel associations. Offer a free CBAM session at their next meeting.
- **Chartered accountants and freight forwarders** who already handle the exporters' paperwork. Pay a referral fee of 10% of the first year.
- **Verifiers.** They will meet small exporters who are not ready; become their recommended preparer.
- **EU buyers.** A buyer with several Indian suppliers can ask all of them to use us. One buyer introduction can bring 3–5 clients.

### What not to do

- Do not compete on free reports with funded players; compete on getting the verified number accepted.
- Do not try to serve all of India in year 1. Depth in one cluster is the moat.
- Do not promise a number before seeing the bills. Show the three-scenario range instead.

## Involving verifiers and accreditation bodies

Only a verifier accredited by an EU national accreditation body can verify CBAM emissions, so verifiers are partners, not competitors. We prepare; they check. We must never do both for the same factory, because verification must be independent and impartial.

### Who is who

| Role | Who | What they do | How we work with them |
| --- | --- | --- | --- |
| EU national accreditation body (NAB) | Seven accept applicants from outside the EU: COFRAC (France), ESYD (Greece), Accredia (Italy), RvA (Netherlands), PCA (Poland), SNAS (Slovakia), Swedac (Sweden) ([Greensutra](https://greensutra.in/question/can-indian-body-become-cbam-verifier/)) | Accredit verifiers to check CBAM data | No direct contact needed; use their lists to confirm a verifier is really accredited |
| Accredited CBAM verifier | Firms accredited by a NAB and registered in the CBAM Registry; the Commission publishes the list on its [verification page](https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/cbam-verification_en?prefLang=sv) | Review documents, visit the site, issue the verification report | Partner with 2–3 of them; send prepared clients; book batch site visits |
| NABCB (India) | India's national accreditation board | Accredits bodies to ISO 14065; this helps readiness but does not replace EU CBAM accreditation | Watch for its agreement with Swedac; an Indian route could lower costs later |
| Factory (operator) | Our client and its billet supplier | Owns the data and the result | We act as its preparer |
| EU importer (declarant) | The buyer | Files the declaration and buys certificates | Receives the verified communication from the factory |

### Timeline set by the EU

- April 2026: accreditation bodies start accrediting verifiers.
- From September 2026: accredited verifiers register and start first verifications, with a document review and a site visit.
- From January 2027: verification reports can be issued and shared with buyers.
- February 2027: buyers can start buying certificates.
- 30 September 2027: 2026 declarations and payments due.

Source: [European Commission, CBAM verification](https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/cbam-verification_en?prefLang=sv). Verifier capacity will be tight in mid-2027, which is a reason to book early.

### How the process runs for one client

1. **Before signing:** confirm the buyer, CN codes and tonnes, and that the buyer imports over 50 t a year.
2. **Pick the verifier early:** shortlist an accredited verifier that has Indian site-visit staff; check it on the Commission's list and its NAB's register.
3. **Prepare:** collect bills, run the tool, close every flagged gap, get the supplier's data.
4. **Pre-check:** send the verifier the evidence pack for a desk review before the visit.
5. **Site visit:** attend with the owner; answer questions from the audit trail.
6. **Close findings:** fix anything the verifier raises, regenerate the reports.
7. **Hand over:** the factory sends the verified communication to the EU buyer.
8. **Repeat yearly:** with the same data structure, re-verification is faster and cheaper.

### Partnership terms to propose to verifiers

- We send prepared clients in batches, giving them predictable work in one region.
- They give our clients a fixed, published fee for a standard small plant.
- No commission flows from the verifier to us, to protect their impartiality. We earn only from our own client fee.
- Joint awareness sessions at export associations.

Verification cost for a small plant is about ₹1.5–4 lakh a year ([CarbonSettle guide](https://carbonsettle.com/blog/cbam-verification-cost-in-india-what-accredited-verification-actually-costs)); other guides quote ₹5–15 lakh ([Sustainability Cloud](https://www.thesustainabilitycloud.com/blog/eu-cbam-verifiers-complete-guide-and-checklist-for-indian-exporters-2026-ready/)). Ask each verifier directly for its fee for a standard small plant, as a partner.

## Pricing

Recommended: a Managed plan at ₹1.2 lakh a year as the main product, an Essentials plan at ₹45,000 a year for simple cases, and a supplier add-on at ₹20,000 a year. The verifier's fee is always separate and paid by the client to the verifier.

### Two earlier views, and why they disagree

| View | Price | Yearly per client | Clients needed for ₹50 lakh | Problem |
| --- | --- | --- | --- | --- |
| A. Consulting-style | Setup ₹50,000–1.5 lakh plus ₹10,000–25,000 a month | ₹1.7–4.5 lakh in year 1 | 11–30 | Above what most small units will pay when CarbonSettle gives the first report free and the verifier already costs ₹1.5–4 lakh |
| B. Undercut on reports | ₹25,000–75,000 a year | ₹25,000–75,000 | 67–200 | Too many clients for one person; treats the report as the product when the hard work is the supplier and verifier |

View A fits the revenue goal but not the market. View B fits the market but not a solo founder's capacity. The answer is to price the managed work in the middle and keep a cheap entry plan.

### Recommended price list

| Plan | Price | What's included | For whom |
| --- | --- | --- | --- |
| Essentials | ₹45,000 a year | Tool access, the client uploads documents, CBAM calculation, EU communication workbook, evidence pack, phone and WhatsApp support | Exporters whose billet supplier is already verified, or who have an in-house accounts person |
| Managed (main plan) | ₹1.2 lakh a year, billed ₹60,000 at signing and ₹60,000 at verifier hand-over | Everything in Essentials plus the four meetings, data collection at the factory, one supplier onboarded, verifier booking and attendance at the site visit, buyer hand-over, quarterly updates | Most small fastener, forging, wire and re-rolling exporters |
| Supplier add-on | ₹20,000 a year per extra supplier | Onboarding the billet or wire-rod maker, its calculation and evidence | Paid by the exporter, or by the supplier to serve several exporters |
| Pilot (first 3–5 clients only) | ₹60,000 for Managed | Full Managed service in return for a case study and permission to use anonymised data | Early adopters |

### Why these numbers hold up

- **Value to the client:** verified data saves the EU buyer about €270 a tonne, roughly ₹27,000. The Managed fee equals the saving on about 4.5 tonnes; most clients ship hundreds of tonnes.
- **Against total cost:** a full CBAM job costs a small unit about ₹10–20 lakh ([Free Press Journal](https://www.freepressjournal.in/business/govt-may-reimburse-cbam-certification-costs-for-small-steel-exporters-under-export-scheme)). Our fee plus a verifier is about ₹3–5 lakh, well below that.
- **Against competitors:** a free first report is matched by our pilot price; our managed service includes on-site work and verifier preparation that remote players do not.
- **Revenue:** 30 Managed clients give ₹36 lakh a year. Adding 10 Essentials and 15 supplier add-ons gives about ₹43 lakh. ₹50 lakh needs about 40 Managed clients or some larger plants at ₹2–3 lakh.
- **Capacity:** with the tool, one Managed client takes about 6–8 working days a year after the first year. One person can handle about 5 clients in the first months while learning, and about 25–30 once the process is routine. Hire a field assistant at around 15 clients.

### Government reimbursement

The TRACE scheme under the Export Promotion Mission reimburses testing, inspection and certification costs linked to overseas rules. Under DGFT guidelines amended on 1 July 2026, micro and small enterprises can claim up to 95% of eligible costs, medium enterprises up to 80%, capped at ₹50 lakh per IEC a year. The exporter must file an Intent-to-Claim with DGFT before getting the certificate ([SetIndiaBiz, Oct 2026](https://www.setindiabiz.com/news/export-certification-cost-support-msme-epm)). The Commerce Minister has said CBAM costs are covered and floated full support for small units, but it is not yet clear that CBAM verification or data-preparation fees are eligible ([Angel One, Feb 2026](https://www.angelone.in/news/market-updates/govt-to-reimburse-up-to-75-of-eu-compliance-costs-for-msme-exporters)).

Set prices so they work without the subsidy. Then help clients file the Intent-to-Claim as part of the service; if verification is reimbursed, clients' net cost falls sharply, which makes the sale easier.

## Initial investment

Year one needs about ₹3–5 lakh in cash plus 12 months of personal living costs; five Managed clients cover the cash costs. These figures are estimates, not quotes.

| Item | Year-1 cost (₹) | Note |
| --- | --- | --- |
| Company setup (private limited or LLP), GST, Udyam, bank | 15,000–30,000 | Udyam registration also helps with government schemes |
| Cloud hosting, AI model usage, backups | 60,000–1,20,000 | About ₹5,000–10,000 a month at 10–30 clients |
| Website, domain, email, WhatsApp Business | 10,000–20,000 | Simple site in English, Hindi and Punjabi |
| Travel to factories, verifier visits | 80,000–1,20,000 | About ₹7,000–10,000 a month around Ludhiana and Mandi Gobindgarh |
| Training: GHG accounting or ISO 14064 course, CBAM course | 30,000–60,000 | Gives credibility with verifiers and owners |
| Legal: client contract, data-protection terms, supplier agreement | 20,000–40,000 | One-time, from a local lawyer |
| Professional indemnity insurance | 20,000–40,000 | Covers mistakes in reports |
| Marketing: association events, printed one-pager, sample reports | 40,000–60,000 | Mostly sponsorship of small association meetings |
| Contingency | 25,000–50,000 | About 10% |
| **Total** | **about 3–5 lakh** |  |

**What is already done.** The extractor and the full product were built in this project, which is most of the 6–10 weeks of solo build time estimated earlier. Remaining build work is testing on 50–100 real bills and filling the Commission's template automatically, roughly 3–4 weeks.

**Personal runway.** Plan for 12 months of living costs from savings or part-time income. First revenue is likely in February–April 2027, when exporters rush to get verified data before the September 2027 deadline.

**Funding.** Do not raise money before 10 paying clients. A larger funded plan from earlier in this project (₹71 lakh to ₹1.06 crore, with a team) only makes sense after the cluster model is proven. Startup India seed funds and Punjab startup schemes are options at that point.

## Reaching the first 10 customers

The goal for the next 30 days is 20–30 conversations that lead to 10 serious prospects and 3 signed pilots. These conversations test the idea before more building: if owners say buyers are not asking, or they would not pay, you learn it cheaply.

### Where to find them

1. **Export records.** Use DGCI&S or Comtrade-based directories and IndiaMART or TradeIndia listings to list Ludhiana units exporting HS 7318 (fasteners), 7326 (forgings), 7217 (wire) and 7214 (bars) to EU countries. Aim for a list of 60–80 names.
2. **Associations.** Ask the Ludhiana fastener and hand-tool associations, the Chamber of Industrial and Commercial Undertakings, the Mandi Gobindgarh steel associations and the EEPC India regional office for a 20-minute CBAM slot at a member meeting.
3. **Your own network.** Family, college and LinkedIn contacts who work in Ludhiana factories, their accountants or freight forwarders. A warm introduction is worth ten cold calls.
4. **CAs and forwarders.** They know which clients ship to the EU. Offer a referral fee.
5. **Walk-ins.** Focal Point and Industrial Area A and B in Ludhiana; bring the one-page summary PDF from the sample outputs.

### The first conversation (20 minutes)

Open with their problem, not your product. Ask, and listen:

1. Do you export to the EU? Which products and roughly how many tonnes a year?
2. Has any buyer asked you for CBAM or carbon data? When, and what did you send?
3. Has a buyer asked for a lower price, delayed an order, or mentioned default values?
4. Who supplies your billets or wire rod? Would they share their fuel data?
5. Has anyone quoted you for CBAM help or verification? What was the price?
6. If we could get your buyer's carbon cost from about €277 to under €20 a tonne, what would that be worth to you?

Then show their own three-scenario table on a phone, using their tonnes. Offer the pilot: full Managed service at ₹60,000 for the first few clients.

### Reading the signals

| Signal | Strong positive | Weak or negative |
| --- | --- | --- |
| Buyer pressure | A buyer has sent a CBAM questionnaire or asked for verified data | "Nobody has asked yet" |
| Money already at stake | Price cut, held shipment, lost order, or a quote from a competitor | No change seen |
| Willingness to act | Shares 12 months of bills, or introduces the supplier, within a week | "Send me something on WhatsApp" and silence |
| Willingness to pay | Agrees to the pilot price or asks how to pay; asks about TRACE reimbursement | Only interested if free |
| Referral | Names another exporter or the buyer's contact | No names offered |
| Timing | Wants to start before March 2027 | "Maybe after Diwali" |

### Decision rules after 30 days

- **Go:** at least 3 signed pilots with payment, and at least half of exporters report buyer requests. Proceed with this plan.
- **Adjust:** many buyer requests but few payments. Test a lower Essentials-only price or sell through an association.
- **Rethink:** most exporters have no EU buyer pressure. Move to the next segment (billet suppliers or another cluster) or wait for the 2028 downstream wave.

Keep a simple sheet of every conversation: date, company, product, EU tonnes, buyer pressure (yes or no), quoted competitor price, next step.

## Risks, 12-month roadmap and sources

### Main risks

| Risk | What could happen | Response |
| --- | --- | --- |
| Competition | CarbonSettle or CleanCarbon cut prices or open a Ludhiana office | Lock in suppliers and their customers early; win on verified results and local service |
| Supplier refuses to share data | Re-roller's number stays near defaults | Sell to the supplier as well; show it can serve many buyers with one verification |
| Verifier bottleneck | Too few accredited verifiers before September 2027 | Partner with 2–3 verifiers early; batch visits |
| Rule changes | EU changes defaults, benchmarks or scope | The tool loads the Commission's official workbooks; update yearly |
| Accuracy on real bills | Extractor misreads messy paperwork | Run the 50–100 real-bill test plan before the first client report; a person reviews every flagged value |
| Liability | A wrong number costs a buyer money | Verifier sign-off, clear contract limits, indemnity insurance |
| Demand weaker than expected | Few EU buyers press small units | The 30-day decision rules above; pivot segment early |

### 12-month roadmap

| Months | Focus | Milestone |
| --- | --- | --- |
| Dec 2026–Jan 2027 | Customer conversations; real-bill testing; merge PR 8 and PR 9 | 20–30 conversations, 3 paid pilots |
| Feb–Mar 2027 | Pilot data collection; sign verifier partners; company setup | 3 complete evidence packs |
| Apr–Jun 2027 | First verifications; case study; association talks | 3 verified reports accepted by EU buyers; 10 clients signed |
| Jul–Sep 2027 | Deadline rush | 15–20 clients; all 2026 data delivered before 30 September |
| Oct–Dec 2027 | Renewals; hire field assistant; prepare for 2028 downstream products | 25–30 clients; about ₹30–36 lakh annual revenue run-rate |

### Related work in this project

- [CBAM playbook for Indian steel exporters](https://claude.ai/artifact/VfhwxWb32ZLfe8rgTfBaUD), with the full four-meeting script and objection answers
- Worked example spreadsheet and [explanation](https://claude.ai/artifact/Gc5jsm2pCgHQFWnGJHmCCX)
- [How the CBAM document extractor works](https://claude.ai/artifact/DRaQPDbRyq5bx2v19pp5Ln), including the real-bills test plan
- [CBAM Carbon Copilot dossier](https://claude.ai/artifact/PfPpWwtZpxRMGkLGxbzGAq)
- Code: [PR 8](https://github.com/rohit6857/rohit/pull/8) (extractor) and [PR 9](https://github.com/rohit6857/rohit/pull/9) (product)

### Sources

- [European Commission: CBAM verification](https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/cbam-verification_en?prefLang=sv)
- [European Commission: price of CBAM certificates](https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/price-cbam-certificates_en)
- [cbamguide.com: Q4 2026 certificate price tracking](https://cbamguide.com/news/2026-11-26-q4-cbam-certificate-price-tracking-above-q3/)
- [Greensutra: can an Indian body become a CBAM verifier](https://greensutra.in/question/can-indian-body-become-cbam-verifier/)
- [Sandbag: CBAM impact on India, Aug 2026](https://sandbag.be/wp-content/uploads/04.08.2026-Sandbag-CBAM-impact-on-India-updated.pdf)
- [Down To Earth, Oct 2026](https://www.downtoearth.org.in/economy/eus-carbon-rules-enter-implementation-phase-putting-indian-msmes-under-pressure)
- [Business Standard: shipments held as CBAM payments begin](https://www.business-standard.com/industry/news/indian-msme-exporters-hit-by-seizures-as-cbam-payment-phase-begins-126012801235_1.html)
- [SMM: CBAM reshapes EU procurement of Indian steel](https://news.metal.com/newscontent/104160201-smm-analysis-cbam-costs-and-emissions-data-reshape-european-procurement-of-indian-steel)
- [Business Today: carbon compliance for Indian MSMEs](https://www.businesstoday.in/amp/industry/story/eus-new-carbon-tax-could-hit-thousands-of-indian-msmes-can-they-adapt-536301-2026-06-11)
- [CarbonSettle: CBAM for steel exporters](https://carbonsettle.com/cbam-steel-exporters-india) and [verification cost guide](https://carbonsettle.com/blog/cbam-verification-cost-in-india-what-accredited-verification-actually-costs)
- [Tribune: SEPC Carbon Cell with CleanCarbon](https://www.tribuneindia.com/news/business/sepc-set-up-by-ministry-of-commerce-and-industry-launches-carbon-cell-with-cleancarbon-ai-to-empower-indian-exporters-on-cbam-compliance/amp)
- [The Sustainability Cloud: CBAM software in India](https://www.thesustainabilitycloud.com/?p=30043) and [verifier guide](https://www.thesustainabilitycloud.com/blog/eu-cbam-verifiers-complete-guide-and-checklist-for-indian-exporters-2026-ready/)
- [Free Press Journal: CBAM cost reimbursement](https://www.freepressjournal.in/business/govt-may-reimburse-cbam-certification-costs-for-small-steel-exporters-under-export-scheme)
- [SetIndiaBiz: TRACE certification cost support](https://www.setindiabiz.com/news/export-certification-cost-support-msme-epm)
- [Angel One: reimbursement of EU compliance costs](https://www.angelone.in/news/market-updates/govt-to-reimburse-up-to-75-of-eu-compliance-costs-for-msme-exporters)
