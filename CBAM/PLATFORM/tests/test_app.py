"""The web app end to end: sign up, set up a factory, upload documents, review, supplier link, reports."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cbam_platform.app.db import Store
from cbam_platform.app.main import create_app

EXTRACTOR = Path(__file__).resolve().parents[2] / "DOCUMENT EXTRACTOR"
SAMPLES = EXTRACTOR / "samples"

try:
    from cbam_platform.app.extraction import ReplayBackend
    from cbam_extractor import Extractor
    HAVE_EXTRACTOR = True
except ImportError:  # pragma: no cover
    HAVE_EXTRACTOR = False


def csrf(client: TestClient, url: str) -> str:
    html = client.get(url).text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@pytest.fixture
def app(tmp_path):
    ext = Extractor(backend=ReplayBackend(SAMPLES / "model_outputs")) if HAVE_EXTRACTOR else None
    return create_app(Store(tmp_path / "store"), secret="test", extractor=ext)


def signup(client, email="owner@example.in"):
    t = csrf(client, "/signup")
    r = client.post("/signup", data={"csrf": t, "email": email, "name": "Owner", "password": "longpassword"},
                    follow_redirects=False)
    assert r.status_code == 303


def make_factory(client) -> int:
    t = csrf(client, "/")
    r = client.post("/factories", data={"csrf": t, "name": "Sample Rolling Mills", "city": "Ludhiana"}, follow_redirects=False)
    fid = int(re.search(r"/f/(\d+)/settings", r.headers["location"]).group(1))
    t = csrf(client, f"/f/{fid}/settings")
    r = client.post(f"/f/{fid}/settings", data={
        "csrf": t, "year": "2026", "name": "Sample Rolling Mills", "country": "India", "city": "Ludhiana",
        "good_cn": ["72142000"], "good_desc": ["TMT rebar"],
        "prec_name": ["billet"], "prec_label": ["Billets"], "prec_cn": ["72071114"], "prec_country": ["India"],
        "eur_inr": "100", "carbon_price_paid": "0", "markup_on_precursor_defaults": "1"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return fid


def add(client, fid, **kw):
    t = csrf(client, f"/f/{fid}/data?year=2026")
    r = client.post(f"/f/{fid}/data", data={"csrf": t, "year": "2026", "label": "", **kw}, follow_redirects=False)
    assert r.status_code == 303, r.text


def test_login_required_and_wrong_password(app):
    c = TestClient(app)
    assert "Free CBAM cost check" in c.get("/").text          # public landing page
    assert c.get("/f/1", follow_redirects=False).headers["location"] == "/login"
    assert c.get("/passports", follow_redirects=False).headers["location"] == "/login"
    signup(c)
    c.cookies.clear()
    t = csrf(c, "/login")
    r = c.post("/login", data={"csrf": t, "email": "owner@example.in", "password": "nope"})
    assert "wrong" in r.text


def test_csrf_is_enforced(app):
    c = TestClient(app)
    signup(c)
    r = c.post("/factories", data={"csrf": "forged", "name": "X"})
    assert r.status_code == 400 and "Form expired" in r.text


def test_workspaces_are_private(app):
    a, b = TestClient(app), TestClient(app)
    signup(a, "a@example.in")
    fid = make_factory(a)
    signup(b, "b@example.in")
    assert "Factory not found" in b.get(f"/f/{fid}").text
    assert "Factory not found" in b.get(f"/f/{fid}/data").text


def test_manual_entry_flow_and_viewer_rights(app, tmp_path):
    c = TestClient(app)
    signup(c)
    fid = make_factory(c)
    for m in range(1, 13):
        p = f"2026-{m:02d}"
        add(c, fid, category="fuel", kind="purchase", name="coal", period=p, value="160", unit="t", source_note="invoices")
        add(c, fid, category="precursor", kind="purchase", name="billet", period=p, value="2080", unit="t", source_note="invoices")
        add(c, fid, category="output", kind="production", name="72142000", period=p, value="2000", unit="t", source_note="register")
        add(c, fid, category="electricity", kind="consumption", name="grid", period=p, value="220", unit="MWh", source_note="PSPCL")
    add(c, fid, category="fuel", kind="ncv", name="coal", value="5500", unit="kcal/kg", source_note="lab LAB/26/1")
    add(c, fid, category="sale", kind="shipment", name="72142000", period="2026-05", value="400", unit="t",
        source_note="Tally", extra_is_eu="1", extra_buyer="EU GmbH")
    html = c.get(f"/f/{fid}?year=2026").text
    assert "what your data is worth" in html and "€" in html
    assert "no data from the supplier" in html            # billet default used, flagged
    # supplier link
    t = csrf(c, f"/f/{fid}/suppliers?year=2026")
    c.post(f"/f/{fid}/suppliers", data={"csrf": t, "year": "2026", "precursor": "billet", "supplier_name": "Melters"})
    token = re.search(r"/s/([A-Za-z0-9_-]{20,})", c.get(f"/f/{fid}/suppliers?year=2026").text).group(1)
    s = TestClient(app)
    t = csrf(s, f"/s/{token}")
    r = s.post(f"/s/{token}", data={"csrf": t, "mode": "calculate", "installation_name": "Melters", "production_route": "E",
                                     "billets_t": "60000", "scrap_t": "64500", "lpg_t": "90", "carburiser_t": "120",
                                     "carburiser_c": "0.98"})
    assert "0.0117" in r.text                             # same as worked example sheet 4
    t = csrf(s, f"/s/{token}")
    r = s.post(f"/s/{token}", data={"csrf": t, "mode": "send", "installation_name": "Melters", "production_route": "E",
                                     "billets_t": "60000", "lpg_t": "90", "carburiser_t": "120", "carburiser_c": "0.98",
                                     "verified": "1", "verifier_name": "Verifier GmbH", "statement_ref": "VS-1"},
               files={"statement": ("vs.pdf", b"%PDF-1.4 statement", "application/pdf")})
    assert "Thank you" in r.text
    sup_page = c.get(f"/f/{fid}/suppliers?year=2026").text
    rid = re.search(rf"/f/{fid}/suppliers/(\d+)/accept", sup_page).group(1)
    t = csrf(c, f"/f/{fid}/suppliers?year=2026")
    c.post(f"/f/{fid}/suppliers/{rid}/accept", data={"csrf": t})
    html = c.get(f"/f/{fid}?year=2026").text
    assert "verified supplier data" in html
    # reports
    t = csrf(c, f"/f/{fid}/reports?year=2026")
    c.post(f"/f/{fid}/reports", data={"csrf": t, "year": "2026"})
    page = c.get(f"/f/{fid}/reports?year=2026").text
    rep = re.search(rf"/f/{fid}/reports/(\d+)/zip", page).group(1)
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/f/{fid}/reports/{rep}/zip").content))
    assert "manifest.json" in z.namelist()
    assert c.get(f"/f/{fid}/reports/{rep}/pdf").content[:4] == b"%PDF"
    # a viewer cannot change anything
    v = TestClient(app)
    signup(v, "viewer@example.in")
    t = csrf(c, f"/f/{fid}/settings")
    c.post(f"/f/{fid}/members", data={"csrf": t, "email": "viewer@example.in", "role": "viewer"})
    assert "Sample Rolling Mills" in v.get(f"/f/{fid}").text
    t = csrf(v, f"/f/{fid}/data?year=2026")
    r = v.post(f"/f/{fid}/data", data={"csrf": t, "year": "2026", "category": "fuel", "kind": "purchase", "name": "coal",
                                        "value": "1", "unit": "t"})
    assert "not change" in r.text


@pytest.mark.skipif(not HAVE_EXTRACTOR, reason="cbam-extractor not installed")
def test_upload_extract_review(app):
    c = TestClient(app)
    signup(c)
    fid = make_factory(c)
    docs = SAMPLES / "docs"
    names = ["coal_invoice_SCT-2026-1142.pdf", "billet_invoice_MGI-T-5521.pdf", "electricity_bill_2026-10.pdf",
             "production_register_2026-10.xlsx", "tally_sales_register_2026-10.csv"]
    t = csrf(c, f"/f/{fid}/documents?year=2026")
    files = [("files", (n, (docs / n).read_bytes())) for n in names]
    r = c.post(f"/f/{fid}/documents", data={"csrf": t, "year": "2026"}, files=files)
    assert r.status_code == 200
    page = c.get(f"/f/{fid}/documents?year=2026").text
    assert page.count("pill failed") == 0, page
    # duplicate upload is caught by hash
    t = csrf(c, f"/f/{fid}/documents?year=2026")
    c.post(f"/f/{fid}/documents", data={"csrf": t, "year": "2026"}, files=[("files", (names[0], (docs / names[0]).read_bytes()))])
    assert "Same file as" in c.get(f"/f/{fid}/documents?year=2026").text
    data = c.get(f"/f/{fid}/data?year=2026").text
    assert "coal_invoice_SCT-2026-1142.pdf" in data and "72142000" in data
    # open review of the coal invoice; changing a document value needs a reason
    did = re.search(rf'/f/{fid}/documents/(\d+)">coal_invoice', page).group(1)
    rv = c.get(f"/f/{fid}/documents/{did}").text
    dpid, val = re.search(rf'action="/f/{fid}/data/(\d+)".*?name="value" value="([^"]+)"', rv, re.S).groups()
    t = csrf(c, f"/f/{fid}/documents/{did}")
    r = c.post(f"/f/{fid}/data/{dpid}", data={"csrf": t, "value": str(float(val) + 1), "unit": "t", "period": "2026-10",
                                               "name": "coal", "reason": ""})
    assert "Say why" in r.text
    r = c.post(f"/f/{fid}/data/{dpid}", data={"csrf": t, "value": str(float(val) + 1), "unit": "t", "period": "2026-10",
                                               "name": "coal", "reason": "weighbridge slip shows 1 t more"},
               follow_redirects=False)
    assert r.status_code == 303
    rv = c.get(f"/f/{fid}/documents/{did}").text
    assert "Originally read as" in rv and "corrected" in rv
    t = csrf(c, f"/f/{fid}/documents/{did}")
    c.post(f"/f/{fid}/documents/{did}/confirm", data={"csrf": t})
    assert "reviewed" in c.get(f"/f/{fid}/documents?year=2026").text
    dash = c.get(f"/f/{fid}?year=2026").text
    assert "Data coverage" in dash
    tr = c.get(f"/f/{fid}/trace?year=2026").text
    assert "How every number was worked out" in tr
