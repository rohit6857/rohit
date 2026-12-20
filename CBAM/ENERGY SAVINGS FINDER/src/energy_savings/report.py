"""The report the owner reads: one page of findings, then how every number was worked out.

Markdown (for WhatsApp text and review), PDF (to send) and JSON (for the dashboard and tests).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

from .findings import Finding, inr, lakh
from .scan import ScanResult

KIND_LABEL = {
    "exact": "Exact from your bills",
    "estimate": "Estimate",
    "flag": "Needs a check",
    "info": "Nothing to save",
}


def _money(f: Finding) -> str:
    if f.kind == "info" or f.annual_high_inr < 1:
        return "–"
    if abs(f.annual_high_inr - f.annual_low_inr) < 1:
        return lakh(f.annual_inr)
    if f.annual_low_inr < 1:
        return f"up to {lakh(f.annual_high_inr)}"
    return f"{lakh(f.annual_low_inr)}–{lakh(f.annual_high_inr)}"


def _cost(f: Finding) -> str:
    if f.capex_inr is None:
        return ""
    lo, hi = f.capex_inr
    if hi == 0:
        return "no cost"
    return f"{lakh(lo)}–{lakh(hi)}"


def _payback(f: Finding) -> str:
    if not f.payback_months:
        return ""
    lo, hi = f.payback_months
    return f"{lo:g}–{hi:g} months"


def to_markdown(r: ScanResult) -> str:
    L = []
    L.append(f"# Electricity bill scan: {r.site.name}")
    for c in r.connections:
        L.append(f"Connection {c.consumer_number or '?'}: {c.bills} bills, {c.first} to {c.last} ({c.days} days)"
                 + (f", about {lakh(c.annual_bill_inr)} a year in charges before taxes" if c.annual_bill_inr else ""))
    L.append("")
    head = f"**You can save about {lakh(r.headline_inr)} a year**"
    if r.headline_with_taxes_inr:
        head += f" ({lakh(r.headline_with_taxes_inr)} including electricity duty and taxes)"
    L.append(head + " with the tariff fixes and avoidable charges below.")
    if r.flagged_high_inr > 0:
        L.append(f"A further {lakh(r.flagged_low_inr)}–{lakh(r.flagged_high_inr)} a year is flagged for a check "
                 "(billing questions and usage that needs a site visit).")
    if r.needs_review:
        L.append("")
        L.append("> **Check before sending:** some figures need a person to look at the bill first "
                 "(see 'Before sending' at the end).")
    L.append("")

    main = [f for f in r.findings if f.kind in ("exact", "estimate") and f.group == "tariff"
            or (f.group == "billing" and f.kind == "exact")]
    if main:
        L.append("## Savings")
        L.append("")
        L.append("| Saving | Per year | How sure | Fix | Cost | Payback |")
        L.append("|---|---|---|---|---|---|")
        for f in main:
            L.append(f"| {f.title} | {_money(f)} | {KIND_LABEL[f.kind]} | {f.fix} | {_cost(f)} | {_payback(f)} |")
        L.append("")
        if len(r.connections) == 1 and r.connections[0].combined_steps:
            L.append("The tariff fixes interact (a lower contract demand changes what power factor saves on demand "
                     "charges), so the total is worked out on one recalculated bill with all of them applied, "
                     "not by adding the rows:")
            for s in r.connections[0].combined_steps:
                L.append(f"- {s}")
            L.append("")

    billing = [f for f in r.findings if f.group == "billing" and f.kind in ("flag", "estimate")]
    if billing:
        L.append("## Questions for PSPCL")
        L.append("")
        for f in billing:
            L.append(f"- **{f.title}** ({_money(f)}): {f.summary} {f.fix}")
        L.append("")
    usage = [f for f in r.findings if f.group == "usage" and f.kind != "info"]
    if usage:
        L.append("## Worth a site visit")
        L.append("")
        for f in usage:
            L.append(f"- **{f.title}** ({_money(f)}): {f.summary} {f.fix}")
        L.append("")
    info = [f for f in r.findings if f.kind == "info"]
    if info:
        L.append("## Checked, nothing to save")
        L.append("")
        for f in info:
            L.append(f"- **{f.title}**: {f.summary}")
        L.append("")

    L.append("## How each number was worked out")
    L.append("")
    for f in r.findings:
        if not f.steps and not f.evidence:
            continue
        L.append(f"### {f.title}" + (f" ({_money(f)}, {KIND_LABEL[f.kind].lower()})" if f.kind != "info" else ""))
        for s in f.steps:
            L.append(f"- {s}")
        if f.assumptions:
            L.append("")
            L.append("Assumptions:")
            for a in f.assumptions:
                L.append(f"- {a}")
        if f.evidence:
            L.append("")
            L.append("<details><summary>Bill values used</summary>")
            L.append("")
            for e in f.evidence:
                L.append(f"- {e}")
            L.append("")
            L.append("</details>")
        L.append("")

    review = [(f, x) for f in r.findings if f.needs_review for x in f.review_reasons]
    if review or r.unverified_tariff_values or r.duplicates_dropped:
        L.append("## Before sending")
        L.append("")
        for f, x in review:
            L.append(f"- {f.title}: {x}")
        if r.unverified_tariff_values:
            L.append("- Tariff values carried over from last year and not yet confirmed: "
                     + ", ".join(r.unverified_tariff_values) + ".")
        for d in r.duplicates_dropped:
            L.append(f"- Duplicate bill ignored: {d}")
        L.append("")
    L.append("---")
    L.append("Figures are charges before electricity duty and taxes unless stated. Tariff: PSPCL schedule for the "
             "bill's financial year (PSERC tariff order). Exact means worked out from the bill and the published "
             "tariff, with the tariff shown to reproduce the bills; estimates and checks say what they assume.")
    return "\n".join(L) + "\n"


def to_json(r: ScanResult) -> str:
    return r.model_dump_json(indent=2)


# --------------------------------------------------------------------------- PDF


def _pdf_text(s: str) -> str:
    """Helvetica has no rupee sign or some arrows; keep the PDF readable everywhere."""
    s = s.replace("₹", "Rs ").replace("→", "->").replace("−", "-").replace("≤", "<=").replace("≈", "~")
    s = s.replace("–", "-").replace("×", "x").replace("÷", "/").replace("φ", "phi")
    return escape(s)


def to_pdf(r: ScanResult, path: str | Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ss = getSampleStyleSheet()
    H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=16, spaceAfter=4)
    H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12, spaceBefore=8, spaceAfter=4)
    H3 = ParagraphStyle("h3", parent=ss["Heading3"], fontSize=10, spaceBefore=6, spaceAfter=2)
    BODY = ParagraphStyle("body", parent=ss["BodyText"], fontSize=9, leading=12)
    BIG = ParagraphStyle("big", parent=BODY, fontSize=14, leading=18, textColor=colors.HexColor("#047857"))
    SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#444444"))
    P = lambda t, st=BODY: Paragraph(_pdf_text(t), st)  # noqa: E731

    path = Path(path)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title=f"Electricity bill scan: {r.site.name}")
    s = [P(f"Electricity bill scan: {r.site.name}", H1)]
    for c in r.connections:
        s.append(P(f"Connection {c.consumer_number or '?'}: {c.bills} bills, {c.first} to {c.last}", SMALL))
    s.append(Spacer(1, 6))
    head = f"You can save about {lakh(r.headline_inr)} a year"
    if r.headline_with_taxes_inr:
        head += f" ({lakh(r.headline_with_taxes_inr)} with duty and taxes)"
    s.append(P(head, BIG))
    if r.flagged_high_inr > 0:
        s.append(P(f"A further {lakh(r.flagged_low_inr)}-{lakh(r.flagged_high_inr)} a year is flagged for a check."))
    if r.needs_review:
        s.append(P("Draft: some figures need a check before this report is sent.", SMALL))
    s.append(Spacer(1, 6))

    main = [f for f in r.findings if (f.group == "tariff" and f.kind in ("exact", "estimate"))
            or (f.group == "billing" and f.kind == "exact")]
    if main:
        rows = [[P("Saving", SMALL), P("Per year", SMALL), P("How sure", SMALL), P("Fix", SMALL),
                 P("Cost / payback", SMALL)]]
        for f in main:
            rows.append([P(f.title), P(_money(f)), P(KIND_LABEL[f.kind], SMALL), P(f.fix, SMALL),
                         P(" ".join(x for x in (_cost(f), _payback(f)) if x), SMALL)])
        t = Table(rows, colWidths=[32 * mm, 24 * mm, 22 * mm, 75 * mm, 27 * mm], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5E7EB")),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D1D5DB")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        s.append(t)
    for title, items in (("Questions for PSPCL", [f for f in r.findings if f.group == "billing"
                                                  and f.kind in ("flag", "estimate")]),
                         ("Worth a site visit", [f for f in r.findings if f.group == "usage" and f.kind != "info"]),
                         ("Checked, nothing to save", [f for f in r.findings if f.kind == "info"])):
        if items:
            s.append(P(title, H2))
            for f in items:
                money = "" if f.kind == "info" else f" ({_money(f)})"
                s.append(Paragraph(f"<b>{_pdf_text(f.title)}</b>{_pdf_text(money)}: {_pdf_text(f.summary)}", BODY))
    s.append(PageBreak())
    s.append(P("How each number was worked out", H2))
    for f in r.findings:
        if not f.steps:
            continue
        s.append(P(f.title, H3))
        for st in f.steps:
            s.append(P("• " + st, SMALL))
        for a in f.assumptions:
            s.append(P("Assumes: " + a, SMALL))
    review = [(f, x) for f in r.findings if f.needs_review for x in f.review_reasons]
    if review or r.unverified_tariff_values:
        s.append(P("Before sending", H2))
        for f, x in review:
            s.append(P(f"• {f.title}: {x}", SMALL))
        if r.unverified_tariff_values:
            s.append(P("• Tariff values not yet confirmed for this year: " + ", ".join(r.unverified_tariff_values), SMALL))
    s.append(Spacer(1, 8))
    s.append(P("Figures are charges before electricity duty and taxes unless stated. Tariff: PSPCL schedule for the "
               "bill's financial year.", SMALL))
    doc.build(s)
    return path


def write_all(r: ScanResult, out_dir: str | Path, stem: str = "energy_scan") -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {"markdown": out / f"{stem}.md", "json": out / f"{stem}.json", "pdf": out / f"{stem}.pdf"}
    paths["markdown"].write_text(to_markdown(r), encoding="utf-8")
    paths["json"].write_text(to_json(r), encoding="utf-8")
    to_pdf(r, paths["pdf"])
    return paths
