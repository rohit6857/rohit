"""Database: users, factories (workspaces), documents, data points, supplier requests, reports, audit log.

SQLite by default (a file under the storage folder); set ``DATABASE_URL`` for Postgres, e.g.
``postgresql+psycopg://user:pass@host/cbam``.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class Factory(Base):
    """One installation = one workspace. Members see only factories they belong to."""

    __tablename__ = "factories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    operator: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    city: Mapped[str] = mapped_column(String(100), default="")
    country: Mapped[str] = mapped_column(String(100), default="India")
    unlocode: Mapped[str] = mapped_column(String(20), default="")
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    registry_id: Mapped[str] = mapped_column(String(100), default="")
    contact: Mapped[str] = mapped_column(String(200), default="")
    # what it makes and from what
    process_name: Mapped[str] = mapped_column(String(200), default="Reheating and hot rolling")
    route_description: Mapped[str] = mapped_column(String(300), default="Reheating + hot rolling of purchased billets")
    boundary_note: Mapped[str] = mapped_column(Text, default="Inside: reheating furnace, rolling mill, quenching, "
                                                              "cooling bed. Outside: DG sets, transport, office.")
    alloy_note: Mapped[str] = mapped_column(String(300), default="")
    goods: Mapped[list[Any]] = mapped_column(JSON, default=lambda: [{"cn_code": "72142000", "description": "TMT rebar"}])
    precursors: Mapped[list[Any]] = mapped_column(JSON, default=lambda: [
        {"name": "billet", "label": "Billets", "cn_code": "72071114", "country": "India"}])
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    members: Mapped[list["Membership"]] = relationship(back_populates="factory", cascade="all, delete-orphan")


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    factory_id: Mapped[int] = mapped_column(ForeignKey("factories.id"))
    role: Mapped[str] = mapped_column(String(20), default="editor")  # owner | editor | viewer
    user: Mapped[User] = relationship()
    factory: Mapped[Factory] = relationship(back_populates="members")


class YearSettings(Base):
    """Per factory and year: stock positions, price and rate choices."""

    __tablename__ = "year_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    factory_id: Mapped[int] = mapped_column(ForeignKey("factories.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    markup_on_precursor_defaults: Mapped[bool] = mapped_column(Boolean, default=True)
    certificate_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    certificate_price_note: Mapped[str] = mapped_column(String(300), default="")
    eur_inr: Mapped[float] = mapped_column(Float, default=100.0)
    eur_inr_note: Mapped[str] = mapped_column(String(300), default="")
    carbon_price_paid: Mapped[float] = mapped_column(Float, default=0.0)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    factory_id: Mapped[int] = mapped_column(ForeignKey("factories.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    file_name: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    mime_type: Mapped[str] = mapped_column(String(100), default="")
    doc_type: Mapped[str] = mapped_column(String(50), default="")
    status: Mapped[str] = mapped_column(String(30), default="uploaded")  # uploaded|extracting|needs_review|reviewed|failed|duplicate
    review_reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    extraction: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    uploaded_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    reviewed_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class DataPoint(Base):
    """One number used by the calculation, with the evidence it was read from."""

    __tablename__ = "data_points"
    id: Mapped[int] = mapped_column(primary_key=True)
    factory_id: Mapped[int] = mapped_column(ForeignKey("factories.id"), index=True)
    year: Mapped[int] = mapped_column(Integer, index=True)
    category: Mapped[str] = mapped_column(String(30))     # fuel | precursor | material | output | electricity | sale
    kind: Mapped[str] = mapped_column(String(30))         # purchase | opening | closing | ncv | production | consumption | shipment
    name: Mapped[str] = mapped_column(String(100))        # fuel type, precursor key, CN code
    label: Mapped[str] = mapped_column(String(300), default="")
    period: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20))
    basis: Mapped[str] = mapped_column(String(20), default="user")   # document | reviewed | user | supplier
    document_id: Mapped[Optional[int]] = mapped_column(ForeignKey("documents.id"), nullable=True)
    document_title: Mapped[str] = mapped_column(String(300), default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    field: Mapped[str] = mapped_column(String(200), default="")
    page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cell: Mapped[str] = mapped_column(String(50), default="")
    quote: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    original_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    source_note: Mapped[str] = mapped_column(String(300), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    document: Mapped[Optional[Document]] = relationship()


class SupplierRequest(Base):
    """A link sent to a precursor supplier (billet maker) to fill in its emissions data."""

    __tablename__ = "supplier_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    factory_id: Mapped[int] = mapped_column(ForeignKey("factories.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    precursor: Mapped[str] = mapped_column(String(100))
    supplier_name: Mapped[str] = mapped_column(String(200))
    supplier_contact: Mapped[str] = mapped_column(String(200), default="")
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="sent")   # sent | submitted | accepted | rejected
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    statement_path: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    submitted_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class Passport(Base):
    """A supplier's carbon passport: its emissions per tonne, shared by link and QR code.

    Shows emissions, route and verification status only. "Verified" here means the supplier named a
    verifier and uploaded the verification statement; the tool does not check the statement itself.
    """

    __tablename__ = "passports"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    installation_name: Mapped[str] = mapped_column(String(200), default="")
    operator: Mapped[str] = mapped_column(String(200), default="")
    city: Mapped[str] = mapped_column(String(100), default="")
    country: Mapped[str] = mapped_column(String(100), default="India")
    product: Mapped[str] = mapped_column(String(200), default="")
    cn_code: Mapped[str] = mapped_column(String(20), default="")
    production_route: Mapped[str] = mapped_column(String(10), default="")
    period: Mapped[str] = mapped_column(String(50), default="")
    see_direct: Mapped[float] = mapped_column(Float, default=0.0)
    see_indirect: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    verifier_name: Mapped[str] = mapped_column(String(200), default="")
    statement_ref: Mapped[str] = mapped_column(String(200), default="")
    verification_date: Mapped[str] = mapped_column(String(50), default="")
    statement_path: Mapped[str] = mapped_column(String(500), default="")
    statement_sha256: Mapped[str] = mapped_column(String(64), default="")
    contact: Mapped[str] = mapped_column(String(200), default="")
    show_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    customers_note: Mapped[str] = mapped_column(Text, default="")
    views: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)

    @property
    def verified(self) -> bool:
        return bool(self.verifier_name.strip() and self.statement_path)


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    factory_id: Mapped[int] = mapped_column(ForeignKey("factories.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(40))
    folder: Mapped[str] = mapped_column(String(500))
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    headline: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    factory_id: Mapped[Optional[int]] = mapped_column(ForeignKey("factories.id"), index=True, nullable=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    user_label: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    action: Mapped[str] = mapped_column(String(50))
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    before: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    after: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")


class Store:
    """Database engine plus the folder where uploaded files and reports live."""

    def __init__(self, storage: Optional[Path] = None, database_url: Optional[str] = None):
        self.storage = Path(storage or os.environ.get("CBAM_STORAGE", "data")).resolve()
        self.storage.mkdir(parents=True, exist_ok=True)
        url = database_url or os.environ.get("DATABASE_URL") or f"sqlite:///{self.storage / 'cbam.db'}"
        # Hosted Postgres (Neon, Render, Supabase) hands out postgres:// or postgresql:// URLs; use psycopg 3.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+psycopg://" + url[len(prefix):]
        kw = ({"connect_args": {"check_same_thread": False}} if url.startswith("sqlite")
              else {"pool_pre_ping": True, "pool_recycle": 300})   # free databases drop idle connections
        self.engine = create_engine(url, **kw)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self.Session()

    def factory_dir(self, factory_id: int) -> Path:
        d = self.storage / f"factory_{factory_id}"
        d.mkdir(parents=True, exist_ok=True)
        return d


def audit(db: Session, factory_id: Optional[int], user: Optional[User], action: str, entity: str,
          entity_id: Optional[int] = None, before: Optional[dict] = None, after: Optional[dict] = None,
          reason: str = "") -> None:
    db.add(AuditLog(factory_id=factory_id, user_id=user.id if user else None,
                    user_label=(user.email if user else "supplier link"), action=action, entity=entity,
                    entity_id=entity_id, before=before, after=after, reason=reason))


def get_or_create_year(db: Session, factory_id: int, year: int) -> YearSettings:
    ys = db.scalar(select(YearSettings).where(YearSettings.factory_id == factory_id, YearSettings.year == year))
    if ys is None:
        ys = YearSettings(factory_id=factory_id, year=year)
        db.add(ys)
        db.flush()
    return ys
