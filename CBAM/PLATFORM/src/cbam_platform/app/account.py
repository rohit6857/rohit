"""Hosting features: invite code, password reset, health check, robots, mail.

Settings (environment variables):

    CBAM_INVITE_CODE   if set, sign-up asks for it (private test phase)
    CBAM_PRIVATE       "1" (default when an invite code is set): ask search engines not to index the site
    CBAM_PUBLIC_URL    the site's address, e.g. https://cbam-desk.onrender.com (links in emails and the CLI)
    CBAM_SMTP_HOST, CBAM_SMTP_PORT (587), CBAM_SMTP_USER, CBAM_SMTP_PASSWORD, CBAM_SMTP_FROM
                       mail server for password-reset emails; without it, the owner makes a reset link
                       with ``cbam-report reset-link EMAIL``
"""

from __future__ import annotations

import hmac
import os
import smtplib
from email.message import EmailMessage
from types import SimpleNamespace
from typing import Optional

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select, text

from .db import User, audit

RESET_MAX_AGE = 60 * 60  # one hour


def invite_code() -> str:
    return os.environ.get("CBAM_INVITE_CODE", "").strip()


def is_private() -> bool:
    return os.environ.get("CBAM_PRIVATE", "1" if invite_code() else "0") == "1"


def _serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret, salt="password-reset")


def make_reset_token(secret: str, user: User) -> str:
    # The token carries a fingerprint of the current password hash, so it stops working once used.
    return _serializer(secret).dumps({"uid": user.id, "fp": user.password_hash[-16:]})


def read_reset_token(secret: str, token: str, db) -> Optional[User]:
    try:
        data = _serializer(secret).loads(token, max_age=RESET_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    user = db.get(User, data.get("uid"))
    if user is None or not hmac.compare_digest(user.password_hash[-16:], data.get("fp", "")):
        return None
    return user


def mail_configured() -> bool:
    return bool(os.environ.get("CBAM_SMTP_HOST"))


def send_mail(to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = os.environ.get("CBAM_SMTP_FROM") or os.environ.get("CBAM_SMTP_USER", "")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(os.environ["CBAM_SMTP_HOST"], int(os.environ.get("CBAM_SMTP_PORT", "587")), timeout=20) as s:
        s.starttls()
        if os.environ.get("CBAM_SMTP_USER"):
            s.login(os.environ["CBAM_SMTP_USER"], os.environ.get("CBAM_SMTP_PASSWORD", ""))
        s.send_message(msg)


def public_url(request: Optional[Request] = None) -> str:
    url = os.environ.get("CBAM_PUBLIC_URL", "").rstrip("/")
    if url:
        return url
    return str(request.base_url).rstrip("/") if request else "http://127.0.0.1:8000"


def register(app: FastAPI, h: SimpleNamespace) -> None:
    render, db_dep, store, secret, hash_password = h.render, h.db_dep, h.store, h.secret, h.hash_password
    check_csrf, back = h.check_csrf, h.back

    @app.get("/healthz")
    def healthz():
        with store.session() as db:
            db.execute(text("SELECT 1"))
        return JSONResponse({"ok": True})

    @app.get("/robots.txt")
    def robots():
        if is_private():
            return PlainTextResponse("User-agent: *\nDisallow: /\n")
        return PlainTextResponse("User-agent: *\nDisallow: /f/\nDisallow: /p/\nAllow: /\n")

    @app.get("/forgot", response_class=HTMLResponse)
    def forgot_form(request: Request):
        return render(request, "forgot.html", sent=False, mail=mail_configured())

    @app.post("/forgot", dependencies=[Depends(check_csrf)])
    def forgot(request: Request, email: str = Form(...), db=Depends(db_dep)):
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is not None and mail_configured():
            link = f"{public_url(request)}/reset/{make_reset_token(secret, user)}"
            try:
                send_mail(user.email, "Reset your CBAM Desk password",
                          f"Someone asked to reset the password for {user.email}.\n\n"
                          f"Open this link within an hour to choose a new one:\n{link}\n\n"
                          "If it was not you, ignore this email; your password stays the same.")
            except (OSError, smtplib.SMTPException):
                return render(request, "forgot.html", sent=False, mail=True,
                              error="The email could not be sent just now. Try again in a few minutes.")
            audit(db, None, user, "reset_requested", "user", user.id)
            db.commit()
        # Same answer whether or not the address has an account, so the page cannot be used to test emails.
        return render(request, "forgot.html", sent=True, mail=mail_configured())

    @app.get("/reset/{token}", response_class=HTMLResponse)
    def reset_form(request: Request, token: str, db=Depends(db_dep)):
        user = read_reset_token(secret, token, db)
        return render(request, "reset.html", token=token, valid=user is not None)

    @app.post("/reset/{token}", dependencies=[Depends(check_csrf)])
    def reset(request: Request, token: str, password: str = Form(...), db=Depends(db_dep)):
        user = read_reset_token(secret, token, db)
        if user is None:
            return render(request, "reset.html", token=token, valid=False)
        if len(password) < 8:
            return render(request, "reset.html", token=token, valid=True,
                          error="Use at least 8 characters for the password.")
        user.password_hash = hash_password(password)
        audit(db, None, user, "password_reset", "user", user.id)
        db.commit()
        request.session.clear()
        request.session["uid"] = user.id
        return back("/")
