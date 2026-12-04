"""Settings (/account): the account's own Claude API key (spec D43).

The key is checked with one free call (the Models list) before it is saved,
stored Fernet-encrypted (secrets.py), and shown only as its last 4
characters. It is never sent back to the browser, logged, or written to a
character or campaign file.

Hooks on app.extensions (tests set them; nothing here touches the network
when they are set):
    talecast_anthropic_client  factory(api_key) -> client   (default: anthropic.Anthropic)
    talecast_key_check         check(api_key) -> None, or raises ValueError(reason)

Guard: sign-in first (redirect to /signin), then CSRF (400).
"""
import sqlalchemy as sa
from cryptography.fernet import InvalidToken
from flask import (Blueprint, current_app, flash, get_flashed_messages, redirect,
                   render_template, request, url_for)
from flask_login import current_user

from . import csrf
from . import secrets as site_secrets
from .models import ApiKey

bp = Blueprint("account", __name__, url_prefix="/account")
csrf.exempt(bp)   # checked in _guard(), after the sign-in check

MAX_KEY = 500
CONSOLE_URL = "https://console.anthropic.com/settings/keys"


@bp.before_request
def _guard():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.signin", next=request.path))
    if request.method == "POST":
        csrf.protect()
    return None


def _sessions(app=None):
    return (app or current_app).extensions["talecast_sessions"]


def _row(session, user_id):
    return session.scalars(sa.select(ApiKey).where(ApiKey.user_id == int(user_id))).first()


def saved_key(app, user_id):
    """The account's decrypted key, or None (no key, or it can't be read any more)."""
    with _sessions(app)() as s:
        row = _row(s, user_id)
        if row is None:
            return None
        try:
            return site_secrets.decrypt(app, row.secret)
        except (InvalidToken, ValueError):
            return None


def _check(api_key):
    check = current_app.extensions.get("talecast_key_check")
    if check is not None:
        check(api_key)
        return
    from .companion.api import check_key
    check_key(api_key, current_app.extensions.get("talecast_anthropic_client"))


def _page(error=None, status=200):
    with _sessions()() as s:
        row = _row(s, current_user.id)
        last4 = row.last4 if row else None
    notices = get_flashed_messages()
    return render_template("account.html", last4=last4, error=error, notices=notices,
                           console_url=CONSOLE_URL), status


@bp.get("")
def settings():
    return _page()


@bp.post("/api-key")
def save_key():
    api_key = (request.form.get("api_key") or "").strip()
    if not api_key:
        return _page("Paste your API key first.", 400)
    if len(api_key) > MAX_KEY or any(c.isspace() for c in api_key):
        return _page("That doesn't look like an API key. Copy it again from the Claude Console.",
                     400)
    try:
        _check(api_key)
    except ValueError as exc:
        return _page(str(exc) or "Claude refused that key.", 400)
    secret = site_secrets.encrypt(current_app, api_key)
    with _sessions()() as s:
        row = _row(s, current_user.id)
        if row is None:
            s.add(ApiKey(user_id=int(current_user.id), secret=secret, last4=api_key[-4:]))
        else:
            row.secret, row.last4 = secret, api_key[-4:]
        s.commit()
    flash("Your API key is saved. The helper now uses it.")
    return redirect(url_for("account.settings"), code=303)


@bp.post("/api-key/remove")
def remove_key():
    with _sessions()() as s:
        s.execute(sa.delete(ApiKey).where(ApiKey.user_id == int(current_user.id)))
        s.commit()
    flash("Your API key is removed.")
    return redirect(url_for("account.settings"), code=303)
