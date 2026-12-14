"""Inputs to the calculation: what a factory knows about one reporting year.

These are plain data (Pydantic, so they save as JSON). Every number is a ``Value`` that carries the
evidence it was read from. The web app builds them from reviewed extractor records; tests build them
by hand.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from .trace import Basis, Q, Source


class Evidence(BaseModel):
    kind: Literal["document", "publication", "person", "supplier"] = "document"
    title: str
    document_id: Optional[str] = None
    sha256: Optional[str] = None
    field: Optional[str] = None
    page: Optional[int] = None
    cell: Optional[str] = None
    quote: Optional[str] = None
    reference: Optional[str] = None
    note: Optional[str] = None

    def to_source(self) -> Source:
        return Source(**self.model_dump())


class Value(BaseModel):
    """One number with its unit, its period (if monthly) and the evidence behind it."""

    value: float
    unit: str
    period: Optional[str] = None          # "YYYY-MM" for monthly entries
    basis: Basis = "user"
    evidence: list[Evidence] = Field(default_factory=list)
    label: Optional[str] = None
    note: Optional[str] = None

    def q(self, label: str, key: str | None = None) -> Q:
        name = self.label or label
        if self.period:
            name = f"{name} ({self.period})"
        return Q.input(name, self.value, self.unit, self.basis, *[e.to_source() for e in self.evidence],
                       note=self.note, key=key)


def v(value: float, unit: str, *, period: str | None = None, basis: Basis = "user", source: str | None = None,
      page: int | None = None, cell: str | None = None, quote: str | None = None, document_id: str | None = None,
      note: str | None = None, label: str | None = None) -> Value:
    """Shorthand for building a Value in code and tests."""
    ev = []
    if source:
        ev.append(Evidence(kind="document" if basis in ("document", "reviewed") else "person", title=source,
                           page=page, cell=cell, quote=quote, document_id=document_id))
    return Value(value=value, unit=unit, period=period, basis=basis, evidence=ev, note=note, label=label)


class Installation(BaseModel):
    name: str
    operator: str = ""
    address: str = ""
    city: str = ""
    country: str = "India"
    unlocode: str = ""
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    registry_id: str = ""
    contact: str = ""


class FuelStream(BaseModel):
    """A fuel burnt inside the production process (a 'source stream')."""

    fuel_type: str                                  # key in rules.json fuels (coal, lpg, furnace_oil, ...)
    name: str = ""
    purchases: list[Value] = Field(default_factory=list)      # t, kL or Sm3 per invoice or month
    opening_stock: Optional[Value] = None
    closing_stock: Optional[Value] = None
    ncv_lab: list[Value] = Field(default_factory=list)        # lab reports, kcal/kg or GJ/t
    emission_factor: Optional[Value] = None                   # tCO2/TJ, if lab carbon content gives one
    oxidation_factor: Optional[Value] = None
    density_t_per_unit: Optional[Value] = None                # for kL or Sm3 purchases
    inside_boundary: bool = True                              # False for DG sets, vehicles, office


class ProcessMaterial(BaseModel):
    """A carbon-bearing input whose carbon ends up as CO2 (carburiser, electrodes, limestone ...)."""

    name: str
    purchases: list[Value] = Field(default_factory=list)       # t
    opening_stock: Optional[Value] = None
    closing_stock: Optional[Value] = None
    carbon_fraction: Value                                     # fraction of mass that is carbon


class SupplierData(BaseModel):
    """What a precursor supplier (billet maker) reports for its own installation."""

    supplier_name: str
    installation_name: str = ""
    address: str = ""
    country: str = "India"
    production_route: Optional[str] = None       # benchmark route letter of the precursor, e.g. "E" (scrap)
    see_direct: Value                            # tCO2e per t of precursor
    verified: bool = False
    verifier_name: str = ""
    verification_statement_ref: str = ""
    verification_date: str = ""
    reporting_period: str = ""
    sefa_benchmark: Optional[Value] = None       # benchmark the supplier reports for its free allocation
    scrap_t_per_t: Optional[Value] = None        # qualifying parameter: scrap per t crude steel
    pre_consumer_scrap_share: Optional[Value] = None
    crude_steel_installation: str = ""
    electricity_mwh_per_t: Optional[Value] = None
    notes: str = ""


class Precursor(BaseModel):
    """A CBAM good bought in and used to make the reported good (billets for a re-roller)."""

    name: str
    cn_code: str
    country_of_origin: str = "India"
    purchases: list[Value] = Field(default_factory=list)       # t received
    opening_stock: Optional[Value] = None
    closing_stock: Optional[Value] = None
    supplier: Optional[SupplierData] = None


class Good(BaseModel):
    cn_code: str
    description: str = ""
    production: list[Value] = Field(default_factory=list)      # t of good output (end-cuts excluded)


class ProductionProcess(BaseModel):
    name: str
    aggregated_category: str = "Iron or steel products"
    route_description: str = ""
    own_route: Optional[str] = None               # benchmark route of the good, if Column A depends on it
    goods: list[Good]
    fuels: list[FuelStream] = Field(default_factory=list)
    process_materials: list[ProcessMaterial] = Field(default_factory=list)
    precursors: list[Precursor] = Field(default_factory=list)
    electricity: list[Value] = Field(default_factory=list)     # MWh (information for iron and steel)
    imported_heat_tco2: Optional[Value] = None
    exported_heat_tco2: Optional[Value] = None
    onsite_power_tco2: Optional[Value] = None
    column_a_override: Optional[Value] = None     # use instead of the published Column A benchmark
    boundary_note: str = ""
    alloy_content_note: str = ""


class Shipment(BaseModel):
    cn_code: str
    tonnes: float
    quarter: str                                  # "2026-Q3": decides the certificate price for 2026 imports
    buyer: str = ""
    destination_country: str = ""
    reference: str = ""


class Settings(BaseModel):
    year: int = 2026
    period_start: str = "2026-01-01"
    period_end: str = "2026-12-31"
    markup_on_precursor_defaults: bool = True     # vendor reading of 2025/2621 + Guidance 3; verify
    certificate_price: Optional[Value] = None     # override (e.g. a forecast for Q4)
    eur_inr: Value = Field(default_factory=lambda: v(100.0, "INR/EUR", basis="assumption", note="Round illustrative rate; use the RBI reference rate"))
    carbon_price_paid_eur_per_t: Value = Field(
        default_factory=lambda: v(0.0, "EUR/tCO2e", basis="assumption",
                                  note="No carbon price effectively paid in India in 2026 (CCTS sets intensity targets, no price)"))


class ReportInputs(BaseModel):
    installation: Installation
    processes: list[ProductionProcess]
    shipments: list[Shipment] = Field(default_factory=list)
    settings: Settings = Field(default_factory=Settings)
