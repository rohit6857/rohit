"""The customer-facing product around the reporting workspace.

* ``/check``        free CBAM cost check for any CBAM good, no login, shareable link (WhatsApp)
* ``/rules``        every EU rule the tool applies, in plain words, with its legal source
* ``/passports``    supplier carbon passport: a billet maker enters its emissions once and shares a link and
                    QR code; ``/p/{token}`` is the public page, costs and production stay private
* ``/f/{id}/quote`` order quote: the buyer's CBAM bill on one order, the exporter's lowest acceptable price,
                    the buyer statement PDF with contract wording
* ``/f/{id}/energy``energy savings finder on the factory's electricity bills
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import secrets
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from sqlalchemy import select

from ..engine import goods
from ..engine import reference as ref
from ..engine.calculate import CalculationError, calculate
from .assemble import assemble
from .db import Passport, SupplierRequest, User, audit, now

QUARTERS = [f"{y}-Q{q}" for y in (2026, 2027, 2028) for q in (1, 2, 3, 4)]


def _f(x) -> Optional[float]:
    if x in (None, ""):
        return None
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        raise HTTPException(400, f"'{x}' is not a number.")


def qr_svg(text: str) -> str:
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def whatsapp_link(text: str) -> str:
    return "https://wa.me/?text=" + urllib.parse.quote(text)


def register(app: FastAPI, h: SimpleNamespace) -> None:
    render, db_dep, current_user, optional_user = h.render, h.db_dep, h.current_user, h.optional_user
    check_csrf, membership, nav, year_of, store, back = h.check_csrf, h.membership, h.nav, h.year_of, h.store, h.back

    # ------------------------------------------------------------------ free cost check

    @app.get("/api/goods")
    def api_goods(q: str = ""):
        return JSONResponse(goods.search_goods(q, limit=20))

    @app.get("/api/routes")
    def api_routes(cn: str = ""):
        return JSONResponse(goods.routes_for(cn))

    @app.get("/check", response_class=HTMLResponse)
    def check(request: Request, user: Optional[User] = Depends(optional_user)):
        p = request.query_params
        form = {k: p.get(k, "") for k in ("cn", "t", "country", "year", "quarter", "see", "see_ind", "route",
                                          "verified", "cpp", "price", "annual")}
        form["country"] = form["country"] or "India"
        form["quarter"] = form["quarter"] or "2027-Q1"
        est, error, path, share = None, None, None, None
        if form["cn"]:
            try:
                quarter = form["quarter"]
                est = goods.estimate(
                    form["cn"], _f(form["t"]) or 0, form["country"], int(quarter[:4]), quarter,
                    price=_f(form["price"]), actual_direct=_f(form["see"]), actual_indirect=_f(form["see_ind"]),
                    actual_route=form["route"] or None, actual_verified=form["verified"] == "1",
                    carbon_price_paid=_f(form["cpp"]) or 0.0, annual_tonnes_all_goods=_f(form["annual"]))
                path = goods.cost_path(est)
                url = str(request.url)
                msg = (f"CBAM cost check: {est.tonnes:,.0f} t of CN {est.cn_code} from {est.country}, imported "
                       f"{est.quarter}. EU buyer pays about EUR {est.defaults.cost_total:,.0f} with EU default values")
                if est.actual:
                    msg += f", EUR {est.actual.cost_total:,.0f} with the factory's own data"
                share = whatsapp_link(msg + f". Working: {url}")
            except (goods.EstimateError, ref.ReferenceError_) as e:
                error = str(e)
        return render(request, "check.html", user=user, form=form, est=est, error=error, path=path, share=share,
                      countries=goods.countries(), quarters=QUARTERS,
                      routes=goods.routes_for(form["cn"]) if form["cn"] else [])

    @app.get("/rules", response_class=HTMLResponse)
    def rules_page(request: Request, user: Optional[User] = Depends(optional_user)):
        return render(request, "rules.html", user=user, r=ref.rules(), src=ref.sources(), routes=goods.ROUTE_LABELS)

    # ------------------------------------------------------------------ supplier carbon passport

    PASSPORT_FIELDS = ["installation_name", "operator", "city", "country", "product", "cn_code", "production_route",
                       "period", "verifier_name", "statement_ref", "verification_date", "contact", "customers_note"]

    def _own_passport(db, user: User, pid: int) -> Passport:
        p = db.get(Passport, pid)
        if p is None or p.owner_id != user.id:
            raise HTTPException(404, "Passport not found")
        return p

    def _fill_passport(p: Passport, form) -> None:
        for k in PASSPORT_FIELDS:
            setattr(p, k, str(form.get(k, "") or "").strip())
        p.cn_code = ref.clean_cn(p.cn_code)
        see = _f(form.get("see_direct"))
        if see is None or see < 0:
            raise HTTPException(400, "Enter the specific embedded emissions (tCO2e per tonne), 0 or more.")
        p.see_direct = see
        p.see_indirect = _f(form.get("see_indirect"))
        p.show_contact = form.get("show_contact") == "1"
        p.updated_at = now()

    @app.get("/passports", response_class=HTMLResponse)
    def passports(request: Request, user: User = Depends(current_user), db=Depends(db_dep)):
        mine = db.scalars(select(Passport).where(Passport.owner_id == user.id).order_by(Passport.created_at)).all()
        return render(request, "passports.html", user=user, passports=mine, base_url=str(request.base_url).rstrip("/"),
                      routes=goods.ROUTE_LABELS)

    @app.post("/passports", dependencies=[Depends(check_csrf)])
    async def create_passport(request: Request, user: User = Depends(current_user), db=Depends(db_dep)):
        form = await request.form()
        p = Passport(owner_id=user.id, token=secrets.token_urlsafe(9))
        _fill_passport(p, form)
        db.add(p)
        db.flush()
        await _save_statement(p, form.get("statement"))
        audit(db, None, user, "created", "passport", p.id, after={"see": p.see_direct})
        db.commit()
        return back(f"/passports#p{p.id}")

    async def _save_statement(p: Passport, up) -> None:
        if up is None or not getattr(up, "filename", ""):
            return
        data = await up.read()
        if len(data) > 15 * 1024 * 1024:
            raise HTTPException(400, "The statement file is larger than 15 MB.")
        if data:
            folder = store.storage / "passports"
            folder.mkdir(exist_ok=True)
            path = folder / f"{p.id}_{hashlib.sha256(data).hexdigest()[:12]}.pdf"
            path.write_bytes(data)
            p.statement_path = str(path.relative_to(store.storage))
            p.statement_sha256 = hashlib.sha256(data).hexdigest()

    @app.post("/passports/{pid}", dependencies=[Depends(check_csrf)])
    async def update_passport(request: Request, pid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        p = _own_passport(db, user, pid)
        form = await request.form()
        if form.get("action") == "delete":
            p.active = False
        else:
            before = {"see": p.see_direct, "verifier": p.verifier_name}
            _fill_passport(p, form)
            await _save_statement(p, form.get("statement"))
            audit(db, None, user, "updated", "passport", p.id, before=before,
                  after={"see": p.see_direct, "verifier": p.verifier_name})
        db.commit()
        return back(f"/passports#p{p.id}")

    def _public_passport(db, token: str) -> Passport:
        p = db.scalar(select(Passport).where(Passport.token == token))
        if p is None or not p.active:
            raise HTTPException(404, "This passport link is not valid. Ask the supplier for a new one.")
        return p

    def _passport_view(p: Passport) -> dict:
        """What the public page may show: emissions, route, verification; never costs or production."""
        est = None
        if p.cn_code:
            try:
                est = goods.estimate(p.cn_code, 1.0, p.country or "India", 2027, "2027-Q1",
                                     actual_direct=p.see_direct, actual_indirect=p.see_indirect,
                                     actual_route=p.production_route or None, actual_verified=p.verified)
            except (goods.EstimateError, ref.ReferenceError_):
                est = None
        return {"est": est, "status": "verified" if p.verified else "self-declared"}

    @app.get("/p/{token}", response_class=HTMLResponse)
    def passport_public(request: Request, token: str, user: Optional[User] = Depends(optional_user),
                        db=Depends(db_dep)):
        p = _public_passport(db, token)
        p.views = (p.views or 0) + 1
        db.commit()
        url = str(request.url_for("passport_public", token=token))
        share = whatsapp_link(f"Carbon passport of {p.installation_name}: {p.see_direct:.3f} tCO2e per tonne of "
                              f"{p.product or 'product'} ({'verification statement on file' if p.verified else 'self-declared'}). {url}")
        return render(request, "passport_public.html", user=user, p=p, url=url, share=share, **_passport_view(p),
                      route_label=goods.ROUTE_LABELS.get((p.production_route or "").strip("()"), ""))

    @app.get("/p/{token}/qr.svg")
    def passport_qr(request: Request, token: str, db=Depends(db_dep)):
        _public_passport(db, token)
        return Response(qr_svg(str(request.url_for("passport_public", token=token))), media_type="image/svg+xml")

    @app.get("/p/{token}/data.json")
    def passport_json(request: Request, token: str, db=Depends(db_dep)):
        p = _public_passport(db, token)
        return JSONResponse(passport_public_data(p, str(request.url_for("passport_public", token=token))))

    @app.post("/f/{fid}/suppliers/from-passport", dependencies=[Depends(check_csrf)])
    def use_passport(fid: int, year: int = Form(...), precursor: str = Form(...), link: str = Form(...),
                     user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid, write=True)
        if precursor not in {pc["name"] for pc in factory.precursors or []}:
            raise HTTPException(400, "Set up this precursor in settings first.")
        token = link.strip().rstrip("/").split("/p/")[-1].split("?")[0].split("/")[0]
        p = _public_passport(db, token)
        data = {"installation_name": p.installation_name, "address": p.city, "country": p.country or "India",
                "production_route": (p.production_route or "").strip("()"), "see_direct": f"{p.see_direct}",
                "verifier_name": p.verifier_name, "statement_ref": p.statement_ref,
                "verification_date": p.verification_date, "verified": p.verified,
                "calculation": f"From carbon passport /p/{p.token} (period {p.period or 'not stated'}); "
                               f"{'verification statement uploaded by the supplier' if p.verified else 'self-declared, not verified'}."}
        r = SupplierRequest(factory_id=fid, year=year, precursor=precursor, supplier_name=p.installation_name,
                            supplier_contact=p.contact if p.show_contact else "", token=secrets.token_urlsafe(24),
                            status="submitted", data=data, submitted_at=now(),
                            statement_path=p.statement_path or "")
        db.add(r)
        db.flush()
        audit(db, fid, user, "imported", "supplier_request", r.id, after={"passport": p.token, "see": p.see_direct})
        db.commit()
        return back(f"/f/{fid}/suppliers?year={year}")

    # ------------------------------------------------------------------ order quote

    def _quote_folder(fid: int) -> Path:
        d = store.factory_dir(fid) / "quotes"
        d.mkdir(exist_ok=True)
        return d

    @app.get("/f/{fid}/quote", response_class=HTMLResponse)
    def quote_form(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        year = year_of(request)
        price, src, _ = goods.certificate_price("2027-Q1")
        today = dt.date.today()
        defaults = dict(quote_ref=f"Q-{today:%Y%m%d}", buyer="", cn_code=(factory.goods or [{}])[0].get("cn_code", ""),
                        product=(factory.goods or [{}])[0].get("description", ""), tonnes="500", price="560",
                        incoterm="FOB Mundra", import_quarter="2027-Q1", floor="520", certificate_price=f"{price:.2f}",
                        see_ceiling="0.25", verification_by="", valid_days="14")
        past = sorted((p.name for p in _quote_folder(fid).iterdir() if p.is_dir()), reverse=True)[:10]
        return render(request, "quote.html", user=user, **nav(request, factory, m, year, "quote"), q=defaults,
                      quarters=QUARTERS, f=None, past=past, price_src=src)

    @app.post("/f/{fid}/quote", dependencies=[Depends(check_csrf)])
    async def quote_make(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        from ..reports.quote import QuoteInputs, build_buyer_statement, build_exporter_worksheet, figures
        factory, m = membership(db, user, fid, write=True)
        form = dict(await request.form())
        year = int(form.get("import_quarter", "2027-Q1")[:4])
        today = dt.date.today()
        err = None
        f = None
        stamp = None
        try:
            cert_price = _f(form.get("certificate_price")) or goods.certificate_price(form["import_quarter"])[0]
            q = QuoteInputs(
                quote_ref=form.get("quote_ref", "").strip() or f"Q-{today:%Y%m%d}", buyer=form.get("buyer", "").strip(),
                cn_code=ref.clean_cn(form.get("cn_code", "")), product=form.get("product", "").strip(),
                tonnes=_f(form.get("tonnes")) or 0, price_eur_per_t=_f(form.get("price")) or 0,
                incoterm=form.get("incoterm", "").strip(), import_quarter=form["import_quarter"],
                floor_eur_per_t=_f(form.get("floor")) or 0, certificate_price=cert_price,
                certificate_price_note=(f"EUR {cert_price:.2f} per certificate, used as the reference price for this "
                                        "estimate. 2027 imports are priced at the weekly average of EU ETS auctions."),
                see_ceiling=_f(form.get("see_ceiling")) or 0.25, verification_by=form.get("verification_by", ""),
                quote_date=today.strftime("%d %b %Y"),
                valid_until=(today + dt.timedelta(days=int(_f(form.get("valid_days")) or 14))).strftime("%d %b %Y"))
            if q.tonnes <= 0 or q.price_eur_per_t <= 0:
                raise ValueError("Enter the tonnes and your price per tonne.")
            data_year = int(form.get("data_year") or year_of(request))      # the year whose emissions data is used
            asm = assemble(db, factory, data_year, store.storage)
            inputs = asm.inputs
            inputs.settings.year = year
            inputs.shipments = []
            result = calculate(inputs)
            if not any(q.cn_code in p.scenarios for p in result.processes):
                raise ValueError(f"CN {q.cn_code} is not one of this factory's goods (settings).")
            f = figures(q, result)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            folder = _quote_folder(fid) / stamp
            build_exporter_worksheet(inputs, f, folder / "exporter_worksheet.pdf")
            build_buyer_statement(inputs, f, folder / "buyer_statement.pdf")
            (folder / "quote.json").write_text(json.dumps({k: v for k, v in form.items() if k != "csrf"}, indent=2))
            audit(db, fid, user, "generated", "quote", None, after={"ref": q.quote_ref, "tonnes": q.tonnes,
                                                                    "buyer": q.buyer})
            db.commit()
        except (CalculationError, ref.ReferenceError_, ValueError, StopIteration, KeyError) as e:
            err = f"Cannot work out the quote yet: {e}. Fill in the factory's data first (Data and Suppliers)."
        past = sorted((p.name for p in _quote_folder(fid).iterdir() if p.is_dir()), reverse=True)[:10]
        return render(request, "quote.html", user=user, **nav(request, factory, m, year_of(request), "quote"),
                      q=form, quarters=QUARTERS, f=f, stamp=stamp, past=past, error=err, price_src="")

    @app.get("/f/{fid}/quote/{stamp}/{kind}")
    def quote_file(fid: int, stamp: str, kind: str, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid)
        names = {"worksheet": "exporter_worksheet.pdf", "statement": "buyer_statement.pdf"}
        if kind not in names or not stamp.replace("-", "").isdigit():
            raise HTTPException(404, "Unknown file")
        path = _quote_folder(fid) / stamp / names[kind]
        if not path.exists():
            raise HTTPException(404, "Quote not found")
        return FileResponse(path, filename=f"quote_{stamp}_{names[kind]}")

    # ------------------------------------------------------------------ energy savings

    def _energy():
        try:
            import energy_savings  # noqa: F401
            return True
        except ImportError:
            return False

    def _sample_dir() -> Optional[Path]:
        try:
            import energy_savings
            d = Path(energy_savings.__file__).resolve().parents[2] / "examples"
            return d if (d / "worked_example_bills.csv").exists() else None
        except ImportError:
            return None

    def _energy_folder(fid: int) -> Path:
        d = store.factory_dir(fid) / "energy"
        d.mkdir(exist_ok=True)
        return d

    @app.get("/f/{fid}/energy", response_class=HTMLResponse)
    def energy_page(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid)
        latest = sorted((p for p in _energy_folder(fid).iterdir() if (p / "energy_scan.json").exists()),
                        reverse=True)
        result = json.loads((latest[0] / "energy_scan.json").read_text()) if latest else None
        return render(request, "energy.html", user=user, **nav(request, factory, m, year_of(request), "energy"),
                      available=_energy(), sample=_sample_dir() is not None, result=result,
                      stamp=latest[0].name if latest else None)

    @app.post("/f/{fid}/energy", dependencies=[Depends(check_csrf)])
    async def energy_run(request: Request, fid: int, user: User = Depends(current_user), db=Depends(db_dep)):
        factory, m = membership(db, user, fid, write=True)
        if not _energy():
            raise HTTPException(400, "The energy savings finder is not installed on this server.")
        from energy_savings.ingest import from_csv
        from energy_savings.model import ProductionMonth, Site
        from energy_savings.report import write_all
        from energy_savings.scan import scan
        form = await request.form()
        bills = []
        if form.get("use_sample") == "1" and _sample_dir():
            site = Site(name="Sample unit (fictional), Ludhiana", industry="general", sector="forging")
            bills = from_csv(_sample_dir() / "worked_example_bills.csv")
        else:
            site = Site(name=factory.name, industry=form.get("industry") or "general",
                        sector=form.get("sector") or "other")
            prod = []
            for line in str(form.get("production", "")).splitlines():
                parts = line.replace(",", " ").split()
                if len(parts) >= 2:
                    try:
                        prod.append(ProductionMonth(month=parts[0], tonnes=float(parts[1])))
                    except ValueError:
                        raise HTTPException(400, f"Production line '{line}' should look like '2026-04 196'.")
            site.production = prod
            up = form.get("bills")
            if up is None or not getattr(up, "filename", ""):
                raise HTTPException(400, "Choose a CSV of bills, or try the sample bills.")
            data = await up.read()
            tmp = _energy_folder(fid) / f"upload_{secrets.token_hex(4)}.csv"
            tmp.write_bytes(data)
            try:
                bills = from_csv(tmp)
            except Exception as e:     # a bad sheet is the user's to fix: say what is wrong
                raise HTTPException(400, f"Could not read the bills sheet: {e}")
        if not bills:
            raise HTTPException(400, "No bills found.")
        res = scan(bills, site)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        write_all(res, _energy_folder(fid) / stamp)
        audit(db, fid, user, "generated", "energy_scan", None, after={"headline_inr": res.headline_inr,
                                                                       "bills": len(bills)})
        db.commit()
        return back(f"/f/{fid}/energy")

    @app.get("/f/{fid}/energy/{stamp}/{kind}")
    def energy_file(fid: int, stamp: str, kind: str, user: User = Depends(current_user), db=Depends(db_dep)):
        membership(db, user, fid)
        names = {"pdf": "energy_scan.pdf", "md": "energy_scan.md", "json": "energy_scan.json"}
        if kind not in names or not stamp.replace("-", "").isdigit():
            raise HTTPException(404, "Unknown file")
        path = _energy_folder(fid) / stamp / names[kind]
        if not path.exists():
            raise HTTPException(404, "Report not found")
        return FileResponse(path, filename=names[kind])


def passport_public_data(p: Passport, url: str) -> dict:
    """The fields a passport shares. Costs, production and customers are never part of it."""
    return {"url": url, "installation": p.installation_name, "operator": p.operator, "city": p.city,
            "country": p.country, "product": p.product, "cn_code": p.cn_code, "production_route": p.production_route,
            "period": p.period, "see_direct_tco2e_per_t": p.see_direct, "see_indirect_tco2e_per_t": p.see_indirect,
            "verification": {"status": "statement uploaded" if p.verified else "self-declared",
                             "verifier": p.verifier_name, "statement_ref": p.statement_ref,
                             "date": p.verification_date},
            "updated": p.updated_at.isoformat() if p.updated_at else None}
