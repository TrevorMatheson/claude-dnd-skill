"""Accounts: sign up, sign in, sign out, the failed-login limiter (spec D5, D30, AC2).

Passwords are hashed with argon2id. Flask-Login keeps the signed-in user in
the signed session cookie `mydm_session`. Every form and JSON POST needs a
CSRF token (CSRFProtect, set up in create_app).
"""
import ipaddress
import re
import threading
import time
from collections import defaultdict, deque

import sqlalchemy as sa
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, url_for)
from flask_login import LoginManager, UserMixin, login_user, logout_user

from .models import User

bp = Blueprint("auth", __name__)
login_manager = LoginManager()
login_manager.login_view = "auth.signin"

_hasher = PasswordHasher()

# ── Failed-login limiter: 5 failures per (IP, email) per 60 s; the sixth is refused.
LIMIT = 5
WINDOW = 60.0
_failures: "dict[tuple, deque]" = defaultdict(deque)
_failures_lock = threading.Lock()


def clock() -> float:
    """The limiter's time source (tests replace it)."""
    return time.time()


def _key(email: str) -> tuple:
    return (request.remote_addr or "?", email)


def _recent(key: tuple) -> deque:
    now = clock()
    q = _failures[key]
    while q and now - q[0] >= WINDOW:
        q.popleft()
    return q


def _limited(email: str) -> bool:
    with _failures_lock:
        return len(_recent(_key(email))) >= LIMIT


def _record_failure(email: str) -> None:
    with _failures_lock:
        _recent(_key(email)).append(clock())


def _clear_failures(email: str) -> None:
    with _failures_lock:
        _failures.pop(_key(email), None)


# ── Users ───────────────────────────────────────────────────────────────────

class SiteUser(UserMixin):
    """What Flask-Login holds for a signed-in account."""

    def __init__(self, user: User):
        self.id = str(user.id)
        self.email = user.email


def normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _sessions():
    return current_app.extensions["talecast_sessions"]


def find_user(session, email: str):
    return session.scalars(sa.select(User).where(User.email == normalise_email(email))).first()


@login_manager.user_loader
def _load_user(user_id: str):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with _sessions()() as s:
        user = s.get(User, uid)
        return SiteUser(user) if user else None


# ── The one-time import (D14, plan S12) ────────────────────────────────────

def _is_loopback(addr) -> bool:
    """True for 127.0.0.0/8 and ::1. Only the socket's address counts:
    X-Forwarded-For is never trusted for this."""
    try:
        ip = ipaddress.ip_address((addr or "").split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def _import_for(user_id) -> None:
    """The first account signed in on the laptop itself owns the import of the
    campaigns already on disk. A failed import never fails the sign-in."""
    if not _is_loopback(request.remote_addr):
        return
    try:
        from .campaigns import importer
        importer.run_once(current_app, int(user_id))
    except Exception:  # noqa: BLE001 - the CLI can always import later
        current_app.logger.exception("importing existing campaigns failed")


# ── Pages ───────────────────────────────────────────────────────────────────

MIN_PASSWORD = 8
_NEXT = re.compile(r"^/[A-Za-z0-9/_?=&%.-]*$")


def safe_next():
    """Where to go after signing in (a join page, or the page that asked for
    a sign-in): a path on this site only, never another site."""
    value = (request.values.get("next") or "").strip()
    if not _NEXT.match(value) or value.startswith("//"):
        return None
    return value


def _after_signin():
    return redirect(safe_next() or url_for("pages.home"), code=303)


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return render_template("auth/signup.html", next_url=safe_next())
    email = normalise_email(request.form.get("email"))
    password = request.form.get("password") or ""
    errors = []
    if "@" not in email or len(email) > 254:
        errors.append("Enter a valid email address.")
    if len(password) < MIN_PASSWORD:
        errors.append(f"Use a password of at least {MIN_PASSWORD} characters.")
    if request.form.get("over_13") != "y":
        errors.append("You need to be 13 or older to make an account. "
                      "Younger players can join a game as a guest.")
    if errors:
        return render_template("auth/signup.html", next_url=safe_next(), errors=errors, email=email), 400
    with _sessions()() as s:
        if find_user(s, email):
            return render_template("auth/signup.html", next_url=safe_next(), email=email, errors=[
                "There's already an account with that email. Sign in instead."]), 409
        user = User(email=email, password_hash=hash_password(password), age_confirmed=True)
        s.add(user)
        try:
            s.commit()
        except sa.exc.IntegrityError:
            s.rollback()
            return render_template("auth/signup.html", next_url=safe_next(), email=email, errors=[
                "There's already an account with that email. Sign in instead."]), 409
        login_user(SiteUser(user))
        uid = user.id
    _import_for(uid)
    return _after_signin()


@bp.route("/signin", methods=["GET", "POST"])
def signin():
    if request.method == "GET":
        return render_template("auth/signin.html", next_url=safe_next())
    email = normalise_email(request.form.get("email"))
    password = request.form.get("password") or ""
    if _limited(email):
        return render_template("auth/signin.html", next_url=safe_next(), email=email, errors=[
            "Too many tries. Wait a minute, then try again."]), 429
    with _sessions()() as s:
        user = find_user(s, email)
        ok = user is not None and check_password(user.password_hash, password)
        if ok and _hasher.check_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
            s.commit()
    if not ok:
        _record_failure(email)
        return render_template("auth/signin.html", next_url=safe_next(), email=email, errors=[
            "That email and password don't match."]), 401
    _clear_failures(email)
    login_user(SiteUser(user))
    _import_for(user.id)
    return _after_signin()


@bp.post("/signout")
def signout():
    logout_user()
    return redirect(url_for("pages.home"), code=303)


# ── The local reset command (D7, AC3) ─────────────────────────────────────

def reset_password(app, email: str, password: str) -> bool:
    """Set a new password for an account. False when there is no such account."""
    with app.extensions["talecast_sessions"]() as s:
        user = find_user(s, email)
        if user is None:
            return False
        user.password_hash = hash_password(password)
        s.commit()
    with _failures_lock:
        for key in [k for k in _failures if k[1] == normalise_email(email)]:
            _failures.pop(key, None)
    return True
