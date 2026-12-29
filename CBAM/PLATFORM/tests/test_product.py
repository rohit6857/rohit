"""Customer-facing pages: free cost check, EU rules, carbon passport, order quote, energy savings."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from cbam_platform.app.db import Store
from cbam_platform.app.main import create_app
from cbam_platform.cli import seed_demo

from test_app import csrf, make_factory, signup


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "store")


@pytest.fixture
def client(store):
    return TestClient(create_app(store, secret="test"))


def login_demo(c, store) -> int:
    email, pw = seed_demo(store)
    t = csrf(c, "/login")
    assert c.post("/login", data={"csrf": t, "email": email, "password": pw}, follow_redirects=False).status_code == 303
    return int(re.search(r'href="/f/(\d+)"', c.get("/").text).group(1))


def test_cost_check_is_public_and_shareable(client):
    r = client.get("/check", params={"cn": "72142000", "t": "500", "quarter": "2027-Q1", "price": "82.32",
                                     "see": "0.5", "route": "E"})
    assert r.status_code == 200
    assert "315.14" in r.text                       # (4.27 x 1.2 - 0.95 x 1.364) x 82.32 per tonne
    assert "157,569" in r.text                      # x 500 t
    assert "wa.me" in r.text and "Share on WhatsApp" in r.text
    assert "accredited verifier" in r.text          # unverified own data is flagged


def test_cost_check_other_sectors_and_errors(client):
    assert "Cement" in client.get("/check", params={"cn": "25232900", "t": "100"}).text
    assert "Fertilisers" in client.get("/check", params={"cn": "31021019", "t": "100"}).text
    r = client.get("/check", params={"cn": "84719000", "t": "1"})
    assert "not a CBAM good" in r.text
    assert client.get("/api/goods", params={"q": "bolts"}).json()


def test_rules_page_lists_every_sector(client):
    html = client.get("/rules").text
    for s in ("Cement", "Fertilisers", "Aluminium", "Hydrogen", "Iron and steel", "30 Sep 2027", "97.5%"):
        assert s in html


def test_passport_flow(client, store):
    fid = login_demo(client, store)
    t = csrf(client, "/passports")
    r = client.post("/passports", data={"csrf": t, "installation_name": "Example Melters", "city": "Khanna",
                                        "country": "India", "product": "MS billets", "cn_code": "7207 11 14",
                                        "production_route": "E", "see_direct": "0.31", "contact": "98xxxxxx",
                                        "verifier_name": "Some Verifier"},
                    files={"statement": ("s.pdf", b"%PDF-1.4 test", "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    html = client.get("/passports").text
    token = re.search(r"/p/([\w-]+)/qr\.svg", html).group(1)
    # public page: anyone with the link, no login; no contact unless the supplier chose to show it
    anon = TestClient(client.app)
    page = anon.get(f"/p/{token}").text
    assert "0.310" in page and "Verification statement on file" in page and "98xxxxxx" not in page
    assert anon.get(f"/p/{token}/qr.svg").text.startswith("<?xml")
    data = anon.get(f"/p/{token}/data.json").json()
    assert data["see_direct_tco2e_per_t"] == 0.31 and "cost" not in str(data).lower()
    # an exporter brings it into its workspace as a submitted supplier response
    t = csrf(client, f"/f/{fid}/suppliers?year=2026")
    r = client.post(f"/f/{fid}/suppliers/from-passport", data={"csrf": t, "year": "2026", "precursor": "billet",
                                                                "link": f"http://testserver/p/{token}"},
                    follow_redirects=False)
    assert r.status_code == 303
    sup = client.get(f"/f/{fid}/suppliers?year=2026").text
    assert "Example Melters" in sup and "submitted" in sup
    # someone else cannot edit it
    other = TestClient(client.app)
    signup(other, "other@example.in")
    t = csrf(other, "/passports")
    pid = re.search(r'action="/passports/(\d+)"', html).group(1)
    assert other.post(f"/passports/{pid}", data={"csrf": t, "see_direct": "9"}).status_code == 404
    # taken down: the link stops working
    t = csrf(client, "/passports")
    client.post(f"/passports/{pid}", data={"csrf": t, "action": "delete"})
    assert anon.get(f"/p/{token}").status_code == 404


def test_order_quote_from_factory_data(client, store):
    fid = login_demo(client, store)
    t = csrf(client, f"/f/{fid}/quote?year=2026")
    r = client.post(f"/f/{fid}/quote", data={
        "csrf": t, "data_year": "2026", "quote_ref": "Q-1", "buyer": "Example Bau GmbH", "cn_code": "72142000",
        "product": "TMT", "tonnes": "500", "price": "560", "floor": "520", "incoterm": "FOB",
        "import_quarter": "2027-Q1", "certificate_price": "82.32", "see_ceiling": "0.25", "valid_days": "14"})
    assert r.status_code == 200
    assert "157,569" in r.text                       # defaults on 500 t, same as the cost check
    stamp = re.search(rf"/f/{fid}/quote/([\d-]+)/statement", r.text).group(1)
    pdf = client.get(f"/f/{fid}/quote/{stamp}/statement")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"/f/{fid}/quote/{stamp}/worksheet").content.startswith(b"%PDF")


def test_quote_without_data_explains(client):
    signup(client)
    fid = make_factory(client)
    t = csrf(client, f"/f/{fid}/quote")
    r = client.post(f"/f/{fid}/quote", data={"csrf": t, "data_year": "2026", "cn_code": "72142000", "tonnes": "10",
                                             "price": "500", "floor": "450", "import_quarter": "2027-Q1"})
    assert "Cannot work out the quote yet" in r.text


def test_energy_scan_on_sample_bills(client, store):
    pytest.importorskip("energy_savings")
    fid = login_demo(client, store)
    page = client.get(f"/f/{fid}/energy").text
    if "Scan the sample bills" not in page:
        pytest.skip("sample bills not available")
    t = csrf(client, f"/f/{fid}/energy")
    r = client.post(f"/f/{fid}/energy", data={"csrf": t, "use_sample": "1"})
    assert r.status_code == 200 and "a year" in r.text
    stamp = re.search(rf"/f/{fid}/energy/([\d-]+)/pdf", r.text).group(1)
    assert client.get(f"/f/{fid}/energy/{stamp}/pdf").content.startswith(b"%PDF")
