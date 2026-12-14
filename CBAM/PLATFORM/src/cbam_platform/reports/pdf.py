"""Summary PDF: the one document a factory owner, an EU buyer or a verifier reads first."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..engine import reference as ref
from ..engine.calculate import SCENARIO_LABELS, SCENARIOS, CalculationResult
from ..engine.checks import Check, summary
from ..engine.model import ReportInputs

ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=16, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12, spaceBefore=8, spaceAfter=4)
BODY = ParagraphStyle("body", parent=ss["BodyText"], fontSize=9, leading=12, alignment=TA_LEFT)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#444444"))
INK = colors.HexColor("#1F2937")
ACCENT = [colors.HexColor("#9CA3AF"), colors.HexColor("#D97706"), colors.HexColor("#047857")]

TS = TableStyle([
    ("FONT", (0, 0), (-1, -1), "Helvetica", 8),
    ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5E7EB")),
    ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D1D5DB")),
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
])


def _p(text: str, style=BODY) -> Paragraph:
    return Paragraph(text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), style)


def _chart(costs: dict[str, float]) -> Drawing:
    d = Drawing(170 * mm, 38 * mm)
    ch = HorizontalBarChart()
    ch.x, ch.y, ch.width, ch.height = 62 * mm, 4 * mm, 82 * mm, 30 * mm
    ch.data = [[costs[s] for s in reversed(SCENARIOS)]]
    ch.categoryAxis.categoryNames = [SCENARIO_LABELS[s] for s in reversed(SCENARIOS)]
    ch.categoryAxis.labels.fontSize = 7.5
    ch.categoryAxis.labels.dx = -3
    ch.categoryAxis.labels.textAnchor = "end"
    ch.valueAxis.valueMin = 0
    ch.valueAxis.labels.fontSize = 7
    ch.bars[0].fillColor = INK
    ch.bars.strokeColor = None
    for i, s in enumerate(reversed(SCENARIOS)):
        ch.bars[(0, i)].fillColor = ACCENT[SCENARIOS.index(s)]
    ch.barLabelFormat = "EUR %.2f/t"
    ch.barLabels.fontSize = 7
    ch.barLabels.boxAnchor = "w"
    ch.barLabels.dx = 3
    d.add(ch)
    d.add(String(0, 36 * mm, "CBAM cost per tonne for the EU buyer", fontSize=8, fontName="Helvetica-Bold"))
    return d


def build_pdf(inputs: ReportInputs, result: CalculationResult, checks: list[Check], path: Path,
              status: str = "draft") -> None:
    inst = inputs.installation
    s = inputs.settings
    story = []
    story.append(_p(f"CBAM embedded emissions summary, {s.year}", H1))
    story.append(_p(f"{inst.name}, {', '.join(x for x in (inst.address, inst.city, inst.country) if x)}. "
                    f"Reporting period {s.period_start} to {s.period_end}. Prepared {dt.date.today().isoformat()}. "
                    f"Status: {status.upper()}."))
    cs = summary(checks)
    story.append(Spacer(1, 4))
    verdict = ("No blocking errors." if cs["error"] == 0 else f"{cs['error']} blocking error(s): fix before sending.")
    story.append(_p(f"Accuracy checks: {cs['pass']} passed, {cs['warning']} warning(s), {cs['info']} note(s). {verdict}"))

    for p_in, p in zip(inputs.processes, result.processes):
        for cn, sc in p.scenarios.items():
            story.append(_p(f"CN {cn}: {next(g.description for g in p_in.goods if g.cn_code == cn)}", H2))
            rows = [["", *[SCENARIO_LABELS[x] for x in SCENARIOS]]]
            rows.append(["Specific embedded emissions (tCO2e/t)", *[f"{sc[x].see.value:.4f}" for x in SCENARIOS]])
            rows.append(["Free allocation deduction (tCO2e/t)", *[f"{sc[x].sefa.value:.4f}" for x in SCENARIOS]])
            rows.append(["Certificates per t", *[f"{sc[x].certificates_per_t.value:.4f}" for x in SCENARIOS]])
            rows.append(["Cost per t (EUR)", *[f"{sc[x].cost_eur_per_t.value:,.2f}" for x in SCENARIOS]])
            rows.append(["Cost per t (INR)", *[f"{sc[x].cost_inr_per_t.value:,.0f}" for x in SCENARIOS]])
            rows.append(["Uses default values for", *[", ".join(sc[x].uses_defaults_for) or "nothing" for x in SCENARIOS]])
            t = Table([[_p(c, SMALL) if i == 0 or r in (0, len(rows) - 1) else c for i, c in enumerate(row)]
                       for r, row in enumerate(rows)], colWidths=[58 * mm, 38 * mm, 38 * mm, 38 * mm])
            t.setStyle(TS)
            story.append(t)
            story.append(Spacer(1, 4))
            story.append(_chart({x: sc[x].cost_eur_per_t.value for x in SCENARIOS}))
            d, a = sc["defaults"].cost_eur_per_t.value, sc["actual"].cost_eur_per_t.value
            shipped = sum(sh.tonnes for sh in inputs.shipments if sh.cn_code == cn)
            msg = (f"With the supplier's data, the EU buyer pays EUR {a:,.2f} per tonne instead of EUR {d:,.2f} with "
                   f"default values, a saving of EUR {d - a:,.2f} per tonne")
            msg += f" (EUR {(d - a) * shipped:,.0f} on the {shipped:,.0f} t shipped)." if shipped else "."
            if sc["actual"].requires_verification:
                msg += " This needs verification of: " + "; ".join(sc["actual"].requires_verification) + "."
            story.append(_p(msg))
            proj = p.projection[cn]
            yrs = [2026, 2027, 2028, 2030, 2032, 2034]
            prow = [["EUR per t, price held flat", *[str(y) for y in yrs]]]
            for x in SCENARIOS:
                prow.append([SCENARIO_LABELS[x], *[f"{proj[y][x]:,.0f}" for y in yrs]])
            t = Table(prow, colWidths=[58 * mm] + [19 * mm] * len(yrs))
            t.setStyle(TS)
            story.append(Spacer(1, 4))
            story.append(KeepTogether([_p("As free allocation phases out, the gap grows:", BODY), t]))

        story.append(_p(f"How the number was worked out: {p.name}", H2))
        rows = [["Step", "Value", "Unit", "From"]]

        def add(q, src=None):
            rows.append([_p(q.label, SMALL), f"{q.value:,.4f}" if abs(q.value) < 100 else f"{q.value:,.1f}", q.unit,
                         _p(src or q.formula or "; ".join(x.short() for x in q.sources), SMALL)])
        for f in p.fuels:
            add(f.consumed_t, f.consumed_t.formula)
            add(f.ncv)
            add(f.ef)
            add(f.emissions)
        for m in p.process_emissions:
            add(m)
        add(p.attributed_emissions)
        add(p.activity_level)
        add(p.own_specific)
        for pr in p.precursors:
            add(pr.consumed_t, pr.consumed_t.formula)
            add(pr.specific_mass)
            add(pr.default_see)
            if pr.actual_see:
                add(pr.actual_see, f"{pr.supplier}: " + ("verified" if pr.actual_verified else "NOT verified"))
        add(p.see["actual"])
        add(p.electricity_kwh_per_t, "information only; indirect emissions not counted for steel")
        t = Table(rows, colWidths=[62 * mm, 24 * mm, 18 * mm, 68 * mm], repeatRows=1)
        t.setStyle(TS)
        story.append(t)

    issues = [c for c in checks if c.severity in ("error", "warning")]
    if issues:
        story.append(_p("Checks that need attention", H2))
        rows = [["", "Check", "What to do"]]
        for c in issues:
            rows.append([c.severity.upper(), _p(c.title, SMALL), _p(c.detail, SMALL)])
        t = Table(rows, colWidths=[18 * mm, 55 * mm, 99 * mm], repeatRows=1)
        st = TableStyle(TS.getCommands())
        for i, c in enumerate(issues, start=1):
            st.add("BACKGROUND", (0, i), (0, i), colors.HexColor("#F8CBAD" if c.severity == "error" else "#FFE699"))
        t.setStyle(st)
        story.append(t)

    story.append(_p("Basis and limits", H2))
    src = ref.sources()
    story.append(_p(ref.rules()["rule_set"], SMALL))
    story.append(_p(f"Default values: {src['default_values']['legal_basis']}. Benchmarks: {src['benchmarks']['legal_basis']}. "
                    f"Certificate price used: {result.reference_price.label} = EUR {result.reference_price.value}. "
                    f"Rules checked on {ref.rules()['checked_on']}.", SMALL))
    story.append(_p("This summary is prepared by the operator with a software tool and is not a verification. Actual "
                    "embedded emissions can be used by the EU declarant only after an accredited verifier has verified "
                    "them; until then default values apply. Every number above is traced to its source document in the "
                    "accompanying workbook and evidence pack.", SMALL))

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"CBAM summary {inst.name} {s.year}", author=inst.operator or inst.name)

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#6B7280"))
        canvas.drawString(18 * mm, 9 * mm, f"{inst.name} · CBAM {s.year} · {status.upper()} · not a verification statement")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"page {doc_.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
