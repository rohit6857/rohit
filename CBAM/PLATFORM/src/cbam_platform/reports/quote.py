"""Order quote: what CBAM will cost the EU buyer on one order, before the exporter quotes.

Two PDFs from one calculation:

* ``exporter worksheet`` (internal, never sent): the buyer's CBAM bill on this order three ways, the
  lowest price the exporter can accept if the buyer asks it to absorb that bill, and the price risk.
* ``buyer statement`` (one page, sent with the quotation): the embedded emissions and estimated CBAM
  cost of the order with the factory's data versus EU default values, and suggested contract wording on
  who pays CBAM, what happens if verification fails, and who carries a change in the carbon price.

Until an accredited verifier has verified the factory's (and its billet supplier's) emissions, the
declarant may not use them, so both documents are marked ESTIMATE.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..engine.calculate import CalculationResult, ScenarioResult
from ..engine.model import ReportInputs
from .pdf import BODY, H1, H2, INK, SMALL, TS, _p

GREEN = colors.HexColor("#047857")
RED = colors.HexColor("#B91C1C")
AMBER_BG = colors.HexColor("#FEF3C7")
GREEN_BG = colors.HexColor("#D1FAE5")
GREY_BG = colors.HexColor("#F3F4F6")
TITLE = ParagraphStyle("qt", parent=H1, fontSize=15, leading=18, spaceAfter=2)
SUB = ParagraphStyle("qs", parent=BODY, fontSize=8.5, leading=11, textColor=colors.HexColor("#4B5563"))
CLAUSE = ParagraphStyle("qc", parent=BODY, fontSize=7.8, leading=10, leftIndent=4)
H2 = ParagraphStyle("qh2", parent=H2, spaceBefore=6, spaceAfter=3)
BIG = ParagraphStyle("qb", parent=BODY, fontSize=10, leading=13)


@dataclass
class QuoteInputs:
    """One order as the exporter would type it in before quoting."""

    quote_ref: str
    buyer: str
    cn_code: str
    product: str
    tonnes: float
    price_eur_per_t: float                 # price offered, excluding CBAM
    incoterm: str
    import_quarter: str                    # quarter the goods are expected to clear EU customs
    floor_eur_per_t: float                 # lowest net price the exporter will take (cost + minimum margin)
    certificate_price: float               # reference CBAM certificate price used for the estimate
    certificate_price_note: str
    sensitivity_prices: list[float] = field(default_factory=lambda: [70.0, 100.0, 120.0])
    see_ceiling: float = 0.25              # SEE the exporter is willing to guarantee in the contract
    verification_by: str = ""              # date by which verified data will be delivered
    quote_date: str = ""
    valid_until: str = ""


@dataclass
class QuoteFigures:
    """Every number both PDFs print, worked out once (and tested)."""

    q: QuoteInputs
    see: dict[str, float]
    certs_per_t: dict[str, float]
    cbam_per_t: dict[str, float]
    cbam_order: dict[str, float]
    certs_order: dict[str, float]
    buyer_total_per_t: dict[str, float]      # price + CBAM
    net_if_absorbed: dict[str, float]        # price - CBAM
    walk_away_inclusive: dict[str, float]    # floor + CBAM: lowest CBAM-inclusive price
    saving_per_t: float
    saving_order: float
    sensitivity: dict[float, dict[str, float]]
    ceiling_cbam_per_t: float                # CBAM per t if the verified SEE came out at the ceiling
    eur_inr: float
    unverified: list[str]


def figures(q: QuoteInputs, result: CalculationResult) -> QuoteFigures:
    proc = next(p for p in result.processes if q.cn_code in p.scenarios)
    sc: dict[str, ScenarioResult] = proc.scenarios[q.cn_code]
    price = q.certificate_price
    see = {k: v.see.value for k, v in sc.items()}
    certs = {k: v.certificates_per_t.value for k, v in sc.items()}
    # Re-price at the quote's reference price (the engine priced at the settings price; CBAM is linear in it).
    cbam = {k: c * price for k, c in certs.items()}
    sefa_actual = sc["actual"].sefa.value
    return QuoteFigures(
        q=q, see=see, certs_per_t=certs, cbam_per_t=cbam,
        cbam_order={k: v * q.tonnes for k, v in cbam.items()},
        certs_order={k: v * q.tonnes for k, v in certs.items()},
        buyer_total_per_t={k: q.price_eur_per_t + v for k, v in cbam.items()},
        net_if_absorbed={k: q.price_eur_per_t - v for k, v in cbam.items()},
        walk_away_inclusive={k: q.floor_eur_per_t + v for k, v in cbam.items()},
        saving_per_t=cbam["defaults"] - cbam["actual"],
        saving_order=(cbam["defaults"] - cbam["actual"]) * q.tonnes,
        sensitivity={p: {k: c * p for k, c in certs.items()} for p in sorted({*q.sensitivity_prices, price})},
        ceiling_cbam_per_t=max(0.0, q.see_ceiling - sefa_actual) * price,
        eur_inr=result.inputs.settings.eur_inr.value,
        unverified=sc["actual"].requires_verification + [
            f"{pr.name} data from {pr.supplier}" for pr in proc.precursors if pr.actual_see is not None
            and not pr.actual_verified and not any(pr.name in x for x in sc["actual"].requires_verification)],
    )


def _raw(text: str, style=BODY) -> Paragraph:
    """Paragraph with reportlab markup (<b>) kept; only for text written here, never user input."""
    return Paragraph(text, style)


def _eur(x: float, dp: int = 0) -> str:
    return f"EUR {x:,.{dp}f}"


def _table(rows, widths, style_extra=()):
    t = Table(rows, colWidths=widths)
    st = TableStyle(TS.getCommands())
    st.add("ALIGN", (1, 1), (-1, -1), "RIGHT")
    for cmd in style_extra:
        st.add(*cmd)
    t.setStyle(st)
    return t


def _banner(text: str, bg=AMBER_BG):
    t = Table([[_p(text, SMALL)]], colWidths=[174 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#D97706")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _doc(path: Path, title: str, author: str, footer_text: str) -> tuple[SimpleDocTemplate, callable]:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=title, author=author)

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 6.8)
        canvas.setFillColor(colors.HexColor("#6B7280"))
        canvas.drawString(18 * mm, 8 * mm, footer_text)
        canvas.drawRightString(A4[0] - 18 * mm, 8 * mm, f"page {doc_.page}")
        canvas.restoreState()
    return doc, footer


# --------------------------------------------------------------------------------------------- exporter

def build_exporter_worksheet(inputs: ReportInputs, f: QuoteFigures, path: Path) -> None:
    q, inst = f.q, inputs.installation
    fx = f.eur_inr
    story = [
        _p(f"Order quote worksheet: {q.quote_ref}", TITLE),
        _p(f"{inst.name} · for {q.buyer} · {q.tonnes:,.0f} t {q.product} (CN {q.cn_code}) · prepared {q.quote_date}. "
           "INTERNAL: do not send this page to the buyer.", SUB),
        Spacer(1, 5),
        _banner("ESTIMATE. Your own figures (and your billet supplier's) count for the buyer only after an accredited "
                "verifier has verified them. Until then the buyer's declarant must use EU default values (column 1)."),
        _p("1. What CBAM costs your buyer on this order", H2),
    ]
    cols = ["defaults", "own_default", "actual"]
    head = ["", "1. EU default values", "2. Your data, default billets", "3. Your data + supplier's data"]
    rows = [head,
            ["Embedded emissions (tCO2e per t)", *[f"{f.see[c]:.3f}" for c in cols]],
            ["Certificates per t", *[f"{f.certs_per_t[c]:.3f}" for c in cols]],
            [f"CBAM cost per t at EUR {q.certificate_price:.2f}", *[_eur(f.cbam_per_t[c], 2) for c in cols]],
            ["CBAM cost per t in rupees", *[f"Rs {f.cbam_per_t[c] * fx:,.0f}" for c in cols]],
            [f"CBAM cost on {q.tonnes:,.0f} t", *[_eur(f.cbam_order[c]) for c in cols]],
            ["As a share of your price", *[f"{f.cbam_per_t[c] / q.price_eur_per_t:.0%}" for c in cols]]]
    story.append(_table([[_p(c, SMALL) if (i == 0 or r == 0) else c for i, c in enumerate(row)]
                         for r, row in enumerate(rows)], [52 * mm, 40 * mm, 41 * mm, 41 * mm],
                        [("BACKGROUND", (3, 1), (3, -1), GREEN_BG), ("BACKGROUND", (2, 1), (2, -1), AMBER_BG)]))
    story.append(Spacer(1, 3))
    story.append(_raw(f"Column 2 is <b>worse</b> than plain defaults: if your billet supplier gives no verified data, "
                    f"billets are charged at the default value and your clean rolling mill does not help. Get the "
                    f"supplier's verified figure first.", SMALL))

    story.append(_p("2. Your negotiating position", H2))
    a, d = "actual", "defaults"
    rows = [["Per tonne", "With your data (3)", "If the buyer uses defaults (1)"],
            ["Your price (excluding CBAM)", _eur(q.price_eur_per_t, 2), _eur(q.price_eur_per_t, 2)],
            ["+ CBAM the buyer pays", _eur(f.cbam_per_t[a], 2), _eur(f.cbam_per_t[d], 2)],
            ["= Buyer's total cost", _eur(f.buyer_total_per_t[a], 2), _eur(f.buyer_total_per_t[d], 2)],
            ["If the buyer asks you to absorb CBAM, you net", _eur(f.net_if_absorbed[a], 2), _eur(f.net_if_absorbed[d], 2)],
            [f"Your floor (cost + minimum margin)", _eur(q.floor_eur_per_t, 2), _eur(q.floor_eur_per_t, 2)],
            ["Lowest CBAM-inclusive price you can accept", _eur(f.walk_away_inclusive[a], 2),
             _eur(f.walk_away_inclusive[d], 2)]]
    ok_a = f.net_if_absorbed[a] >= q.floor_eur_per_t
    ok_d = f.net_if_absorbed[d] >= q.floor_eur_per_t
    story.append(_table([[_p(c, SMALL) if i == 0 else c for i, c in enumerate(row)] for row in rows],
                        [80 * mm, 47 * mm, 47 * mm],
                        [("FONT", (0, 3), (-1, 3), "Helvetica-Bold", 8), ("FONT", (0, 6), (-1, 6), "Helvetica-Bold", 8),
                         ("TEXTCOLOR", (1, 4), (1, 4), GREEN if ok_a else RED),
                         ("TEXTCOLOR", (2, 4), (2, 4), GREEN if ok_d else RED),
                         ("BACKGROUND", (0, 6), (-1, 6), GREY_BG)]))
    story.append(Spacer(1, 3))
    story.append(_p(
        f"What to say: \"With our data your CBAM cost on this order is about {_eur(f.cbam_order[a])}, not "
        f"{_eur(f.cbam_order[d])}. That saves you {_eur(f.saving_per_t, 0)} per tonne "
        f"({_eur(f.saving_order)} on {q.tonnes:,.0f} t).\" "
        f"{'You can absorb CBAM if asked: you still net ' + _eur(f.net_if_absorbed[a], 2) + '/t, above your floor.' if ok_a else 'Do not absorb CBAM at this price.'} "
        f"{'' if ok_d else 'On default values you could not: absorbing ' + _eur(f.cbam_per_t[d], 0) + '/t would leave you ' + _eur(q.floor_eur_per_t - f.net_if_absorbed[d], 0) + '/t below your floor.'}",
        BODY))
    story.append(Spacer(1, 2))
    story.append(_p(
        f"Your data is worth {_eur(f.saving_per_t, 0)} per tonne to the buyer. Even with a premium of EUR 20/t, the "
        f"buyer is {_eur(f.saving_per_t - 20, 0)}/t better off than buying at {_eur(q.price_eur_per_t)}/t from a "
        f"supplier on default values. A small premium, a firmer order or faster payment is a fair ask.", BODY))

    story.append(_p("3. If the carbon price moves", H2))
    prices = sorted(f.sensitivity)
    rows = [["Certificate price (EUR per tCO2e)", *[f"{p:,.2f}" if p == q.certificate_price else f"{p:,.0f}" for p in prices]],
            ["CBAM on the order, EU defaults", *[_eur(f.sensitivity[p][d] * q.tonnes) for p in prices]],
            ["CBAM on the order, your data", *[_eur(f.sensitivity[p][a] * q.tonnes) for p in prices]]]
    w = (174 - 56) / len(prices)
    story.append(_table([[_p(c, SMALL) if i == 0 else c for i, c in enumerate(row)] for row in rows],
                        [56 * mm] + [w * mm] * len(prices)))
    story.append(Spacer(1, 3))
    story.append(_p(f"Reference price: {q.certificate_price_note} With your data a price swing barely matters; on "
                    f"defaults every EUR 10 rise adds {_eur(f.certs_order[d] * 10)} to the order. That is why the "
                    f"buyer statement suggests a clause on who carries a change.", SMALL))

    story.append(_p("4. Before you send the quotation", H2))
    steps = [
        "Ask your billet supplier for its verified emissions communication (its embedded emissions per tonne of billet). "
        "Without it you are in column 2.",
        "Book an accredited verifier for your own 2026 data, and tell the buyer the date you will deliver the verified "
        f"communication (the statement says {q.verification_by}).",
        f"Only guarantee an embedded-emissions ceiling you are sure of. The statement offers {q.see_ceiling:.2f} tCO2e/t: "
        f"at that level CBAM would still only be {_eur(f.ceiling_cbam_per_t, 2)}/t.",
        "Send the one-page buyer statement with your quotation, and have a lawyer check the clause wording.",
    ]
    for i, s in enumerate(steps, 1):
        story.append(_p(f"{i}. {s}", BODY))
    story.append(Spacer(1, 2))
    story.append(_p("Figures from the CBAM engine on your 2026 bills and registers (same method as your emissions "
                    "report). Imports in " + q.import_quarter[:4] + " use the " + q.import_quarter[:4] +
                    " CBAM factor and default-value mark-up. Rupee figures at Rs " + f"{fx:,.0f}" +
                    " per euro (illustrative; use the day's rate).", SMALL))
    doc, footer = _doc(Path(path), f"Order quote worksheet {q.quote_ref}", inst.name,
                       f"{inst.name} · {q.quote_ref} · INTERNAL worksheet · ESTIMATE, not a verification")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


# --------------------------------------------------------------------------------------------- buyer

def build_buyer_statement(inputs: ReportInputs, f: QuoteFigures, path: Path) -> None:
    q, inst = f.q, inputs.installation
    a, d = "actual", "defaults"
    story = [
        _p("CBAM cost statement", TITLE),
        _p(f"Attachment to quotation {q.quote_ref} · from {inst.name}, {inst.city}, {inst.country} · to {q.buyer} · "
           f"{q.quote_date}, valid until {q.valid_until}", SUB),
        Spacer(1, 4),
        _banner(f"ESTIMATE pending verification. The embedded emissions below come from our 2026 production records "
                f"and our billet supplier's data. We will deliver the communication verified by an accredited verifier "
                f"by {q.verification_by}. Until then your declarant must use EU default values."),
        Spacer(1, 5),
    ]
    rows = [["Product", "CN code", "Quantity", "Price, excl. CBAM", "Expected import"],
            [q.product, q.cn_code, f"{q.tonnes:,.0f} t", f"{_eur(q.price_eur_per_t, 2)}/t {q.incoterm}", q.import_quarter]]
    story.append(_table([[_p(c, SMALL) for c in row] for row in rows], [56 * mm, 22 * mm, 22 * mm, 42 * mm, 32 * mm]))
    story.append(_p("Your CBAM cost on this order", H2))
    rows = [["", "Our data (estimate)", "EU default values"],
            ["Embedded emissions, tCO2e per tonne", f"{f.see[a]:.3f}", f"{f.see[d]:.3f}"],
            ["CBAM certificates to surrender", f"{f.certs_order[a]:,.0f}", f"{f.certs_order[d]:,.0f}"],
            [f"CBAM cost at EUR {q.certificate_price:.2f} per certificate", _eur(f.cbam_order[a]), _eur(f.cbam_order[d])],
            ["CBAM cost per tonne", _eur(f.cbam_per_t[a], 2), _eur(f.cbam_per_t[d], 2)],
            ["Your total per tonne (price + CBAM)", _eur(f.buyer_total_per_t[a], 2), _eur(f.buyer_total_per_t[d], 2)]]
    story.append(_table([[_p(c, SMALL) if i == 0 else c for i, c in enumerate(row)] for row in rows],
                        [84 * mm, 45 * mm, 45 * mm],
                        [("BACKGROUND", (1, 1), (1, -1), GREEN_BG), ("FONT", (0, 5), (-1, 5), "Helvetica-Bold", 8)]))
    story.append(Spacer(1, 5))
    story.append(_raw(f"<b>With our verified data you save about {_eur(f.saving_order)} on this order "
                    f"({_eur(f.saving_per_t, 0)} per tonne).</b> Our billets come from a scrap-based induction furnace, "
                    f"so our rebar carries about {f.see[a]:.2f} tCO2e per tonne, against the {f.see[d]:.2f} that the "
                    f"EU default value assumes for India.", BIG))
    story.append(Spacer(1, 2))
    story.append(_p(f"Method: Reg. (EU) 2023/956 and Impl. Reg. 2025/2547; default values Impl. Reg. 2025/2621 "
                    f"(as corrected by 2026/1740) with the {q.import_quarter[:4]} mark-up; free allocation adjustment "
                    f"Impl. Reg. 2025/2620 with the {q.import_quarter[:4]} CBAM factor. Certificate price: "
                    f"{q.certificate_price_note} Your actual cost depends on the price when you surrender.", SMALL))

    story.append(_p("Suggested contract wording", H2))
    clauses = [
        ("1. Who pays CBAM.", f"The Price excludes CBAM. The Buyer, as authorised CBAM declarant, surrenders the CBAM "
         f"certificates for the Goods. The Seller shall deliver, by {q.verification_by}, an emissions communication for "
         f"the Goods verified by an accredited verifier, in the Commission's template, with the information the Buyer "
         f"needs for its CBAM declaration."),
        ("2. Emissions guarantee.", f"The Seller warrants that the verified specific embedded emissions of the Goods shall "
         f"not exceed {q.see_ceiling:.2f} tCO2e per tonne. If they do, or if the verified communication is not delivered "
         f"by that date and the Buyer must declare default values, the Seller shall credit the Buyer the extra CBAM cost "
         f"over the cost at {q.see_ceiling:.2f} tCO2e per tonne, up to [10]% of the Price of the Goods."),
        ("3. Carbon price changes.", f"Option A (Price excludes CBAM): the Buyer carries any change in the CBAM certificate "
         f"price. Option B (CBAM-inclusive price): the Price includes CBAM at a reference certificate price of "
         f"EUR {q.certificate_price:.2f}; if the price applicable to the import differs by more than EUR [10], the "
         f"difference in CBAM cost on the Goods is shared [50/50] and settled by credit or debit note within 30 days of "
         f"the CBAM declaration."),
    ]
    for head, text in clauses:
        story.append(_raw(f"<b>{head}</b> {text}", CLAUSE))
        story.append(Spacer(1, 2))
    story.append(_p("Suggested wording only, not legal advice: both parties should have it reviewed. Square brackets are "
                    "values to agree.", SMALL))

    doc, footer = _doc(Path(path), f"CBAM cost statement {q.quote_ref}", inst.name,
                       f"{inst.name} · CBAM cost statement for {q.quote_ref} · ESTIMATE pending verification · "
                       f"not a verification statement")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


# --------------------------------------------------------------------------------------------- sample

def sample_quote(example_workbook: Path, today: dt.date | None = None) -> tuple[ReportInputs, QuoteInputs, CalculationResult]:
    """The sample shown to exporters: the worked-example mill quoting 500 t of TMT to a German buyer for Q1 2027."""
    from ..demo import reroller_inputs
    from ..engine.calculate import calculate

    today = today or dt.date(2026, 12, 29)
    inputs = reroller_inputs(example_workbook)
    inputs.settings.year = 2027                         # goods clear EU customs in 2027: 2027 factor and mark-up
    inputs.shipments = []
    sup = inputs.processes[0].precursors[0].supplier
    sup.verified, sup.verifier_name, sup.verification_statement_ref = False, "", ""   # not verified yet: estimate
    q = QuoteInputs(
        quote_ref="Q-2027-014", buyer="Example Bau GmbH (fictional), Hamburg", cn_code="72142000",
        product="TMT rebar Fe 500D, 8-32 mm", tonnes=500, price_eur_per_t=560.0, incoterm="FOB Mundra",
        import_quarter="2027-Q1", floor_eur_per_t=520.0, certificate_price=82.32,
        certificate_price_note="EUR 82.32, the Q3 2026 CBAM certificate price (Commission). The Q4 2026 price is due "
                               "on 4 January 2027; 2027 imports are priced at the weekly average of EU ETS auctions.",
        see_ceiling=0.25, verification_by="31 March 2027",
        quote_date=today.strftime("%d %b %Y"), valid_until=(today + dt.timedelta(days=14)).strftime("%d %b %Y"))
    return inputs, q, calculate(inputs)


def build_sample(example_workbook: Path, out: Path) -> tuple[Path, Path, QuoteFigures]:
    inputs, q, result = sample_quote(example_workbook)
    f = figures(q, result)
    out = Path(out)
    w = out / "sample_quote_exporter_worksheet.pdf"
    b = out / "sample_quote_buyer_statement.pdf"
    build_exporter_worksheet(inputs, f, w)
    build_buyer_statement(inputs, f, b)
    return w, b, f
