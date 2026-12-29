"""Hosting features: health check, robots, invite code, password reset, reset link from the command line."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from cbam_platform.app.db import Store
from cbam_platform.app.main import create_app

from test_app import csrf, signup


@pytest.fixture
def client(tmp_path, monkeypatch):
    for k in ("CBAM_INVITE_CODE", "CBAM_PRIVATE", "CBAM_SMTP_HOST", "CBAM_PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    return TestClient(create_app(Store(tmp_path / "store"), secret="test-secret"))


def test_health_and_robots(client, monkeypatch):
    assert client.get("/healthz").json() == {"ok": True}
    assert "Disallow: /f/" in client.get("/robots.txt").text
    monkeypatch.setenv("CBAM_INVITE_CODE", "LUDHIANA")
    assert "Disallow: /\n" in client.get("/robots.txt").text
    assert 'name="robots" content="noindex' in client.get("/").text


def test_invite_code_required_when_set(client, monkeypatch):
    monkeypatch.setenv("CBAM_INVITE_CODE", "LUDHIANA")
    t = csrf(client, "/signup")
    r = client.post("/signup", data={"csrf": t, "email": "a@example.in", "password": "longpassword", "invite": "x"})
    assert "invite code is not right" in r.text
    r = client.post("/signup", data={"csrf": t, "email": "a@example.in", "password": "longpassword",
                                     "invite": "LUDHIANA"}, follow_redirects=False)
    assert r.status_code == 303


def test_password_reset_with_mail(client, monkeypatch):
    signup(client)
    client.cookies.clear()
    sent = {}
    monkeypatch.setenv("CBAM_SMTP_HOST", "smtp.example")
    monkeypatch.setattr("cbam_platform.app.account.send_mail", lambda to, subj, body: sent.update(to=to, body=body))
    t = csrf(client, "/forgot")
    r = client.post("/forgot", data={"csrf": t, "email": "owner@example.in"})
    assert "on its way" in r.text and sent["to"] == "owner@example.in"
    link = re.search(r"http\S+/reset/\S+", sent["body"]).group(0)
    path = link.split("testserver")[-1]
    t = csrf(client, path)
    assert client.post(path, data={"csrf": t, "password": "newpassword1"}, follow_redirects=False).status_code == 303
    # used once: the link stops working, and the new password logs in
    assert "expired or was already used" in client.get(path).text
    client.cookies.clear()
    t = csrf(client, "/login")
    r = client.post("/login", data={"csrf": t, "email": "owner@example.in", "password": "newpassword1"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_forgot_does_not_reveal_accounts(client, monkeypatch):
    monkeypatch.setenv("CBAM_SMTP_HOST", "smtp.example")
    monkeypatch.setattr("cbam_platform.app.account.send_mail", lambda *a: pytest.fail("no mail for unknown email"))
    t = csrf(client, "/forgot")
    assert "on its way" in client.post("/forgot", data={"csrf": t, "email": "nobody@example.in"}).text


def test_bad_reset_token(client):
    assert "expired or was already used" in client.get("/reset/not-a-token").text


def test_reset_link_cli(tmp_path, monkeypatch, capsys):
    from cbam_platform.cli import main
    store = tmp_path / "store"
    monkeypatch.setenv("CBAM_STORAGE", str(store))
    monkeypatch.setenv("CBAM_SECRET", "cli-secret")
    monkeypatch.setenv("CBAM_PUBLIC_URL", "https://cbam.example")
    c = TestClient(create_app(Store(store), secret="cli-secret"))
    signup(c)
    assert main(["reset-link", "owner@example.in"]) == 0
    link = capsys.readouterr().out.strip()
    assert link.startswith("https://cbam.example/reset/")
    assert "Choose a new password" in c.get(link.replace("https://cbam.example", "")).text
    assert "<form" in c.get(link.replace("https://cbam.example", "")).text
