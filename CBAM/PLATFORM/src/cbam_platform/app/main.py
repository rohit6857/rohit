"""Web app: login, factory workspaces, upload, review, supplier form, savings dashboard, reports.

Run:  uvicorn cbam_platform.app.main:create_app --factory --reload
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from starlette.middleware.sessions import SessionMiddleware

from ..engine import SCENARIO_LABELS, SCENARIOS, calculate
from ..engine import reference as ref
from ..engine.calculate import CalculationError
from ..engine.checks import run_checks, summary
from ..engine.model import FuelStream, Good, Installation, ProcessMaterial, ProductionProcess, ReportInputs, Settings, v
from ..reports import generate_reports
from .assemble import assemble
from .db import (AuditLog, DataPoint, Document, Factory, Membership, Report, Store, SupplierRequest, User, audit,
                 get_or_create_year, now)
from .extraction import extractor_mode, run_extraction

HERE = Path(__file__).parent
DEFAULT_YEAR = 2026
MONTHS = [f"{m:02d}" for m in range(1, 13)]
UNITS = ["t", "kg", "kL", "L", "Sm3", "MWh", "kcal/kg", "GJ/t", "fraction"]


# --------------------------------------------------------------------------- passwords


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(got.hex(), h)
    except ValueError:
        return False


# --------------------------------------------------------------------------- app factory


def create_app(store: Optional[Store] = None, secret: Optional[str] = None, extractor=None) -> FastAPI:
    store = store or Store()
    app = FastAPI(title="CBAM reporting", docs_url=None, redoc_url=None)
    secret = secret or os.environ.get("CBAM_SECRET") or secrets.token_hex(32)
    app.add_middleware(SessionMiddleware, secret_key=secret,
                       same_site="lax", https_only=os.environ.get("CBAM_HTTPS_ONLY") == "1", max_age=60 * 60 * 12)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.globals.update(SCENARIO_LABELS=SCENARIO_LABELS, SCENARIOS=SCENARIOS, UNITS=UNITS, MONTHS=MONTHS)
    templates.env.filters["num"] = lambda x, d=2: "" if x is None else f"{x:,.{d}f}"
    from .account import invite_code, is_private
    templates.env.globals.update(invite_required=lambda: bool(invite_code()), private_site=is_private)
    app.state.store = store
    app.state.extractor = extractor

    # ------------------------------------------------------------------ helpers

    def db_dep():
        db = store.session()
        try:
            yield db
        finally:
            db.close()

    def csrf_token(request: Request) -> str:
        tok = request.session.get("csrf")
        if not tok:
            tok = secrets.token_urlsafe(24)
            request.session["csrf"] = tok
        return tok

    async def check_csrf(request: Request) -> None:
        if request.method == "POST":
            form = await request.form()
            if not hmac.compare_digest(str(form.get("csrf", "")), request.session.get("csrf", "-")):
                raise HTTPException(400, "Form expired. Go back, reload the page and try again.")

    def render(request: Request, name: str, **ctx) -> HTMLResponse:
        ctx.setdefault("user", None)
        return templates.TemplateResponse(request, name, {"csrf": csrf_token(request), **ctx})

    def optional_user(request: Request, db=Depends(db_dep)) -> Optional[User]:
        uid = request.session.get("uid")
        return db.get(User, uid) if uid else None

    def current_user(request: Request, db=Depends(db_dep)) -> User:
        uid = request.session.get("uid")
        user = db.get(User, uid) if uid else None
        if user is None:
            raise HTTPException(303, headers={"Location": "/login"})
        return user

    def membership(db, user: User, factory_id: int, write: bool = False) -> tuple[Factory, Membership]:
        m = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.factory_id == factory_id))
        if m is None:
            raise HTTPException(404, "Factory not found")
        if write and m.role == "viewer":
            raise HTTPException(403, "You can view this factory but not change it.")
        return m.factory, m

    def year_of(request: Request) -> int:
        try:
            return int(request.query_params.get("year") or request.session.get("year") or DEFAULT_YEAR)
        except ValueError:
            return DEFAULT_YEAR

    def back(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    @app.exception_handler(HTTPException)
    async def http_exc(request: Request, exc: HTTPException):
        if exc.status_code == 303:
            return RedirectResponse(exc.headers["Location"], status_code=303)
        resp = render(request, "error.html", status=exc.status_code, message=exc.detail)
        resp.status_code = exc.status_code
        return resp

    # ------------------------------------------------------------------ auth

    @app.get("/signup", response_class=HTMLResponse)
    def signup_form(request: Request):
        return render(request, "signup.html")

    @app.post("/signup", dependencies=[Depends(check_csrf)])
    def signup(request: Request, email: str = Form(...), name: str = Form(""), password: str = Form(...),
               invite: str = Form(""), db=Depends(db_dep)):
        from .account import invite_code
        if invite_code() and not hmac.compare_digest(invite.strip().encode(), invite_code().encode()):
            return render(request, "signup.html", error="The invite code is not right. Ask us for one.")
        email = email.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return render(request, "signup.html", error="Enter a valid email address.")
        if len(password) < 8:
            return render(request, "signup.html", error="Use at least 8 characters for the password.")
        if db.scalar(select(User).where(User.email == email)):
            return render(request, "signup.html", error="An account with this email already exists. Log in instead.")
        u = User(email=email, name=name.strip(), password_hash=hash_password(password))
        db.add(u)
        db.commit()
        request.session.clear()
        request.session["uid"] = u.id
        return back("/")

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request):
        return render(request, "login.html")

    @app.post("/login", dependencies=[Depends(check_csrf)])
    def login(request: Request, email: str = Form(...), password: str = Form(...), db=Depends(db_dep)):
        u = db.scalar(select(User).where(User.email == email.strip().lower()))
        if u is None or not check_password(password, u.password_hash):
            return render(request, "login.html", error="Email or password is wrong.")
        request.session.clear()
        request.session["uid"] = u.id
        return back("/")

    @app.post("/logout", dependencies=[Depends(check_csrf)])
    def logout(request: Request):
        request.session.clear()
        return back("/login")

    # ------------------------------------------------------------------ factories

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, user: Optional[User] = Depends(optional_user), db=Depends(db_dep)):
        if user is None:
            return render(request, "landing.html")
        ms = db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
        return render(request, "home.html", user=user, memberships=ms)

    @app.post("/factories", dependencies=[Depends(check_csrf)])
    def create_factory(request: Request, name: str = Form(...), city: str = Form(""), user: User = Depends(current_user),
                       db=Depends(db_dep)):
        f = Factory(name=name.strip(), city=city.strip())
        db.add(f)
        db.flush()
        db.add(Membership(user_id=user.id, factory_id=f.id, role="owner"))
        audit(db, f.id, user, "created", "factory", f.id, after={"name": f.name})
        db.commit()
        return back(f"/f/{f.id}/settings")

    def nav(request, factory, m, year, active):
        return dict(factory=factory, role=m.role, year=year, active=active)

    # ------------------------------------------------------------------ dashboard

    def compute(db, factory, year):
        asm = assemble(db, factory, year, store.storage)
        try:
            result = calculate(asm.inputs)
        except (CalculationError, ref.ReferenceError_) as e:
            return asm, None, [], str(e)
        checks = run_checks(asm.inputs, result, asm.unreviewed)
        return asm, result, checks, None

    def coverage(db, factory_id, year):
        rows = db.execute(select(DataPoint.category, DataPoint.name, DataPoint.period, func.count())
                          .where(DataPoint.factory_id == factory_id, DataPoint.year == year,
                                 DataPoint.excluded.is_(False), DataPoint.kind.in_(
                                     ["purchase", "production", "consumption", "shipment"]))
                          .group_by(DataPoint.category, DataPoint.name, DataPoint.period)).all()
        grid: dict[str, dict[str, int]] = {}
        for cat, name, period, n in rows:
            key = f"{cat}: {name}"
            grid.setdefault(key, {})
            if period and period.startswith(str(year)):
                grid[key][period[5:7]] = grid[key].get(period[5:7], 0) + n
        return grid

    @app.get("/f/{fid}", response_class=HTMLResponse)
    def dashboard(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        request.session["year"] = year
        asm, result, checks, error = compute(db, factory, year)
        ctx = nav(request, factory, m, year, "dashboard")
        shipped = {}
        for sh in asm.inputs.shipments:
            shipped[sh.cn_code] = shipped.get(sh.cn_code, 0) + sh.tonnes
        order = {"error": 0, "warning": 1, "info": 2, "pass": 3}
        return render(request, "dashboard.html", user=user, **ctx, result=result, error=error, notes=asm.notes,
                      checks=sorted(checks, key=lambda c: order[c.severity]), check_summary=summary(checks),
                      coverage=coverage(db, fid, year), shipped=shipped, extractor=extractor_mode())

    @app.get("/f/{fid}/trace", response_class=HTMLResponse)
    def trace(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        asm, result, checks, error = compute(db, factory, year)
        return render(request, "trace.html", user=user, **nav(request, factory, m, year, "dashboard"), result=result,
                      error=error)

    # ------------------------------------------------------------------ settings and members

    @app.get("/f/{fid}/settings", response_class=HTMLResponse)
    def settings_page(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        ys = get_or_create_year(db, fid, year)
        db.commit()
        return render(request, "settings.html", user=user, **nav(request, factory, m, year, "settings"), ys=ys,
                      members=factory.members, fuels=sorted(ref.rules()["fuels"].keys() - {"_source"}))

    @app.post("/f/{fid}/settings", dependencies=[Depends(check_csrf)])
    async def save_settings(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid, write=True)
        form = await request.form()
        before = {k: getattr(factory, k) for k in ("name", "operator", "address", "city", "country", "unlocode")}
        for k in ("name", "operator", "address", "city", "country", "unlocode", "registry_id", "contact", "process_name",
                  "route_description", "boundary_note", "alloy_note"):
            if k in form:
                setattr(factory, k, str(form[k]).strip())
        for k in ("latitude", "longitude"):
            factory.__setattr__(k, float(form[k]) if form.get(k) else None)
        goods = []
        for cn, desc in zip(form.getlist("good_cn"), form.getlist("good_desc")):
            if cn.strip():
                goods.append({"cn_code": ref.clean_cn(cn), "description": desc.strip()})
        precs = []
        for key, label, cn, country in zip(form.getlist("prec_name"), form.getlist("prec_label"), form.getlist("prec_cn"),
                                           form.getlist("prec_country")):
            if key.strip() and cn.strip():
                precs.append({"name": key.strip(), "label": label.strip() or key.strip(), "cn_code": ref.clean_cn(cn),
                              "country": country.strip() or "India"})
        errors = []
        for g in goods:
            try:
                ref.find_default(factory.country or "India", g["cn_code"])
                ref.benchmark_rows(g["cn_code"])
            except ref.ReferenceError_ as e:
                errors.append(str(e))
        for p in precs:
            try:
                ref.find_default(p["country"], p["cn_code"])
            except ref.ReferenceError_ as e:
                errors.append(str(e))
        factory.goods = goods
        factory.precursors = precs
        year = int(form.get("year") or DEFAULT_YEAR)
        ys = get_or_create_year(db, fid, year)
        ys.markup_on_precursor_defaults = form.get("markup_on_precursor_defaults") == "1"
        ys.certificate_price = float(form["certificate_price"]) if form.get("certificate_price") else None
        ys.certificate_price_note = str(form.get("certificate_price_note", ""))
        ys.eur_inr = float(form.get("eur_inr") or 100)
        ys.eur_inr_note = str(form.get("eur_inr_note", ""))
        ys.carbon_price_paid = float(form.get("carbon_price_paid") or 0)
        audit(db, fid, user, "updated", "settings", fid, before=before,
              after={k: getattr(factory, k) for k in before} | {"goods": goods, "precursors": precs})
        db.commit()
        if errors:
            return render(request, "settings.html", user=user, **nav(request, factory, m, year, "settings"), ys=ys,
                          members=factory.members, error=" ".join(errors),
                          fuels=sorted(ref.rules()["fuels"].keys() - {"_source"}))
        return back(f"/f/{fid}/settings?year={year}&saved=1")

    @app.post("/f/{fid}/members", dependencies=[Depends(check_csrf)])
    def add_member(request: Request, fid: int, email: str = Form(...), role: str = Form("editor"),
                   user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        if m.role != "owner":
            raise HTTPException(403, "Only the owner can add people.")
        other = db.scalar(select(User).where(User.email == email.strip().lower()))
        if other is None:
            raise HTTPException(404, "No account with that email. Ask them to sign up first.")
        if role not in ("owner", "editor", "viewer"):
            role = "viewer"
        if not db.scalar(select(Membership).where(Membership.user_id == other.id, Membership.factory_id == fid)):
            db.add(Membership(user_id=other.id, factory_id=fid, role=role))
            audit(db, fid, user, "added member", "membership", other.id, after={"email": other.email, "role": role})
            db.commit()
        return back(f"/f/{fid}/settings")

    # ------------------------------------------------------------------ documents

    @app.get("/f/{fid}/documents", response_class=HTMLResponse)
    def documents(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        docs = db.scalars(select(Document).where(Document.factory_id == fid, Document.year == year)
                          .order_by(Document.uploaded_at.desc())).all()
        return render(request, "documents.html", user=user, **nav(request, factory, m, year, "documents"), docs=docs,
                      extractor=extractor_mode())

    @app.post("/f/{fid}/documents", dependencies=[Depends(check_csrf)])
    async def upload(request: Request, fid: int, background: BackgroundTasks, files: list[UploadFile] = File(...),
                     user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid, write=True)
        form = await request.form()
        year = int(form.get("year") or DEFAULT_YEAR)
        folder = store.factory_dir(fid) / "documents"
        folder.mkdir(exist_ok=True)
        new_ids = []
        for up in files:
            data = await up.read()
            if not data:
                continue
            if len(data) > 25 * 1024 * 1024:
                raise HTTPException(413, f"{up.filename} is larger than 25 MB.")
            sha = hashlib.sha256(data).hexdigest()
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(up.filename or "upload").name)[-120:]
            dup = db.scalar(select(Document).where(Document.factory_id == fid, Document.sha256 == sha))
            path = folder / f"{sha[:12]}__{safe}"
            path.write_bytes(data)
            d = Document(factory_id=fid, year=year, file_name=safe, stored_path=str(path.relative_to(store.storage)),
                         sha256=sha, mime_type=up.content_type or "", uploaded_by=user.id,
                         status="duplicate" if dup else "uploaded",
                         error=f"Same file as '{dup.file_name}' uploaded on {dup.uploaded_at:%d %b %Y}." if dup else "")
            db.add(d)
            db.flush()
            audit(db, fid, user, "uploaded", "document", d.id, after={"file": safe, "sha256": sha})
            if not dup:
                new_ids.append(d.id)
        db.commit()
        for i in new_ids:
            background.add_task(run_extraction, store, i, app.state.extractor)
        return back(f"/f/{fid}/documents?year={year}")

    @app.post("/f/{fid}/documents/{did}/extract", dependencies=[Depends(check_csrf)])
    def re_extract(fid: int, did: int, background: BackgroundTasks, user: User = Depends(current_user),
                   db=Depends(db_dep)):
        membership(db, user, fid, write=True)
        background.add_task(run_extraction, store, did, app.state.extractor)
        return back(f"/f/{fid}/documents/{did}")

    @app.get("/f/{fid}/documents/{did}/file")
    def document_file(fid: int, did: int, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid)
        d = db.get(Document, did)
        if d is None or d.factory_id != fid:
            raise HTTPException(404, "Document not found")
        return FileResponse(store.storage / d.stored_path, filename=d.file_name,
                            content_disposition_type="inline")

    @app.get("/f/{fid}/documents/{did}", response_class=HTMLResponse)
    def review(request: Request, fid: int, did: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        d = db.get(Document, did)
        if d is None or d.factory_id != fid:
            raise HTTPException(404, "Document not found")
        dps = db.scalars(select(DataPoint).where(DataPoint.document_id == did).order_by(DataPoint.id)).all()
        fields = (d.extraction or {}).get("fields") or []
        issues = (d.extraction or {}).get("issues") or []
        return render(request, "review.html", user=user, **nav(request, factory, m, d.year, "documents"), doc=d, dps=dps,
                      fields=fields, issues=issues, categories=CATEGORIES)

    @app.post("/f/{fid}/documents/{did}/confirm", dependencies=[Depends(check_csrf)])
    def confirm(fid: int, did: int, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid, write=True)
        d = db.get(Document, did)
        if d is None or d.factory_id != fid:
            raise HTTPException(404, "Document not found")
        for dp in db.scalars(select(DataPoint).where(DataPoint.document_id == did)).all():
            dp.needs_review = False
        d.status = "reviewed"
        d.reviewed_by = user.id
        d.reviewed_at = now()
        audit(db, fid, user, "confirmed", "document", did, reason="values checked against the document")
        db.commit()
        return back(f"/f/{fid}/documents?year={d.year}")

    # ------------------------------------------------------------------ data points

    @app.get("/f/{fid}/data", response_class=HTMLResponse)
    def data_page(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        dps = db.scalars(select(DataPoint).where(DataPoint.factory_id == fid, DataPoint.year == year)
                         .order_by(DataPoint.category, DataPoint.name, DataPoint.kind, DataPoint.period)).all()
        return render(request, "data.html", user=user, **nav(request, factory, m, year, "data"), dps=dps,
                      categories=CATEGORIES, fuels=sorted(ref.rules()["fuels"].keys() - {"_source"}))

    @app.post("/f/{fid}/data", dependencies=[Depends(check_csrf)])
    def add_data(fid: int, year: int = Form(...), category: str = Form(...), kind: str = Form(...), name: str = Form(...),
                 period: str = Form(""), value: float = Form(...), unit: str = Form(...), label: str = Form(""),
                 source_note: str = Form(""), extra_is_eu: str = Form(""), extra_buyer: str = Form(""),
                 user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid, write=True)
        if category not in CATEGORIES or kind not in CATEGORIES[category]:
            raise HTTPException(400, "Unknown category or kind.")
        if period and not re.fullmatch(r"\d{4}-\d{2}", period):
            raise HTTPException(400, "Month must look like 2026-03.")
        dp = DataPoint(factory_id=fid, year=year, category=category, kind=kind, name=name.strip(), period=period or None,
                       value=value, unit=unit, label=label or name, basis="user", source_note=source_note.strip(),
                       extra={"is_eu": extra_is_eu == "1", "buyer": extra_buyer} if category == "sale" else {})
        db.add(dp)
        db.flush()
        audit(db, fid, user, "added", "data_point", dp.id, after=_dp_dict(dp))
        db.commit()
        return back(f"/f/{fid}/data?year={year}")

    @app.post("/f/{fid}/data/{dpid}", dependencies=[Depends(check_csrf)])
    def edit_data(request: Request, fid: int, dpid: int, value: float = Form(...), unit: str = Form(...),
                  period: str = Form(""), name: str = Form(...), excluded: str = Form(""), reason: str = Form(""),
                  next_url: str = Form(""), user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid, write=True)
        dp = db.get(DataPoint, dpid)
        if dp is None or dp.factory_id != fid:
            raise HTTPException(404, "Value not found")
        before = _dp_dict(dp)
        changed = (abs(value - dp.value) > 1e-12 or unit != dp.unit or (period or None) != dp.period or name != dp.name
                   or (excluded == "1") != dp.excluded)
        if changed and dp.basis in ("document", "reviewed") and not reason.strip():
            raise HTTPException(400, "Say why you changed a value read from a document (the verifier will ask).")
        if changed:
            if dp.original_value is None and dp.basis == "document":
                dp.original_value = dp.value
            dp.value, dp.unit, dp.period, dp.name, dp.excluded = value, unit, period or None, name, excluded == "1"
            if dp.basis == "document":
                dp.basis = "reviewed"
            dp.note = (dp.note + " | " if dp.note else "") + f"changed by {user.email}: {reason.strip()}"
        dp.needs_review = False
        audit(db, fid, user, "edited" if changed else "confirmed", "data_point", dpid, before=before, after=_dp_dict(dp),
              reason=reason.strip())
        db.commit()
        url = next_url if next_url.startswith(f"/f/{fid}/") else f"/f/{fid}/data?year={dp.year}"
        return back(url)

    # ------------------------------------------------------------------ suppliers

    @app.get("/f/{fid}/suppliers", response_class=HTMLResponse)
    def suppliers(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        reqs = db.scalars(select(SupplierRequest).where(SupplierRequest.factory_id == fid, SupplierRequest.year == year)
                          .order_by(SupplierRequest.created_at.desc())).all()
        return render(request, "suppliers.html", user=user, **nav(request, factory, m, year, "suppliers"), reqs=reqs,
                      base_url=str(request.base_url).rstrip("/"))

    @app.post("/f/{fid}/suppliers", dependencies=[Depends(check_csrf)])
    def new_supplier_request(fid: int, year: int = Form(...), precursor: str = Form(...), supplier_name: str = Form(...),
                             supplier_contact: str = Form(""), user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid, write=True)
        if precursor not in {p["name"] for p in factory.precursors or []}:
            raise HTTPException(400, "Set up this precursor in settings first.")
        r = SupplierRequest(factory_id=fid, year=year, precursor=precursor, supplier_name=supplier_name.strip(),
                            supplier_contact=supplier_contact.strip(), token=secrets.token_urlsafe(24))
        db.add(r)
        db.flush()
        audit(db, fid, user, "created", "supplier_request", r.id, after={"supplier": r.supplier_name})
        db.commit()
        return back(f"/f/{fid}/suppliers?year={year}")

    @app.post("/f/{fid}/suppliers/{rid}/{decision}", dependencies=[Depends(check_csrf)])
    def decide_supplier(fid: int, rid: int, decision: str, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid, write=True)
        r = db.get(SupplierRequest, rid)
        if r is None or r.factory_id != fid or decision not in ("accept", "reject"):
            raise HTTPException(404, "Request not found")
        if decision == "accept" and r.status != "submitted":
            raise HTTPException(400, "Nothing submitted yet.")
        if decision == "accept":
            for other in db.scalars(select(SupplierRequest).where(
                    SupplierRequest.factory_id == fid, SupplierRequest.year == r.year,
                    SupplierRequest.precursor == r.precursor, SupplierRequest.status == "accepted")).all():
                other.status = "superseded"
        r.status = "accepted" if decision == "accept" else "rejected"
        audit(db, fid, user, decision, "supplier_request", rid, after=r.data)
        db.commit()
        return back(f"/f/{fid}/suppliers?year={r.year}")

    @app.get("/f/{fid}/suppliers/{rid}/statement")
    def supplier_statement(fid: int, rid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid)
        r = db.get(SupplierRequest, rid)
        if r is None or r.factory_id != fid or not r.statement_path:
            raise HTTPException(404, "No statement uploaded")
        return FileResponse(store.storage / r.statement_path, content_disposition_type="inline")

    # public supplier form (no login, unguessable token)

    def _supplier_req(db, token: str) -> SupplierRequest:
        r = db.scalar(select(SupplierRequest).where(SupplierRequest.token == token))
        if r is None or r.status in ("rejected", "superseded"):
            raise HTTPException(404, "This link is not valid any more. Ask your customer for a new one.")
        return r

    @app.get("/s/{token}", response_class=HTMLResponse)
    def supplier_form(request: Request, token: str, db=Depends(db_dep)):
        r = _supplier_req(db, token)
        factory = db.get(Factory, r.factory_id)
        pc = next((p for p in factory.precursors if p["name"] == r.precursor), {})
        return render(request, "supplier_form.html", req=r, customer=factory, precursor=pc, d=r.data or {},
                      computed=None)

    @app.post("/s/{token}", dependencies=[Depends(check_csrf)])
    async def supplier_submit(request: Request, token: str, db=Depends(db_dep)):
        r = _supplier_req(db, token)
        if r.status == "accepted":
            raise HTTPException(400, "Your customer has already accepted this data. Ask them for a new link to change it.")
        factory = db.get(Factory, r.factory_id)
        pc = next((p for p in factory.precursors if p["name"] == r.precursor), {})
        form = await request.form()
        d = {k: str(form.get(k, "")).strip() for k in SUPPLIER_FIELDS}
        d["verified"] = form.get("verified") == "1"
        computed = None
        error = None
        mode = form.get("mode") or "send"
        if mode == "calculate" or (not d.get("see_direct") and d.get("billets_t")):
            try:
                computed = supplier_see_from_raw(d, pc.get("cn_code", "72071114"), r.year)
                d["see_direct"] = f"{computed['see']:.6f}"
                d["calculation"] = computed["explain"]
            except (ValueError, CalculationError, ref.ReferenceError_) as e:
                error = str(e)
        try:
            see = float(d.get("see_direct") or "nan")
            if not (0 <= see < 20):
                raise ValueError
        except ValueError:
            error = error or "Enter the specific embedded emissions (tCO2e per tonne), or fill in the data to work it out."
        up = form.get("statement")
        if up is not None and getattr(up, "filename", ""):
            data = await up.read()
            if len(data) > 15 * 1024 * 1024:
                error = "The statement file is larger than 15 MB."
            elif data:
                folder = store.factory_dir(r.factory_id) / "supplier"
                folder.mkdir(exist_ok=True)
                p = folder / f"{r.id}_{hashlib.sha256(data).hexdigest()[:12]}.pdf"
                p.write_bytes(data)
                r.statement_path = str(p.relative_to(store.storage))
                db.commit()
        if error or mode == "calculate":
            return render(request, "supplier_form.html", req=r, customer=factory, precursor=pc, d=d, computed=computed,
                          error=error)
        r.data = d
        r.status = "submitted"
        r.submitted_at = now()
        audit(db, r.factory_id, None, "submitted", "supplier_request", r.id, after=d)
        db.commit()
        return render(request, "supplier_done.html", req=r, customer=factory, d=d)

    # ------------------------------------------------------------------ reports

    @app.get("/f/{fid}/reports", response_class=HTMLResponse)
    def reports_page(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        reps = db.scalars(select(Report).where(Report.factory_id == fid, Report.year == year)
                          .order_by(Report.created_at.desc())).all()
        log = db.scalars(select(AuditLog).where(AuditLog.factory_id == fid).order_by(AuditLog.at.desc()).limit(30)).all()
        return render(request, "reports.html", user=user, **nav(request, factory, m, year, "reports"), reports=reps, log=log)

    @app.post("/f/{fid}/reports", dependencies=[Depends(check_csrf)])
    def make_report(fid: int, year: int = Form(...), user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid, write=True)
        asm = assemble(db, factory, year, store.storage)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        folder = store.factory_dir(fid) / "reports" / f"{year}_{stamp}"
        try:
            rs = generate_reports(asm.inputs, folder, documents=asm.documents, audit_log=asm.audit,
                                  unreviewed_documents=asm.unreviewed, stem=f"cbam_{year}")
        except (CalculationError, ref.ReferenceError_) as e:
            raise HTTPException(400, f"Cannot calculate yet: {e}")
        head = {}
        for p in rs.result.processes:
            for cn, sc in p.scenarios.items():
                head[cn] = {s: {"see": sc[s].see.value, "eur_t": sc[s].cost_eur_per_t.value} for s in sc}
        rep = Report(factory_id=fid, year=year, created_by=user.id, status=rs.manifest["status"],
                     folder=str(folder.relative_to(store.storage)), checks=summary(rs.checks), headline=head)
        db.add(rep)
        db.flush()
        audit(db, fid, user, "generated", "report", rep.id, after={"status": rep.status, "checks": rep.checks})
        db.commit()
        return back(f"/f/{fid}/reports?year={year}")

    @app.get("/f/{fid}/reports/{rid}/{kind}")
    def download(fid: int, rid: int, kind: str, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid)
        rep = db.get(Report, rid)
        if rep is None or rep.factory_id != fid:
            raise HTTPException(404, "Report not found")
        names = {"xlsx": f"cbam_{rep.year}_communication.xlsx", "pdf": f"cbam_{rep.year}_summary.pdf",
                 "zip": f"cbam_{rep.year}_evidence_pack.zip"}
        if kind not in names:
            raise HTTPException(404, "Unknown file")
        return FileResponse(store.storage / rep.folder / names[kind], filename=names[kind])

    from types import SimpleNamespace
    from . import account
    from .product import register
    account.register(app, SimpleNamespace(render=render, db_dep=db_dep, store=store, secret=secret,
                                          hash_password=hash_password, check_csrf=check_csrf, back=back))
    register(app, SimpleNamespace(render=render, db_dep=db_dep, current_user=current_user, optional_user=optional_user,
                                  check_csrf=check_csrf, membership=membership, nav=nav, year_of=year_of, store=store,
                                  back=back))
    return app


CATEGORIES = {
    "fuel": ["purchase", "opening", "closing", "ncv"],
    "precursor": ["purchase", "opening", "closing"],
    "carbon": ["purchase", "opening", "closing", "carbon_fraction"],
    "output": ["production"],
    "electricity": ["consumption"],
    "sale": ["shipment"],
    "material": ["purchase"],
}

SUPPLIER_FIELDS = [
    "installation_name", "address", "country", "production_route", "see_direct", "verifier_name", "statement_ref",
    "verification_date", "scrap_t_per_t", "pre_consumer_share", "crude_steel_installation", "sefa_benchmark",
    # raw data for the 'work it out' mode
    "billets_t", "scrap_t", "dri_t", "dri_see", "pig_iron_t", "pig_iron_see", "lpg_t", "coal_t", "coal_ncv_kcal",
    "furnace_oil_kl", "carburiser_t", "carburiser_c", "electrodes_t", "electrodes_c", "electricity_kwh",
]


def _dp_dict(dp: DataPoint) -> dict:
    return dict(category=dp.category, kind=dp.kind, name=dp.name, period=dp.period, value=dp.value, unit=dp.unit,
                basis=dp.basis, excluded=dp.excluded)


def supplier_see_from_raw(d: dict, cn_code: str, year: int) -> dict:
    """Work out a melting shop's billet SEE from its annual totals, with the same engine."""
    def f(k, default=0.0):
        x = d.get(k)
        return float(x) if x not in (None, "") else default
    if f("billets_t") <= 0:
        raise ValueError("Enter the tonnes of billets produced in the year.")
    src = "entered by the supplier"
    fuels = []
    if f("lpg_t"):
        fuels.append(FuelStream(fuel_type="lpg", purchases=[v(f("lpg_t"), "t", source=src)]))
    if f("coal_t"):
        fuels.append(FuelStream(fuel_type="coal", purchases=[v(f("coal_t"), "t", source=src)],
                                ncv_lab=[v(f("coal_ncv_kcal"), "kcal/kg", source=src)] if f("coal_ncv_kcal") else []))
    if f("furnace_oil_kl"):
        fuels.append(FuelStream(fuel_type="furnace_oil", purchases=[v(f("furnace_oil_kl"), "kL", source=src)]))
    mats = []
    if f("carburiser_t"):
        mats.append(ProcessMaterial(name="Carburiser", purchases=[v(f("carburiser_t"), "t", source=src)],
                                    carbon_fraction=v(f("carburiser_c", 0.98), "fraction", source=src)))
    if f("electrodes_t"):
        mats.append(ProcessMaterial(name="Electrodes", purchases=[v(f("electrodes_t"), "t", source=src)],
                                    carbon_fraction=v(f("electrodes_c", 0.99), "fraction", source=src)))
    # only the SEE is used from this run; the route just lets the engine pick a benchmark for its cost figures
    proc = ProductionProcess(name="Melting and casting", aggregated_category="Crude steel",
                             own_route=d.get("production_route") or "C",
                             goods=[Good(cn_code=cn_code, production=[v(f("billets_t"), "t", source=src)])],
                             fuels=fuels, process_materials=mats)
    inputs = ReportInputs(installation=Installation(name=d.get("installation_name") or "supplier"), processes=[proc],
                          settings=Settings(year=year, certificate_price=v(80, "EUR/tCO2e", source="n/a")))
    res = calculate(inputs).processes[0]
    ae = res.own_specific.value
    prec = 0.0
    lines = [f"Own direct emissions: {res.attributed_emissions.value:,.2f} tCO2 / {f('billets_t'):,.0f} t = {ae:.4f} tCO2/t"]
    for k, label in (("dri", "DRI / sponge iron"), ("pig_iron", "Pig iron")):
        if f(f"{k}_t"):
            if not f(f"{k}_see"):
                raise ValueError(f"Enter the embedded emissions of the {label} you used (from its supplier, or the EU default).")
            add = f(f"{k}_t") / f("billets_t") * f(f"{k}_see")
            prec += add
            lines.append(f"{label}: {f(f'{k}_t'):,.0f} t x {f(f'{k}_see')} / {f('billets_t'):,.0f} t = {add:.4f} tCO2e/t")
    see = ae + prec
    lines.append(f"Specific embedded emissions of billets = {see:.4f} tCO2e/t")
    if f("scrap_t") and not d.get("scrap_t_per_t"):
        d["scrap_t_per_t"] = f"{f('scrap_t') / f('billets_t'):.4f}"
    return {"see": see, "explain": "\n".join(lines)}

