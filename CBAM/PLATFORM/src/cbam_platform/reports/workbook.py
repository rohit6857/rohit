"""The communication workbook (Excel) for the EU buyer and the verifier.

Sheets:

    0_ReadMe               what this file is, status of the checks, how to read it
    1_Communication        the operator's summary for the EU declarant, one block per CN code
    2_Calculation          the whole calculation as live Excel formulas (click any cell to see how)
    3_Activity_data        every input line with the document, page, cell and quote it came from
    4_Savings              the three scenarios side by side and the cost path to 2034
    5_Checks               every accuracy check with its result
    6_Trace                every number (inputs and results) with its formula and sources
    7_Template_map         where each value goes in the Commission's communication template

The formulas in 2_Calculation are a second, independent implementation of the method: the test-suite
recalculates the file in LibreOffice and compares every result with the Python engine.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..engine import reference as ref
from ..engine.calculate import SCENARIO_LABELS, SCENARIOS, CalculationResult
from ..engine.checks import Check, summary
from ..engine.model import FuelStream, ReportInputs, Value
from ..engine.trace import Q

BOLD = Font(bold=True)
H1 = Font(bold=True, size=14)
BLUE = Font(color="1F4E79")
GREEN = Font(color="006100")
FILL_INPUT = PatternFill("solid", fgColor="FFF2CC")
FILL_RESULT = PatternFill("solid", fgColor="E2EFDA")
FILL_HEAD = PatternFill("solid", fgColor="D9E1F2")
WRAP = Alignment(wrap_text=True, vertical="top")

_MASS = {"t": 1.0, "mt": 1.0, "tonne": 1.0, "tonnes": 1.0, "kg": 0.001, "kgs": 0.001, "qtl": 0.1}


def _head(ws, row: int, values: list[str], widths: Optional[list[int]] = None) -> None:
    for i, v in enumerate(values, start=1):
        c = ws.cell(row=row, column=i, value=v)
        c.font = BOLD
        c.fill = FILL_HEAD
        c.alignment = WRAP
    if widths:
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w


def _src(v: Value) -> tuple[str, str, str, str]:
    if not v.evidence:
        return ("(typed in)" if v.basis == "user" else v.basis, "", "", "")
    e = v.evidence[0]
    return (e.title, str(e.page or ""), e.cell or "", e.quote or "")


class _Activity:
    """Writes 3_Activity_data and remembers where each input landed."""

    def __init__(self, ws):
        self.ws = ws
        self.row = 4
        ws["A1"] = "Activity data: every input line and the document it was read from"
        ws["A1"].font = H1
        ws["A2"] = ("Column C is the number as printed; column E converts it to the unit the calculation uses "
                    "(formula). Columns G-J say where it was read.")
        _head(ws, 3, ["Item", "Period", "As printed", "Unit printed", "In calc unit", "Calc unit", "Source document",
                      "Page", "Cell / field", "Quote", "Basis"], [34, 10, 14, 12, 14, 10, 40, 6, 22, 30, 10])

    def add(self, item: str, v: Value, factor_formula: str = "1", calc_unit: str = "t") -> str:
        r = self.row
        ws = self.ws
        doc, page, cell, quote = _src(v)
        ws.cell(r, 1, item)
        ws.cell(r, 2, v.period or "")
        c = ws.cell(r, 3, v.value)
        c.font = BLUE
        c.fill = FILL_INPUT
        ws.cell(r, 4, v.unit)
        ws.cell(r, 5, f"=C{r}*{factor_formula}" if factor_formula != "1" else f"=C{r}")
        ws.cell(r, 6, calc_unit)
        ws.cell(r, 7, doc)
        ws.cell(r, 8, page)
        ws.cell(r, 9, cell)
        ws.cell(r, 10, quote)
        ws.cell(r, 11, v.basis)
        self.row += 1
        return f"'3_Activity_data'!E{r}"

    def add_many(self, item: str, vals: list[Value], factor=lambda v: "1", calc_unit: str = "t") -> str:
        if not vals:
            return "0"
        first = self.row
        for v in vals:
            self.add(item, v, factor(v), calc_unit)
        return f"SUM('3_Activity_data'!E{first}:E{self.row - 1})"

    def blank(self) -> None:
        self.row += 1


def _mass_factor(density_cell: Optional[str]):
    def f(v: Value) -> str:
        u = v.unit.strip().lower()
        if u in _MASS:
            return repr(_MASS[u]) if _MASS[u] != 1.0 else "1"
        if u in ("kl", "sm3", "scm", "nm3", "m3"):
            return density_cell or "0"
        if u in ("l", "ltr", "litre"):
            return f"{density_cell}/1000"
        raise ValueError(f"unit {v.unit}")
    return f


class _Calc:
    """Writes 2_Calculation row by row; each row is label | value or formula | unit | how."""

    def __init__(self, ws):
        self.ws = ws
        self.row = 4
        ws["A1"] = "The calculation, as live formulas"
        ws["A1"].font = H1
        ws["A2"] = ("Blue on yellow = input (from 3_Activity_data or a published table). Green = result. "
                    "Change an input and every result below updates.")
        _head(ws, 3, ["#", "Item", "Value", "Unit", "How / source"], [7, 58, 16, 14, 80])
        self.n = 0

    def section(self, title: str) -> None:
        self.row += 1
        c = self.ws.cell(self.row, 1, title)
        c.font = BOLD
        self.row += 1

    def put(self, label: str, value, unit: str, how: str = "", kind: str = "calc", key: Optional[str] = None) -> str:
        self.n += 1
        r = self.row
        ws = self.ws
        ws.cell(r, 1, key or f"L{self.n}")
        ws.cell(r, 2, label)
        c = ws.cell(r, 3, value)
        if kind == "input":
            c.font = BLUE
            c.fill = FILL_INPUT
        elif kind == "result":
            c.font = Font(bold=True, color="006100")
            c.fill = FILL_RESULT
        else:
            c.font = GREEN
        c.number_format = "#,##0.000000" if isinstance(value, float) and abs(value) < 10 else "#,##0.000"
        ws.cell(r, 4, unit)
        ws.cell(r, 5, how).alignment = WRAP
        self.row += 1
        return f"$C${r}"


def _published(calc: _Calc, q: Q) -> str:
    src = "; ".join(s.short() for s in q.sources) if q.sources else (q.note or "")
    return calc.put(q.label, q.value, q.unit, src, kind="input")


def build_workbook(inputs: ReportInputs, result: CalculationResult, checks: list[Check], path: Path,
                   status: str = "draft") -> dict[str, str]:
    """Write the workbook; return a map from result keys to cells in 2_Calculation (used by the tests)."""
    wb = Workbook()
    readme = wb.active
    readme.title = "0_ReadMe"
    comm = wb.create_sheet("1_Communication")
    calc_ws = wb.create_sheet("2_Calculation")
    act_ws = wb.create_sheet("3_Activity_data")
    sav_ws = wb.create_sheet("4_Savings")
    chk_ws = wb.create_sheet("5_Checks")
    trace_ws = wb.create_sheet("6_Trace")
    map_ws = wb.create_sheet("7_Template_map")

    act = _Activity(act_ws)
    calc = _Calc(calc_ws)
    cells: dict[str, str] = {}
    s = inputs.settings

    calc.section("General")
    price = calc.put(result.reference_price.label, result.reference_price.value, "EUR/tCO2e",
                     "; ".join(x.short() for x in result.reference_price.sources), "input", "price")
    fx = calc.put("EUR to INR", s.eur_inr.value, "INR/EUR", s.eur_inr.note or "", "input", "fx")
    cpp = calc.put("Carbon price effectively paid (Art. 9)", s.carbon_price_paid_eur_per_t.value, "EUR/tCO2e",
                   s.carbon_price_paid_eur_per_t.note or "Reg. 2023/956 Art. 9", "input", "carbon_price_paid")
    cf = _published(calc, ref.year_value("cbam_factor", s.year))
    cscf = _published(calc, ref.year_value("cscf", s.year))
    mk = _published(calc, ref.year_value("default_markup", s.year))
    sw = calc.put("Apply mark-up to precursor defaults (1 = yes)", 1 if s.markup_on_precursor_defaults else 0, "switch",
                  "Assumption: reading of 2025/2621 and Guidance No. 3. Verify.", "input", "markup_switch")

    for pi, (p_in, p) in enumerate(zip(inputs.processes, result.processes)):
        pre = f"P{pi + 1}"
        calc.section(f"Production process {pi + 1}: {p.name}")
        emission_cells = []
        for fi, (f_in, f) in enumerate(zip(p_in.fuels, p.fuels)):
            fname = f.name
            dens_cell = None
            if any(x.unit.lower() not in _MASS for x in f_in.purchases + [y for y in (f_in.opening_stock, f_in.closing_stock) if y]):
                dq = (f_in.density_t_per_unit.value if f_in.density_t_per_unit else
                      ref.fuel(f_in.fuel_type).get("density_t_per_kl") or ref.fuel(f_in.fuel_type).get("density_t_per_sm3"))
                dens_cell = calc.put(f"{fname} density", dq, "t per unit", "invoice / typical value (assumption)", "input")
            fac = _mass_factor(dens_cell)
            rec = act.add_many(f"{fname} received", f_in.purchases, fac)
            op = act.add(f"{fname} opening stock", f_in.opening_stock, fac(f_in.opening_stock)) if f_in.opening_stock else "0"
            cl = act.add(f"{fname} closing stock", f_in.closing_stock, fac(f_in.closing_stock)) if f_in.closing_stock else "0"
            ad = calc.put(f"{fname} consumed (AD)", f"={op}+{rec}-{cl}", "t", "opening + received - closing (3_Activity_data)",
                          key=f"{pre}.fuel{fi + 1}.ad")
            if f_in.ncv_lab:
                conv = lambda v: "0.0041868" if v.unit.lower() == "kcal/kg" else "1"  # noqa: E731
                first = act.row
                for x in f_in.ncv_lab:
                    act.add(f"{fname} NCV lab report", x, conv(x), "GJ/t")
                ncv = calc.put(f"{fname} NCV (mean of lab reports)", f"=AVERAGE('3_Activity_data'!E{first}:E{act.row - 1})",
                               "GJ/t", "kcal/kg x 0.0041868 = GJ/t", key=f"{pre}.fuel{fi + 1}.ncv")
            else:
                ncv = _published(calc, f.ncv)
            ef = _published(calc, f.ef) if f.ef.basis == "published" else calc.put(f.ef.label, f.ef.value, f.ef.unit, "lab", "input")
            ox = _published(calc, f.oxf) if f.oxf.basis == "published" else calc.put(f.oxf.label, f.oxf.value, "fraction", "", "input")
            em = calc.put(f"{fname} emissions", f"={ad}*{ncv}/1000*{ef}*{ox}", "tCO2",
                          "AD x NCV / 1000 x EF x OxF" + ("" if f.inside_boundary else " (OUTSIDE boundary, not counted)"),
                          key=f"{pre}.fuel{fi + 1}.em")
            if f.inside_boundary:
                emission_cells.append(em)
            act.blank()
        for mi_, m in enumerate(p_in.process_materials):
            rec = act.add_many(f"{m.name} received", m.purchases, _mass_factor(None))
            op = act.add(f"{m.name} opening stock", m.opening_stock) if m.opening_stock else "0"
            cl = act.add(f"{m.name} closing stock", m.closing_stock) if m.closing_stock else "0"
            mass = calc.put(f"{m.name} consumed", f"={op}+{rec}-{cl}", "t", "opening + received - closing")
            cfr = calc.put(f"{m.name} carbon fraction", m.carbon_fraction.value, "fraction", _src(m.carbon_fraction)[0], "input")
            em = calc.put(f"{m.name} process emissions", f"={mass}*{cfr}*44/12", "tCO2", "mass x C x 44/12",
                          key=f"{pre}.mat{mi_ + 1}.em")
            emission_cells.append(em)
            act.blank()
        direm = calc.put("Direct emissions (DirEm)", "=" + ("+".join(emission_cells) or "0"), "tCO2",
                         "sum of source streams inside the boundary", key=f"{pre}.direm")
        z = lambda x: x.value if x else 0.0  # noqa: E731
        hi = calc.put("+ Imported measurable heat", z(p_in.imported_heat_tco2), "tCO2", "", "input")
        he = calc.put("- Exported measurable heat", z(p_in.exported_heat_tco2), "tCO2", "", "input")
        op_ = calc.put("- Emissions of on-site electricity production", z(p_in.onsite_power_tco2), "tCO2", "", "input")
        attr = calc.put("Attributed emissions (AttrEm)", f"=MAX(0,{direm}+{hi}-{he}-{op_})", "tCO2",
                        "Guidance No. 3 eq. 55", "result", key=f"{pre}.attr")
        good_cells = {}
        for g in p_in.goods:
            rng = act.add_many(f"Output CN {g.cn_code} ({g.description})", g.production, _mass_factor(None))
            good_cells[g.cn_code] = calc.put(f"Output of CN {g.cn_code}", f"={rng}", "t", "production register",
                                             key=f"{pre}.al.{g.cn_code}")
            act.blank()
        al = calc.put("Activity level (AL)", "=" + "+".join(good_cells.values()), "t", "good output, end-cuts excluded",
                      "result", key=f"{pre}.al")
        ae = calc.put("Own specific attributed emissions (ae)", f"={attr}/{al}", "tCO2/t", "AttrEm / AL (eq. 63)", "result",
                      key=f"{pre}.ae")
        erng = act.add_many("Electricity (bills)", p_in.electricity, lambda v: "1", "MWh") if p_in.electricity else "0"
        kwh = calc.put("Electricity per t (information only)", f"=({erng})*1000/{al}", "kWh/t",
                       "Indirect emissions are not counted for iron and steel", key=f"{pre}.kwh")
        act.blank()

        prec_cells = []
        for k, (pr_in, pr) in enumerate(zip(p_in.precursors, p.precursors)):
            calc.section(f"Precursor {k + 1}: {pr.name} (CN {pr.cn_code})")
            rec = act.add_many(f"{pr.name} received", pr_in.purchases, _mass_factor(None))
            op = act.add(f"{pr.name} opening stock", pr_in.opening_stock) if pr_in.opening_stock else "0"
            cl = act.add(f"{pr.name} closing stock", pr_in.closing_stock) if pr_in.closing_stock else "0"
            act.blank()
            M = calc.put(f"{pr.name} consumed (M_i)", f"={op}+{rec}-{cl}", "t", "opening + received - closing",
                         key=f"{pre}.prec{k + 1}.M")
            m = calc.put(f"Specific mass m_i", f"={M}/{al}", "t/t", "M_i / AL (eq. 61)", key=f"{pre}.prec{k + 1}.m")
            d = _published(calc, pr.default_see)
            du = calc.put(f"{pr.name} SEE at default, with mark-up if switched on", f"={d}*(1+{mk}*{sw})", "tCO2e/t",
                          "default x (1 + mark-up x switch)", key=f"{pre}.prec{k + 1}.default_used")
            if pr.actual_see is not None:
                a = calc.put(pr.actual_see.label, pr.actual_see.value, "tCO2e/t",
                             ("verified" if pr.actual_verified else "NOT VERIFIED") + " supplier communication", "input")
            else:
                a = calc.put(f"{pr.name} SEE from supplier", "", "tCO2e/t", "none received: default used", "input")
            bmd = _published(calc, pr.bm_default)
            bma = _published(calc, pr.bm_actual) if pr.bm_actual is not pr.bm_default else bmd
            prec_cells.append(dict(m=m, du=du, a=a, bmd=bmd, bma=bma))

        calc.section(f"Specific embedded emissions (SEE), process {pi + 1}")
        see2 = calc.put("SEE, own data + default precursor", "=" + "+".join([ae] + [f"{c['m']}*{c['du']}" for c in prec_cells]),
                        "tCO2e/t", "ae + sum(m_i x SEE_i default)", "result", key=f"{pre}.see.own_default")
        see3 = calc.put("SEE, own data + supplier data", "=" + "+".join(
            [ae] + [f"{c['m']}*IF({c['a']}=\"\",{c['du']},{c['a']})" for c in prec_cells]),
            "tCO2e/t", "ae + sum(m_i x SEE_i, supplier value where given) (eq. 62)", "result", key=f"{pre}.see.actual")
        cells[f"{pre}.see.own_default"] = see2
        cells[f"{pre}.see.actual"] = see3
        cells[f"{pre}.ae"] = ae
        cells[f"{pre}.kwh"] = kwh
        cells[f"{pre}.al"] = al
        cells[f"{pre}.attr"] = attr

        for g in p_in.goods:
            cn = g.cn_code
            calc.section(f"CN {cn}: free allocation adjustment and cost")
            sres = p.scenarios[cn]
            dq = ref.default_see(inputs.installation.country, cn)
            d = _published(calc, dq)
            see1 = calc.put(f"SEE, EU default incl. mark-up", f"={d}*(1+{mk})", "tCO2e/t", "default x (1 + mark-up)",
                            "result", key=f"{cn}.see.defaults")
            bmb = _published(calc, sres["defaults"].sefa.inputs["b"])
            bma_q = sres["own_default"].sefa.inputs["BM_A(good)"]
            bma = _published(calc, bma_q) if bma_q.basis == "published" else calc.put(bma_q.label, bma_q.value, "tCO2e/t",
                                                                                     "override", "input")
            sefa1 = calc.put("SEFA, defaults", f"={cf}*{cscf}*{bmb}", "tCO2e/t", "CF x CSCF x BM_B(good)", key=f"{cn}.sefa.defaults")
            sefa2 = calc.put("SEFA, own data + default precursor",
                             f"={cf}*{cscf}*(" + "+".join([bma] + [f"{c['m']}*{c['bmd']}" for c in prec_cells]) + ")",
                             "tCO2e/t", "CF x CSCF x (BM_A(good) + sum(m_i x BM_B(precursor, default route)))",
                             key=f"{cn}.sefa.own_default")
            sefa3 = calc.put("SEFA, own data + supplier data",
                             f"={cf}*{cscf}*(" + "+".join([bma] + [f"{c['m']}*IF({c['a']}=\"\",{c['bmd']},{c['bma']})"
                                                                  for c in prec_cells]) + ")",
                             "tCO2e/t", "as above, supplier's benchmark where supplier data is used", key=f"{cn}.sefa.actual")
            for sc, see, sefa in (("defaults", see1, sefa1), ("own_default", see2, sefa2), ("actual", see3, sefa3)):
                lab = SCENARIO_LABELS[sc]
                ded = calc.put(f"{lab}: carbon price deduction", f"=IF({price}=0,0,{cpp}/{price}*{see})", "tCO2e/t",
                               "Art. 9")
                cert = calc.put(f"{lab}: certificates per t", f"=MAX(0,{see}-{sefa}-{ded})", "certificates/t",
                                "max(0, SEE - SEFA - deduction)", "result", key=f"{cn}.cert.{sc}")
                eur = calc.put(f"{lab}: cost per t", f"={cert}*{price}", "EUR/t", "certificates x price", "result",
                               key=f"{cn}.eur.{sc}")
                inr = calc.put(f"{lab}: cost per t in rupees", f"={eur}*{fx}", "INR/t", "EUR x rate", key=f"{cn}.inr.{sc}")
                cells[f"{cn}.see.{sc}"] = {"defaults": see1, "own_default": see2, "actual": see3}[sc]
                cells[f"{cn}.sefa.{sc}"] = sefa
                cells[f"{cn}.cert.{sc}"] = cert
                cells[f"{cn}.eur.{sc}"] = eur
                cells[f"{cn}.inr.{sc}"] = inr

    _communication(comm, inputs, result, cells)
    _savings(sav_ws, inputs, result, cells)
    _checks(chk_ws, checks)
    _trace(trace_ws, result)
    _template_map(map_ws)
    _readme(readme, inputs, result, checks, status)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return cells


def _ref(cell: str) -> str:
    return f"='2_Calculation'!{cell}"


def _communication(ws, inputs: ReportInputs, result: CalculationResult, cells: dict[str, str]) -> None:
    inst = inputs.installation
    s = inputs.settings
    ws["A1"] = "Communication of embedded emissions to the EU declarant (operator's summary)"
    ws["A1"].font = H1
    ws["A2"] = ("Field list follows the Commission's communication template (Summary_Communication) and Guidance No. 3; "
                "values are linked to 2_Calculation. Actual values may be used by the declarant only once verified.")
    _head(ws, 4, ["Section", "Field", "Value", "Unit", "Where it comes from"], [26, 52, 46, 14, 46])
    rows = [
        ("1 General", "Reporting period", f"{s.period_start} to {s.period_end}", "-", "Calendar year (Guidance No. 3)"),
        ("1 General", "Installation name", inst.name, "-", ""),
        ("1 General", "Operator", inst.operator, "-", ""),
        ("1 General", "Address", ", ".join(x for x in (inst.address, inst.city, inst.country) if x), "-", ""),
        ("1 General", "UN/LOCODE", inst.unlocode, "-", ""),
        ("1 General", "Coordinates of main emission source",
         f"{inst.latitude}, {inst.longitude}" if inst.latitude is not None else "", "lat, long", ""),
        ("1 General", "Operator / installation ID in CBAM Registry", inst.registry_id or "(when registered)", "-", ""),
        ("1 General", "Contact", inst.contact, "-", ""),
    ]
    for pi, (p_in, p) in enumerate(zip(inputs.processes, result.processes)):
        pre = f"P{pi + 1}"
        for g in p_in.goods:
            cn = g.cn_code
            sc = p.scenarios[cn]["actual"]
            basis = ("Actual (own data + verified supplier data)" if not sc.uses_defaults_for and all(
                pr.actual_verified for pr in p.precursors) else
                     "Actual own data; default values used for: " + ", ".join(sc.uses_defaults_for)
                     if sc.uses_defaults_for else "Actual; supplier data NOT yet verified")
            rows += [
                ("2 Goods", "CN code", cn, "-", g.description),
                ("2 Goods", "Aggregated goods category", p_in.aggregated_category, "-", "Impl. Reg. 2025/2547 Annex II"),
                ("2 Goods", "Production route", p_in.route_description or p.name, "-", ""),
                ("2 Goods", "Production process (system boundary)", p_in.boundary_note or p.name, "-", ""),
                ("2 Goods", "Activity level (good produced in period)", _ref(cells[f"{pre}.al"]), "t", "2_Calculation"),
                ("2 Goods", "Specific direct embedded emissions (SEE direct)", _ref(cells[f"{cn}.see.actual"]), "tCO2e/t",
                 "2_Calculation, scenario 3"),
                ("2 Goods", "Specific indirect embedded emissions", "Not applicable for iron and steel goods", "-",
                 "Reg. 2023/956 Annex II"),
                ("2 Goods", "Electricity consumed (information)", _ref(cells[f"{pre}.kwh"]), "kWh/t", "electricity bills"),
                ("2 Goods", "Basis of SEE", basis, "-", ""),
                ("2 Goods", "Own attributed emissions (direct)", _ref(cells[f"{pre}.attr"]), "tCO2", ""),
            ]
            for k, (pr_in, pr) in enumerate(zip(p_in.precursors, p.precursors)):
                sup = pr_in.supplier
                rows += [
                    ("3 Precursors", f"Precursor {k + 1}", f"{pr.name}, CN {pr.cn_code}", "-", ""),
                    ("3 Precursors", "Country of origin", pr_in.country_of_origin, "-", ""),
                    ("3 Precursors", "Producing installation", (sup.installation_name or sup.supplier_name) if sup else
                     "unknown (default value used)", "-", "supplier communication"),
                    ("3 Precursors", "Mass of precursor per t of good (m_i)", pr.specific_mass.value, "t/t", "2_Calculation"),
                    ("3 Precursors", "Precursor SEE (direct)", pr.actual_see.value if pr.actual_see else pr.default_see_used.value,
                     "tCO2e/t", "supplier" if pr.actual_see else "EU default with mark-up"),
                    ("3 Precursors", "Precursor data basis",
                     ("Actual, verified by " + sup.verifier_name + " " + sup.verification_statement_ref) if pr.actual_verified
                     else ("Actual, NOT verified" if pr.actual_see else "Default value"), "-", ""),
                ]
                if sup:
                    rows += [
                        ("4 Qualifying parameters (steel)", "Installation that produced the crude steel",
                         sup.crude_steel_installation or sup.installation_name, "-", "supplier"),
                        ("4 Qualifying parameters (steel)", "Scrap used per t of crude steel",
                         sup.scrap_t_per_t.value if sup.scrap_t_per_t else "", "t/t", "supplier"),
                        ("4 Qualifying parameters (steel)", "Share of pre-consumer scrap",
                         sup.pre_consumer_scrap_share.value if sup.pre_consumer_scrap_share else "", "fraction", "supplier"),
                    ]
            rows += [
                ("4 Qualifying parameters (steel)", "Alloy content: Mn / Cr / Ni / other", p_in.alloy_content_note, "%",
                 "mill test certificate"),
                ("5 Free allocation", "SEFA (indicative)", _ref(cells[f"{cn}.sefa.actual"]), "tCO2e/t",
                 "Impl. Reg. 2025/2620"),
                ("6 Carbon price", "Carbon price due in country of origin",
                 s.carbon_price_paid_eur_per_t.value, "EUR/tCO2e", s.carbon_price_paid_eur_per_t.note or "Art. 9"),
            ]
    rows.append(("7 Verification", "Verifier and statement reference", "(accredited verifier name, statement no., date)",
                 "-", "Delegated Reg. 2025/2551: actual data must be verified to be used"))
    for i, row in enumerate(rows, start=5):
        for j, val in enumerate(row, start=1):
            c = ws.cell(i, j, val)
            c.alignment = WRAP
            if j == 3 and isinstance(val, str) and val.startswith("="):
                c.font = GREEN
                c.number_format = "#,##0.000000"


def _savings(ws, inputs: ReportInputs, result: CalculationResult, cells: dict[str, str]) -> None:
    ws["A1"] = "What your data is worth: the three scenarios"
    ws["A1"].font = H1
    _head(ws, 3, ["CN code", "Item"] + [SCENARIO_LABELS[s] for s in SCENARIOS] + ["Unit"], [12, 40, 22, 26, 26, 12])
    r = 4
    for p in result.processes:
        for cn in p.scenarios:
            for item, key, unit in (("SEE", "see", "tCO2e/t"), ("Free allocation deduction (SEFA)", "sefa", "tCO2e/t"),
                                    ("Certificates per t", "cert", "certificates/t"), ("Cost per t", "eur", "EUR/t"),
                                    ("Cost per t", "inr", "INR/t")):
                ws.cell(r, 1, cn)
                ws.cell(r, 2, item)
                for j, sc in enumerate(SCENARIOS, start=3):
                    c = ws.cell(r, j, _ref(cells[f"{cn}.{key}.{sc}"]))
                    c.number_format = "#,##0.00" if key in ("eur", "inr") else "#,##0.0000"
                ws.cell(r, 6, unit)
                r += 1
            ws.cell(r, 2, "Saving per t vs defaults")
            for j, sc in enumerate(SCENARIOS, start=3):
                ws.cell(r, j, f"={_ref(cells[f'{cn}.eur.defaults'])[1:]}-{_ref(cells[f'{cn}.eur.{sc}'])[1:]}").number_format = "#,##0.00"
            ws.cell(r, 6, "EUR/t")
            r += 2
    if result.shipments:
        ws.cell(r, 1, "Shipments").font = BOLD
        r += 1
        _head(ws, r, ["CN code", "Shipment"] + [SCENARIO_LABELS[s] + " (EUR)" for s in SCENARIOS] + ["Price used"])
        r += 1
        for sh in result.shipments:
            ws.cell(r, 1, sh.cn_code)
            ws.cell(r, 2, f"{sh.quarter} {sh.buyer} {sh.tonnes:,.1f} t")
            for j, sc in enumerate(SCENARIOS, start=3):
                ws.cell(r, j, round(sh.cost_eur[sc], 2)).number_format = "#,##0"
            ws.cell(r, 6, sh.certificate_price.value)
            r += 1
        r += 1
    ws.cell(r, 1, "Cost per t in later years (price and SEE held at today's level; CBAM factor and mark-up change)").font = BOLD
    r += 1
    for p in result.processes:
        for cn, proj in p.projection.items():
            _head(ws, r, ["CN code", "Year"] + [SCENARIO_LABELS[s] + " EUR/t" for s in SCENARIOS])
            r += 1
            for y, vals in proj.items():
                ws.cell(r, 1, cn)
                ws.cell(r, 2, y)
                for j, sc in enumerate(SCENARIOS, start=3):
                    ws.cell(r, j, round(vals[sc], 4)).number_format = "#,##0.00"
                r += 1
            r += 1


def _checks(ws, checks: list[Check]) -> None:
    ws["A1"] = "Accuracy checks"
    ws["A1"].font = H1
    s = summary(checks)
    ws["A2"] = f"{s['error']} error(s), {s['warning']} warning(s), {s['info']} note(s), {s['pass']} passed."
    _head(ws, 4, ["Result", "Code", "Kind", "Check", "What was found / what to do", "Value", "Expected"],
          [9, 7, 11, 46, 90, 12, 14])
    fills = {"error": "F8CBAD", "warning": "FFE699", "info": "DDEBF7", "pass": "C6EFCE"}
    order = {"error": 0, "warning": 1, "info": 2, "pass": 3}
    for i, c in enumerate(sorted(checks, key=lambda c: order[c.severity]), start=5):
        ws.cell(i, 1, c.severity.upper()).fill = PatternFill("solid", fgColor=fills[c.severity])
        ws.cell(i, 2, c.code)
        ws.cell(i, 3, c.category)
        ws.cell(i, 4, c.title).alignment = WRAP
        ws.cell(i, 5, c.detail).alignment = WRAP
        ws.cell(i, 6, c.value)
        ws.cell(i, 7, c.expected)


def _trace(ws, result: CalculationResult) -> None:
    ws["A1"] = "Trace: every number, how it was worked out, and where its inputs came from"
    ws["A1"].font = H1
    _head(ws, 3, ["Id", "Number", "Value", "Unit", "Basis", "Formula", "Worked out from (ids)", "Source"],
          [7, 52, 16, 12, 11, 44, 30, 70])
    qs = sorted(result.all_quantities(), key=lambda q: q.id)
    for i, q in enumerate(qs, start=4):
        ws.cell(i, 1, q.id)
        ws.cell(i, 2, q.label)
        ws.cell(i, 3, q.value)
        ws.cell(i, 4, q.unit)
        ws.cell(i, 5, q.basis)
        ws.cell(i, 6, q.formula or "")
        ws.cell(i, 7, ", ".join(f"{k}={v.id}" for k, v in q.inputs.items()))
        ws.cell(i, 8, "; ".join(s.short() for s in q.sources) + (f" [{q.note}]" if q.note else ""))


def _template_map(ws) -> None:
    ws["A1"] = "Where these values go in the Commission's communication template"
    ws["A1"].font = H1
    ws["A2"] = ("Template: 'CBAM Communication template for installations' v2.1.1 (13 Dec 2024), the latest on the "
                "Commission's CBAM communication page on 14 Dec 2026. Check for a newer version before filling it.")
    _head(ws, 4, ["Template sheet", "Section", "Value from this workbook"], [22, 60, 60])
    rows = [
        ("A_InstData", "1. Reporting period (start, end)", "1_Communication: Reporting period"),
        ("A_InstData", "2. About the installation (name, street, city, country, UNLOCODE, coordinates, representative, email)",
         "1_Communication section 1"),
        ("A_InstData", "3. Verifier of the report", "Verifier's statement (fill when verified)"),
        ("A_InstData", "4(a) Aggregated goods categories and routes", "1_Communication: Aggregated goods category, route"),
        ("A_InstData", "4(b) Relevant production processes", "2_Calculation: production process name"),
        ("A_InstData", "5. Purchased precursors (category, country, route)", "1_Communication section 3"),
        ("B_EmInst", "Source streams: activity data, NCV, emission factor, oxidation factor", "2_Calculation fuel rows; 3_Activity_data"),
        ("C_Emissions&Energy", "Fuel balance / total direct emissions", "2_Calculation: Direct emissions (DirEm)"),
        ("D_Processes", "Production level, attributed direct emissions, consumption of precursors, electricity",
         "2_Calculation: Activity level, AttrEm, M_i, electricity"),
        ("E_PurchPrec", "Purchased precursors: specific direct embedded emissions, data source",
         "2_Calculation precursor block; supplier's communication"),
        ("Summary_Communication", "Generated by the template: compare its SEE with 1_Communication", "Cross-check"),
    ]
    for i, row in enumerate(rows, start=5):
        for j, val in enumerate(row, start=1):
            ws.cell(i, j, val).alignment = WRAP


def _readme(ws, inputs: ReportInputs, result: CalculationResult, checks: list[Check], status: str) -> None:
    s = summary(checks)
    src = ref.sources()
    lines = [
        ("CBAM communication workbook", H1),
        (f"Installation: {inputs.installation.name}, {inputs.installation.city}, {inputs.installation.country}", None),
        (f"Reporting period: {inputs.settings.period_start} to {inputs.settings.period_end}", None),
        (f"Prepared: {dt.date.today().isoformat()}  Status: {status.upper()}", BOLD),
        (f"Checks: {s['error']} error(s), {s['warning']} warning(s), {s['info']} note(s), {s['pass']} passed (sheet 5_Checks).", BOLD),
        ("", None),
        ("Important", BOLD),
        ("This workbook is prepared by the operator with a software tool. It is not a verification. Under CBAM, actual "
         "embedded emissions can be used by the EU declarant only after an accredited verifier has verified them "
         "(Delegated Reg. (EU) 2025/2551). Until then the EU declarant must use default values.", None),
        ("", None),
        ("Rule set", BOLD),
        (ref.rules()["rule_set"], None),
        (f"Default values: {src['default_values']['legal_basis']} ({src['default_values']['workbook_version']}).", None),
        (f"Benchmarks: {src['benchmarks']['legal_basis']} ({src['benchmarks']['workbook_version']}).", None),
        (f"Rules checked on {ref.rules()['checked_on']}.", None),
        ("", None),
        ("How to read", BOLD),
        ("1_Communication is what the EU buyer needs. 2_Calculation shows every step as a live formula. "
         "3_Activity_data lists each bill line and where it was read. 4_Savings compares default values with actual "
         "data. 5_Checks lists the accuracy checks. 6_Trace links every number to its inputs and sources.", None),
    ]
    ws.column_dimensions["A"].width = 130
    for i, (text, font) in enumerate(lines, start=1):
        c = ws.cell(i, 1, text)
        c.alignment = WRAP
        if font:
            c.font = font
