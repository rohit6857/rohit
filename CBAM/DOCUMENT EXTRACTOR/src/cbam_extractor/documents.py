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
    weighbridge_slip = "weighbridge_slip"
    unknown = "unknown"


class Classification(_Closed):
    doc_type: DocType = Field(
        description=(
            "electricity_bill: DISCOM power bill. fuel_invoice: purchase of coal, coke, furnace oil, LPG, PNG, "
            "diesel or other fuel. precursor_invoice: purchase of billets, blooms, ingots, scrap, pig iron, DRI, "
            "HR coil or wire rod, including credit and debit notes for them. production_log: production register, "
            "furnace log or handwritten (kachha) production book. sales_register: ERP export (Tally, Busy, SAP) "
            "or list of sales/export invoices. weighbridge_slip: weighbridge / dharam kanta weight slip with "
            "gross and tare weights. unknown: anything else."
        )
    )
    confidence: float = Field(description="0 to 1.")
    language: Literal["en", "hi", "pa", "mixed"] = Field(description="Main language of the document.")
    reason: str = Field(description="One short sentence on what gave the type away.")
    printed_page_total: int = Field(description=(
        "The total page count printed on the document, e.g. 3 for 'Page 1 of 3'. 0 if no total is printed."))


# --------------------------------------------------------------------------- electricity


class BillingBasis(str, Enum):
    kwh = "kwh"
    kvah = "kvah"
    not_stated = "not_stated"


class MeterReading(_Closed):
    meter_number: TextField
    multiplying_factor: NumberField
    previous_reading_kwh: NumberField
    current_reading_kwh: NumberField
    units_kwh: NumberField = Field(description="kWh for this meter after MF, as printed.")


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
    billing_basis: BillingBasis = Field(description=(
        "kvah if energy charges are billed on kVAh (common for Punjab large-supply bills), kwh if on kWh."))
    average_power_factor: NumberField = Field(description="Average / billed power factor, if printed.")
    additional_meters: list[MeterReading] = Field(description=(
        "Every meter other than the one in meter_number, previous_reading_kwh and current_reading_kwh, "
        "e.g. a second feeder or a check meter. Empty for single-meter bills."))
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


class DocumentKind(str, Enum):
    tax_invoice = "tax_invoice"
    credit_note = "credit_note"
    debit_note = "debit_note"
    proforma_invoice = "proforma_invoice"
    delivery_challan = "delivery_challan"
    bill_of_supply = "bill_of_supply"
    other = "other"


class NoteReason(str, Enum):
    quantity_return_or_shortage = "quantity_return_or_shortage"
    rate_difference = "rate_difference"
    other = "other"
    not_a_note = "not_a_note"


class LineKind(str, Enum):
    goods = "goods"
    freight = "freight"
    loading_unloading = "loading_unloading"
    other_charge = "other_charge"


class InvoiceParties(_Closed):
    document_kind: DocumentKind = Field(description="What the document calls itself: tax invoice, credit note ...")
    note_reason: NoteReason = Field(description=(
        "For credit / debit notes: whether they return or correct a quantity, or only change the rate. "
        "not_a_note for invoices."))
    reference_invoice_number: TextField = Field(description="For credit / debit notes: the original invoice number.")
    supplier_name: TextField
    supplier_gstin: TextField
    supplier_address: TextField = Field(description="Dispatch-from / works address if printed, else the registered address.")
    buyer_name: TextField
    buyer_gstin: TextField
    ship_to_name: TextField = Field(description="Consignee / ship-to name if printed separately from bill-to.")
    ship_to_address: TextField = Field(description="Consignee / ship-to / delivery address if printed.")
    invoice_number: TextField
    invoice_date: DateField
    irn: TextField = Field(description="64-character e-invoice IRN, if printed.")
    eway_bill_number: TextField
    vehicle_number: TextField


class FuelLine(_Closed):
    line_kind: LineKind = Field(description="goods for the fuel itself; freight, loading or other charges otherwise.")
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
    line_kind: LineKind = Field(description="goods for the material itself; freight, loading or other charges otherwise.")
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


# --------------------------------------------------------------------------- weighbridge


class WeighbridgeSlip(_Closed):
    weighbridge_name: TextField
    slip_number: TextField
    slip_date: DateField
    vehicle_number: TextField
    party_name: TextField = Field(description="Supplier or customer written on the slip.")
    material: TextField
    gross_weight: NumberField
    tare_weight: NumberField
    net_weight: NumberField


SCHEMA_BY_TYPE: dict[DocType, type[BaseModel]] = {
    DocType.electricity_bill: ElectricityBill,
    DocType.fuel_invoice: FuelInvoice,
    DocType.precursor_invoice: PrecursorInvoice,
    DocType.production_log: ProductionLog,
    DocType.sales_register: SalesRegister,
    DocType.weighbridge_slip: WeighbridgeSlip,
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
    DocType.weighbridge_slip: ["slip_date", "vehicle_number", "net_weight"],
}

# Register-like documents whose entries can be extracted in chunks and concatenated.
CHUNKABLE: dict[DocType, str] = {
    DocType.production_log: "entries",
    DocType.sales_register: "entries",
}
