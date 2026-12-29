"""Command line.

    cbam-report example OUT_DIR             reports for the worked example (TMT rebar, Ludhiana)
    cbam-report calc INPUTS.json OUT_DIR    reports from a saved ReportInputs JSON
    cbam-report quote-example OUT_DIR       sample order quote (exporter worksheet + buyer CBAM cost statement)
    cbam-report seed-demo                   create a demo login and factory filled from the worked example
    cbam-report serve [--port 8000]         run the web app (PORT / HOST from the environment when set)
    cbam-report reset-link EMAIL            print a one-hour password-reset link (when email is not set up)
    cbam-report start                       for hosting: seed the demo if CBAM_DEMO_PASSWORD is set, then serve
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .engine.checks import summary
from .engine.model import ReportInputs
from .reports import generate_reports

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "CBAM_worked_example_TMT_7214.xlsx"


def _print(rs) -> int:
    for p in rs.result.processes:
        for cn, sc in p.scenarios.items():
            print(f"CN {cn}")
            for s, r in sc.items():
                print(f"  {s:12s} SEE {r.see.value:8.4f}  SEFA {r.sefa.value:7.4f}  EUR/t {r.cost_eur_per_t.value:9.2f}")
    s = summary(rs.checks)
    print(f"checks: {s['error']} errors, {s['warning']} warnings, {s['info']} notes, {s['pass']} passed")
    for c in rs.checks:
        if c.severity in ("error", "warning"):
            print(f"  [{c.severity}] {c.title}: {c.detail}")
    print(f"wrote {rs.workbook}\n      {rs.pdf}\n      {rs.evidence_pack}")
    return 1 if rs.blocked else 0


def seed_demo(store=None) -> tuple[str, str]:
    """Demo account demo@example.in / demo-password with the worked example as monthly data points."""
    import openpyxl
    from sqlalchemy import select

    from .app.db import DataPoint, Factory, Membership, Store, SupplierRequest, User, get_or_create_year, now
    from .app.main import hash_password

    store = store or Store()
    wb = openpyxl.load_workbook(EXAMPLE, data_only=True)
    bills, sup, inp = wb["3_Bills"], wb["4_Supplier_Billet"], wb["2_Inputs"]
    with store.session() as db:
        user = db.scalar(select(User).where(User.email == "demo@example.in"))
        if user is None:
            user = User(email="demo@example.in", name="Demo", password_hash=hash_password("demo-password"))
            db.add(user)
            db.flush()
        f = Factory(name="Example Rolling Mills (demo)", operator="Example Rolling Mills Pvt Ltd",
                    address="Focal Point Phase VII", city="Ludhiana", unlocode="IN LUH", latitude=30.87, longitude=75.93,
                    goods=[{"cn_code": "72142000", "description": "TMT rebar Fe 500D"}],
                    precursors=[{"name": "billet", "label": "Billets", "cn_code": "72071116", "country": "India"}],
                    alloy_note="Mn ~0.6% (below 1%): not reportable; Cr, Ni nil")
        db.add(f)
        db.flush()
        db.add(Membership(user_id=user.id, factory_id=f.id, role="owner"))
        ys = get_or_create_year(db, f.id, 2026)
        ys.certificate_price, ys.certificate_price_note = float(inp["C33"].value), "Q3 2026 official price"

        def dp(cat, kind, name, value, unit, cell, period=None, **extra):
            db.add(DataPoint(factory_id=f.id, year=2026, category=cat, kind=kind, name=name, period=period, value=float(value),
                             unit=unit, basis="user", label=name, source_note=f"Worked example {cell}", cell=cell,
                             extra=extra or {}))
        for i, r in enumerate(range(5, 17)):
            p = f"2026-{i + 1:02d}"
            dp("fuel", "purchase", "coal", bills[f"C{r}"].value, "t", f"3_Bills!C{r}", p)
            dp("precursor", "purchase", "billet", bills[f"G{r}"].value, "t", f"3_Bills!G{r}", p)
            dp("output", "production", "72142000", bills[f"J{r}"].value, "t", f"3_Bills!J{r}", p)
            dp("electricity", "consumption", "grid", bills[f"M{r}"].value / 1000, "MWh", f"3_Bills!M{r}", p)
        dp("fuel", "opening", "coal", bills["B5"].value, "t", "3_Bills!B5")
        dp("fuel", "closing", "coal", bills["D16"].value, "t", "3_Bills!D16")
        dp("precursor", "opening", "billet", bills["F5"].value, "t", "3_Bills!F5")
        dp("precursor", "closing", "billet", bills["H16"].value, "t", "3_Bills!H16")
        for r in range(22, 26):
            dp("fuel", "ncv", "coal", bills[f"C{r}"].value, "kcal/kg", f"3_Bills!C{r} ({bills[f'B{r}'].value})")
        for q, m in (("Q1", "02"), ("Q2", "05"), ("Q3", "08")):
            dp("sale", "shipment", "72142000", 400, "t", f"2_Inputs!C11 ({q})", f"2026-{m}", is_eu=True, buyer="EU buyer")
        db.add(SupplierRequest(
            factory_id=f.id, year=2026, precursor="billet", supplier_name="Example Melters (demo)", token="demo-supplier-link",
            status="accepted", submitted_at=now(),
            data={"installation_name": "Example Melters, Mandi Gobindgarh", "production_route": "E",
                  "see_direct": f"{sup['C20'].value:.9f}", "verified": True, "verifier_name": "(accredited verifier)",
                  "statement_ref": "(statement no.)", "scrap_t_per_t": f"{sup['C21'].value}",
                  "pre_consumer_share": f"{sup['C7'].value}", "crude_steel_installation": "Example Melters, Mandi Gobindgarh"}))
        db.commit()
        return "demo@example.in", "demo-password"


def seed_demo_once(password: str) -> None:
    """On the hosted site: create the demo account (demo@example.in) once, with the given password."""
    from sqlalchemy import select

    from .app.db import Store, User
    from .app.main import hash_password
    store = Store()
    with store.session() as db:
        if db.scalar(select(User).where(User.email == "demo@example.in")) is not None:
            return
    seed_demo(store)
    with store.session() as db:
        u = db.scalar(select(User).where(User.email == "demo@example.in"))
        u.password_hash = hash_password(password)
        db.commit()
    print("demo account created: demo@example.in")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cbam-report", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("example")
    e.add_argument("out", type=Path)
    e.add_argument("--workbook-benchmarks", action="store_true", help="use the workbook's benchmark placeholders")
    qe = sub.add_parser("quote-example", help="sample order quote: exporter worksheet + buyer CBAM cost statement")
    qe.add_argument("out", type=Path)
    c = sub.add_parser("calc")
    c.add_argument("inputs", type=Path)
    c.add_argument("out", type=Path)
    sub.add_parser("seed-demo")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    s.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    st = sub.add_parser("start")
    st.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    st.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    rl = sub.add_parser("reset-link")
    rl.add_argument("email")
    a = ap.parse_args(argv)
    if a.cmd == "example":
        from .demo import reroller_inputs
        return _print(generate_reports(reroller_inputs(EXAMPLE, workbook_benchmarks=a.workbook_benchmarks), a.out,
                                       documents=[EXAMPLE], stem="example"))
    if a.cmd == "quote-example":
        from .reports.quote import build_sample
        w, b, f = build_sample(EXAMPLE, a.out)
        print(f"CBAM on {f.q.tonnes:,.0f} t: EUR {f.cbam_order['actual']:,.0f} with own data, "
              f"EUR {f.cbam_order['defaults']:,.0f} on EU defaults (saving EUR {f.saving_order:,.0f})")
        print(f"wrote {w}\n      {b}")
        return 0
    if a.cmd == "calc":
        inputs = ReportInputs.model_validate(json.loads(a.inputs.read_text()))
        return _print(generate_reports(inputs, a.out, stem=a.inputs.stem))
    if a.cmd == "seed-demo":
        email, pw = seed_demo()
        print(f"demo login: {email} / {pw}")
        return 0
    if a.cmd == "reset-link":
        from sqlalchemy import select

        from .app.account import make_reset_token, public_url
        from .app.db import Store, User
        secret = os.environ.get("CBAM_SECRET")
        if not secret:
            print("Set CBAM_SECRET to the site's secret first (the link is signed with it).", file=sys.stderr)
            return 2
        with Store().session() as db:
            user = db.scalar(select(User).where(User.email == a.email.strip().lower()))
            if user is None:
                print(f"No account for {a.email}.", file=sys.stderr)
                return 1
            print(f"{public_url()}/reset/{make_reset_token(secret, user)}")
        return 0
    if a.cmd == "start":
        if os.environ.get("CBAM_DEMO_PASSWORD"):
            seed_demo_once(os.environ["CBAM_DEMO_PASSWORD"])
    if a.cmd in ("serve", "start"):
        import uvicorn
        # Behind the host's HTTPS proxy: trust its X-Forwarded-* headers so links and QR codes use https.
        uvicorn.run("cbam_platform.app.main:create_app", factory=True, host=a.host, port=a.port,
                    proxy_headers=True, forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "*"))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
