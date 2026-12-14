"""Build calculation inputs from the hand-built worked example workbook (TMT rebar, CN 7214 20 00).

The workbook ``examples/CBAM_worked_example_TMT_7214.xlsx`` was prepared by hand with live Excel
formulas. Reading its *inputs* here and running them through the engine, then comparing with the
workbook's own *results*, is the first accuracy test: two independent implementations of the method
must agree to the last decimal.

Every value read keeps its sheet and cell as evidence, the same way a bill keeps its page and box.
"""

from __future__ import annotations

from pathlib import Path

import openpyxl

from .engine.model import (Evidence, FuelStream, Good, Installation, Precursor, ProcessMaterial, ProductionProcess,
                           ReportInputs, Settings, Shipment, SupplierData, Value)

MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09",
          "2026-10", "2026-11", "2026-12"]


class _Book:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.wb = openpyxl.load_workbook(self.path, data_only=True)

    def val(self, sheet: str, cell: str, unit: str, label: str | None = None, period: str | None = None) -> Value:
        raw = self.wb[sheet][cell].value
        if raw is None:
            raise ValueError(f"{sheet}!{cell} is empty")
        return Value(value=float(raw), unit=unit, period=period, basis="document", label=label,
                     evidence=[Evidence(kind="document", title=self.path.name, field=label, cell=f"{sheet}!{cell}",
                                        quote=str(raw))])

    def num(self, sheet: str, cell: str) -> float:
        return float(self.wb[sheet][cell].value)


def supplier_inputs(path: Path) -> ReportInputs:
    """The billet maker's own installation (scrap -> induction furnace -> caster), from 4_Supplier_Billet."""
    b = _Book(path)
    s = "4_Supplier_Billet"
    proc = ProductionProcess(
        name="Melting and continuous casting (induction furnace)",
        aggregated_category="Crude steel",
        own_route="E",
        goods=[Good(cn_code="72071116", description="Billets 150x150 mm",
                    production=[b.val(s, "C5", "t", "Billets produced")])],
        fuels=[FuelStream(fuel_type="lpg", name="LPG (ladle/tundish preheating)",
                          purchases=[b.val(s, "C10", "t", "LPG purchased")])],
        process_materials=[ProcessMaterial(name="Carburiser (CPC)", purchases=[b.val(s, "C11", "t", "Carburiser")],
                                           carbon_fraction=b.val(s, "C12", "fraction", "Carbon content"))],
        electricity=[Value(value=b.num(s, "C14") / 1000, unit="MWh", basis="document", label="Electricity",
                           evidence=[Evidence(title=b.path.name, cell=f"{s}!C14")])],
    )
    return ReportInputs(
        installation=Installation(name="Example Melters (fictional)", city="Mandi Gobindgarh", country="India"),
        processes=[proc],
        settings=Settings(year=2026, certificate_price=b.val("2_Inputs", "C33", "EUR/tCO2e", "Certificate price"),
                          eur_inr=b.val("2_Inputs", "C34", "INR/EUR", "EUR to INR")))


def reroller_inputs(path: Path, supplier_see: float | None = None, workbook_benchmarks: bool = False) -> ReportInputs:
    """The re-roller (Example Rolling Mills) from 3_Bills and 2_Inputs.

    ``supplier_see``: the billet SEE the supplier communicated (from :func:`supplier_inputs` run through the
    engine); if None, the workbook's own S15 cell is used.

    ``workbook_benchmarks``: reproduce the workbook's two benchmark choices exactly (Column A for the rolling
    step = 0 placeholder, Column B route E 0.066 for the scrap billet). Off, the official Column A values from
    Impl. Reg. 2025/2620 are used (0.038 for 7214 20 00, 0.065 for a route E billet).
    """
    b = _Book(path)
    bills = "3_Bills"
    rows = range(5, 17)
    coal = FuelStream(
        fuel_type="coal", name="Coal (reheating furnace)",
        purchases=[b.val(bills, f"C{r}", "t", "Coal received, invoices", MONTHS[r - 5]) for r in rows],
        opening_stock=b.val(bills, "B5", "t", "Coal opening stock 1 Jan"),
        closing_stock=b.val(bills, "D16", "t", "Coal closing stock 31 Dec"),
        ncv_lab=[b.val(bills, f"C{r}", "kcal/kg", f"Coal NCV, lab report {b.wb[bills][f'B{r}'].value}") for r in range(22, 26)],
        emission_factor=None, oxidation_factor=None)
    see_val = supplier_see if supplier_see is not None else b.num("4_Supplier_Billet", "C20")
    sup = SupplierData(
        supplier_name="Example Melters (fictional)", installation_name="Example Melters, Mandi Gobindgarh",
        country="India", production_route="E",
        see_direct=Value(value=see_val, unit="tCO2e/t", basis="supplier", label="Billet SEE (supplier communication)",
                         evidence=[Evidence(kind="supplier", title="Example Melters emissions communication 2026",
                                            cell="4_Supplier_Billet!C20")]),
        verified=True, verifier_name="(accredited verifier)", verification_statement_ref="(statement no.)",
        reporting_period="2026",
        sefa_benchmark=(b.val("2_Inputs", "C30", "tCO2e/t", "Benchmark used in workbook (Column B route E)")
                        if workbook_benchmarks else None),
        scrap_t_per_t=Value(value=b.num("4_Supplier_Billet", "C21"), unit="t/t", basis="supplier"),
        pre_consumer_scrap_share=b.val("4_Supplier_Billet", "C7", "fraction", "Pre-consumer scrap share"),
        crude_steel_installation="Example Melters, Mandi Gobindgarh")
    billets = Precursor(
        name="Billets", cn_code="72071116", country_of_origin="India",
        purchases=[b.val(bills, f"G{r}", "t", "Billets received, invoices", MONTHS[r - 5]) for r in rows],
        opening_stock=b.val(bills, "F5", "t", "Billet opening stock 1 Jan"),
        closing_stock=b.val(bills, "H16", "t", "Billet closing stock 31 Dec"),
        supplier=sup)
    proc = ProductionProcess(
        name="Reheating and hot rolling (TMT)", route_description="Reheating + hot rolling of purchased billets",
        goods=[Good(cn_code="72142000", description="TMT rebar Fe 500D",
                    production=[b.val(bills, f"J{r}", "t", "TMT good output", MONTHS[r - 5]) for r in rows])],
        fuels=[coal], precursors=[billets],
        electricity=[Value(value=b.num(bills, f"M{r}") / 1000, unit="MWh", period=MONTHS[r - 5], basis="document",
                           label="Electricity, PSPCL bill",
                           evidence=[Evidence(title=b.path.name, cell=f"{bills}!M{r}")]) for r in rows],
        column_a_override=(Value(value=b.num("2_Inputs", "C31"), unit="tCO2e/t", basis="assumption",
                                 label="Column A placeholder in workbook",
                                 evidence=[Evidence(kind="person", title=b.path.name, cell="2_Inputs!C31")])
                           if workbook_benchmarks else None),
        boundary_note="Inside: reheating furnace, rolling stands, TMT quenching, cooling bed. Outside: DG sets, "
                      "gas cutting, transport, office.",
        alloy_content_note="Mn ~0.6% (below 1%): not reportable; Cr, Ni nil")
    shipments = [Shipment(cn_code="72142000", tonnes=400, quarter=q, buyer="EU buyer (illustrative)", reference=f"Lot {i + 1}")
                 for i, q in enumerate(["2026-Q1", "2026-Q2", "2026-Q3"])]
    return ReportInputs(
        installation=Installation(name="Example Rolling Mills (fictional)", operator="Example Rolling Mills Pvt Ltd",
                                  address="Focal Point Phase VII", city="Ludhiana", country="India", unlocode="IN LUH",
                                  latitude=30.87, longitude=75.93, contact="compliance@example.in"),
        processes=[proc], shipments=shipments,
        settings=Settings(year=2026, certificate_price=b.val("2_Inputs", "C33", "EUR/tCO2e", "Certificate price (Q3 2026)"),
                          eur_inr=b.val("2_Inputs", "C34", "INR/EUR", "EUR to INR"),
                          carbon_price_paid_eur_per_t=b.val("2_Inputs", "C35", "EUR/tCO2e", "Carbon price paid"),
                          markup_on_precursor_defaults=bool(b.num("2_Inputs", "C25"))))
