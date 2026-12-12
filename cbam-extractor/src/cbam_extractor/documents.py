"""Per-document-type extraction schemas.

One schema per kind of evidence an Indian steel re-roller hands over. The
field names follow the dossier's ingestion table; the normaliser in
``records.py`` turns them into the CBAM data model (ActivityRecord,
ElectricityRecord, PrecursorInput, GoodOutput, GoodSale).
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .fields import DateField, NumberField, TextField


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocType(str, Enum):
    electricity_bill = "electricity_bill"
    fuel_invoice = "fuel_invoice"
    precursor_invoice = "precursor_invoice"
    production_log = "production_log"
    sales_register = "sales_register"
    unknown = "unknown"


class Classification(_Closed):
    doc_type: DocType = Field(
        description=(
            "electricity_bill: DISCOM power bill. fuel_invoice: purchase of coal, coke, furnace oil, LPG, PNG, "
            "diesel or other fuel. precursor_invoice: purchase of billets, blooms, ingots, scrap, pig iron, DRI, "
            "HR coil or wire rod. production_log: production register or furnace log. sales_register: ERP "
            "export (Tally, Busy, SAP) or list of sales/export invoices. unknown: anything else."
        )
    )
    confidence: float = Field(description="0 to 1.")
    language: Literal["en", "hi", "pa", "mixed"] = Field(description="Main language of the document.")
    reason: str = Field(description="One short sentence on what gave the type away.")


# --------------------------------------------------------------------------- electricity


class ElectricityBill(_Closed):
    discom_name: TextField
    consumer_number: TextField = Field(description="Account / consumer / connection number.")
    consumer_name: TextField
    premises_address: TextField
    bill_number: TextField
    bill_date: DateField
    billing_period_start: DateField = Field(description="Reading date of the previous reading.")
    billing_period_end: DateField = Field(description="Reading date of the current reading.")
    tariff_category: TextField = Field(description="E.g. LS (large supply), MS, HT industrial.")
    contract_demand_kva: NumberField
    meter_number: TextField
    multiplying_factor: NumberField = Field(description="Meter MF / CT-PT ratio. 1 if printed as 1 or absent.")
    previous_reading_kwh: NumberField
    current_reading_kwh: NumberField
    units_consumed_kwh: NumberField = Field(description="Billed active energy in kWh after MF, from grid supply.")
    units_consumed_kvah: NumberField
    open_access_units_kwh: NumberField = Field(description="Energy wheeled under open access, if shown.")
    captive_or_solar_units_kwh: NumberField = Field(description="Captive / rooftop solar / net-metered units, if shown.")
    total_amount_inr: NumberField


# --------------------------------------------------------------------------- invoices


class FuelType(str, Enum):
    coal = "coal"
    coke = "coke"
    furnace_oil = "furnace_oil"
    lshs = "lshs"
    diesel = "diesel"
    lpg = "lpg"
    png = "png"
    natural_gas = "natural_gas"
    petcoke = "petcoke"
    other = "other"


class PrecursorType(str, Enum):
    billet = "billet"
    bloom = "bloom"
    ingot = "ingot"
    scrap = "scrap"
    pig_iron = "pig_iron"
    dri = "dri"
    hr_coil = "hr_coil"
    wire_rod = "wire_rod"
    other = "other"


class InvoiceParties(_Closed):
    supplier_name: TextField
    supplier_gstin: TextField
    supplier_address: TextField = Field(description="Dispatch-from / works address if printed, else the registered address.")
    buyer_name: TextField
    buyer_gstin: TextField
    invoice_number: TextField
    invoice_date: DateField
    irn: TextField = Field(description="64-character e-invoice IRN, if printed.")
    eway_bill_number: TextField
    vehicle_number: TextField


class FuelLine(_Closed):
    description: TextField
    fuel_type: FuelType
    hsn_code: TextField
    grade: TextField = Field(description="Grade or specification, e.g. 'Steam coal G10', 'FO 180 CST'.")
    quantity: NumberField = Field(description="Quantity with its printed unit (MT, KL, Ltr, Kg, SCM, MMBTU).")
    rate_inr: NumberField = Field(description="Rate per unit, before tax.")
    taxable_value_inr: NumberField


class FuelInvoice(_Closed):
    parties: InvoiceParties
    lines: list[FuelLine]
    gross_calorific_value: NumberField = Field(description="GCV if printed (kcal/kg or MJ/kg), else null.")
    net_calorific_value: NumberField = Field(description="NCV if printed, else null.")
    total_invoice_value_inr: NumberField


class PrecursorLine(_Closed):
    description: TextField
    precursor_type: PrecursorType
    hsn_code: TextField
    grade: TextField = Field(description="Steel grade, e.g. 'Fe 500D', 'MS 100x100', 'HMS 80:20'.")
    heat_numbers: list[str] = Field(description="Heat / cast numbers printed for this line, verbatim. Empty if none.")
    quantity: NumberField
    rate_inr: NumberField
    taxable_value_inr: NumberField


class PrecursorInvoice(_Closed):
    parties: InvoiceParties
    lines: list[PrecursorLine]
    mill_test_certificate_refs: list[str] = Field(description="MTC / test certificate numbers referenced, verbatim.")
    total_invoice_value_inr: NumberField


# --------------------------------------------------------------------------- registers


class ProductionEntry(_Closed):
    date: DateField = Field(description="Day of the entry, or the first day of the month for monthly rows.")
    product_description: TextField
    hsn_code: TextField
    quantity_produced: NumberField
    input_material_consumed: NumberField = Field(description="Billets / ingots charged to the furnace, if logged.")
    furnace_hours: NumberField


class ProductionLog(_Closed):
    plant_name: TextField
    period_start: DateField
    period_end: DateField
    entries: list[ProductionEntry] = Field(description="One per row. Skip total and subtotal rows.")


class SalesEntry(_Closed):
    voucher_date: DateField
    voucher_number: TextField
    buyer_name: TextField
    destination_country: TextField = Field(description="Country name in English, or null if not stated.")
    product_description: TextField
    hsn_code: TextField
    quantity: NumberField
    value_inr: NumberField


class SalesRegister(_Closed):
    company_name: TextField
    period_start: DateField
    period_end: DateField
    entries: list[SalesEntry] = Field(description="One per sale row. Skip total and subtotal rows.")


SCHEMA_BY_TYPE: dict[DocType, type[BaseModel]] = {
    DocType.electricity_bill: ElectricityBill,
    DocType.fuel_invoice: FuelInvoice,
    DocType.precursor_invoice: PrecursorInvoice,
    DocType.production_log: ProductionLog,
    DocType.sales_register: SalesRegister,
}

# Fields a verifier cannot do without. Missing ones force human review.
REQUIRED_FIELDS: dict[DocType, list[str]] = {
    DocType.electricity_bill: [
        "consumer_number",
        "billing_period_start",
        "billing_period_end",
        "units_consumed_kwh",
    ],
    DocType.fuel_invoice: ["parties.supplier_name", "parties.invoice_number", "parties.invoice_date"],
    DocType.precursor_invoice: ["parties.supplier_name", "parties.invoice_number", "parties.invoice_date"],
    DocType.production_log: ["plant_name"],
    DocType.sales_register: [],
}
