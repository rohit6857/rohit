"""Build calculation inputs for one factory and year from what is stored in the database."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..engine import reference as ref
from ..engine.model import (Evidence, FuelStream, Good, Installation, Precursor, ProcessMaterial, ProductionProcess,
                            ReportInputs, Settings, Shipment, SupplierData, Value)
from ..ingest import as_value_kwargs, quarter_of
from .db import AuditLog, DataPoint, Document, Factory, SupplierRequest, get_or_create_year


@dataclass
class Assembled:
    inputs: ReportInputs
    notes: list[str] = field(default_factory=list)
    unreviewed: list[str] = field(default_factory=list)
    documents: list[Path] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)


def _val(dp: DataPoint) -> Value:
    return Value(**as_value_kwargs(dp))


def supplier_data(req: SupplierRequest) -> SupplierData:
    d = req.data or {}
    ev = [Evidence(kind="supplier", title=f"{req.supplier_name}: emissions communication ({req.year})",
                   reference=d.get("statement_ref") or "submitted via supplier link",
                   note=f"submitted {req.submitted_at:%Y-%m-%d}" if req.submitted_at else None)]

    def opt(key, unit):
        return Value(value=float(d[key]), unit=unit, basis="supplier", evidence=ev) if d.get(key) not in (None, "") else None
    return SupplierData(
        supplier_name=req.supplier_name, installation_name=d.get("installation_name", ""), address=d.get("address", ""),
        country=d.get("country") or "India", production_route=(d.get("production_route") or None),
        see_direct=Value(value=float(d["see_direct"]), unit="tCO2e/t", basis="supplier", evidence=ev,
                         label=f"{req.precursor} SEE from {req.supplier_name}"),
        verified=bool(d.get("verified")), verifier_name=d.get("verifier_name", ""),
        verification_statement_ref=d.get("statement_ref", ""), verification_date=d.get("verification_date", ""),
        reporting_period=str(req.year), sefa_benchmark=opt("sefa_benchmark", "tCO2e/t"),
        scrap_t_per_t=opt("scrap_t_per_t", "t/t"), pre_consumer_scrap_share=opt("pre_consumer_share", "fraction"),
        crude_steel_installation=d.get("crude_steel_installation", ""))


def assemble(db: Session, factory: Factory, year: int, storage_root: Path | None = None) -> Assembled:
    ys = get_or_create_year(db, factory.id, year)
    dps = db.scalars(select(DataPoint).where(DataPoint.factory_id == factory.id, DataPoint.year == year,
                                             DataPoint.excluded.is_(False)).order_by(DataPoint.period, DataPoint.id)).all()
    notes: list[str] = []
    by = defaultdict(list)
    for dp in dps:
        by[(dp.category, dp.name, dp.kind)].append(dp)

    def one(cat, name, kind):
        xs = by.get((cat, name, kind)) or []
        return _val(xs[-1]) if xs else None

    fuels = []
    for name in sorted({k[1] for k in by if k[0] == "fuel"}):
        try:
            ref.fuel(name)
        except ref.ReferenceError_:
            notes.append(f"Fuel '{name}' has no standard factors; re-label it on the data page (coal, coke, lpg ...).")
            continue
        fuels.append(FuelStream(fuel_type=name, purchases=[_val(x) for x in by.get(("fuel", name, "purchase"), [])],
                                opening_stock=one("fuel", name, "opening"), closing_stock=one("fuel", name, "closing"),
                                ncv_lab=[_val(x) for x in by.get(("fuel", name, "ncv"), [])]))
    mats = []
    for name in sorted({k[1] for k in by if k[0] == "carbon"}):
        cf = one("carbon", name, "carbon_fraction")
        if cf is None:
            notes.append(f"Carbon-bearing input '{name}' has no carbon content; not counted.")
            continue
        mats.append(ProcessMaterial(name=name, purchases=[_val(x) for x in by.get(("carbon", name, "purchase"), [])],
                                    opening_stock=one("carbon", name, "opening"), closing_stock=one("carbon", name, "closing"),
                                    carbon_fraction=cf))

    reqs = db.scalars(select(SupplierRequest).where(SupplierRequest.factory_id == factory.id, SupplierRequest.year == year,
                                                    SupplierRequest.status == "accepted")).all()
    precursors = []
    for pc in factory.precursors or []:
        key = pc["name"]
        req = next((r for r in reqs if r.precursor == key), None)
        purchases = [_val(x) for x in by.get(("precursor", key, "purchase"), [])]
        if not purchases:
            notes.append(f"No purchases of {pc.get('label') or key} entered for {year}.")
            continue
        precursors.append(Precursor(name=pc.get("label") or key, cn_code=pc["cn_code"], country_of_origin=pc.get("country", "India"),
                                    purchases=purchases, opening_stock=one("precursor", key, "opening"),
                                    closing_stock=one("precursor", key, "closing"),
                                    supplier=supplier_data(req) if req else None))
    other_prec = {k[1] for k in by if k[0] == "precursor"} - {pc["name"] for pc in factory.precursors or []}
    for name in other_prec:
        notes.append(f"Purchases of precursor '{name}' are not set up in factory settings and were left out.")

    goods = []
    good_cns = [g["cn_code"] for g in factory.goods or []]
    for g in factory.goods or []:
        prod = [_val(x) for x in by.get(("output", g["cn_code"], "production"), [])]
        if prod:
            goods.append(Good(cn_code=g["cn_code"], description=g.get("description", ""), production=prod))
    for name in {k[1] for k in by if k[0] == "output"} - set(good_cns):
        notes.append(f"Production of CN {name} is not one of this factory's goods (settings) and was left out.")

    shipments = []
    for dp in [x for k, xs in by.items() if k[0] == "sale" for x in xs]:
        if (dp.extra or {}).get("is_eu") is False:
            continue
        cn = dp.name if dp.name in good_cns else None
        if cn is None:
            notes.append(f"Sale '{dp.label}' (CN {dp.name}) does not match a good; left out of shipments.")
            continue
        q = quarter_of(dp.period)
        if not q:
            notes.append(f"Sale '{dp.label}' has no month; left out of shipments.")
            continue
        shipments.append(Shipment(cn_code=cn, tonnes=dp.value, quarter=q, buyer=(dp.extra or {}).get("buyer") or "",
                                  reference=(dp.extra or {}).get("voucher") or f"data point {dp.id}"))

    proc = ProductionProcess(
        name=factory.process_name, route_description=factory.route_description, goods=goods, fuels=fuels,
        process_materials=mats, precursors=precursors,
        electricity=[_val(x) for k, xs in by.items() if k[0] == "electricity" for x in xs],
        boundary_note=factory.boundary_note, alloy_content_note=factory.alloy_note)
    settings = Settings(
        year=year, period_start=f"{year}-01-01", period_end=f"{year}-12-31",
        markup_on_precursor_defaults=ys.markup_on_precursor_defaults,
        certificate_price=(Value(value=ys.certificate_price, unit="EUR/tCO2e", basis="user",
                                 evidence=[Evidence(kind="person", title=ys.certificate_price_note or "entered in settings")])
                           if ys.certificate_price else None),
        eur_inr=Value(value=ys.eur_inr, unit="INR/EUR", basis="user" if ys.eur_inr_note else "assumption",
                      evidence=[Evidence(kind="person", title=ys.eur_inr_note)] if ys.eur_inr_note else [],
                      note=None if ys.eur_inr_note else "Rate not sourced; enter the RBI reference rate"),
        carbon_price_paid_eur_per_t=Value(value=ys.carbon_price_paid, unit="EUR/tCO2e",
                                          basis="assumption" if ys.carbon_price_paid == 0 else "user",
                                          note="No carbon price effectively paid in India" if ys.carbon_price_paid == 0 else None))
    inputs = ReportInputs(
        installation=Installation(name=factory.name, operator=factory.operator, address=factory.address, city=factory.city,
                                  country=factory.country, unlocode=factory.unlocode, latitude=factory.latitude,
                                  longitude=factory.longitude, registry_id=factory.registry_id, contact=factory.contact),
        processes=[proc], shipments=shipments, settings=settings)

    docs = db.scalars(select(Document).where(Document.factory_id == factory.id, Document.year == year)).all()
    used_docs = {dp.document_id for dp in dps if dp.document_id}
    unreviewed = [d.file_name for d in docs if d.id in used_docs and d.status == "needs_review"]
    unreviewed += [f"{dp.label or dp.name} ({dp.period or ''})" for dp in dps
                   if dp.needs_review and dp.document_id not in used_docs]
    files = []
    for d in docs:
        if d.id in used_docs and d.stored_path:
            p = Path(d.stored_path)
            if storage_root and not p.is_absolute():
                p = storage_root / p
            if p.exists():
                files.append(p)
    audit = [dict(at=a.at.isoformat(), user=a.user_label, action=a.action, entity=a.entity, entity_id=a.entity_id,
                  before=a.before, after=a.after, reason=a.reason)
             for a in db.scalars(select(AuditLog).where(AuditLog.factory_id == factory.id).order_by(AuditLog.at)).all()]
    return Assembled(inputs, notes, unreviewed, files, audit)
