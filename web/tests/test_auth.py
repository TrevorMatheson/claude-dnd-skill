"""S2: accounts — sign up, sign in, sign out, CSRF, rate limit, cookies.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S2.
Covers AC2, D5 (incl. "Changes after planning": HttpOnly, SameSite=Lax,
signed; Secure only with MYDM_COOKIE_SECURE), D30 (13+).

Names these tests assume (the build must provide them):
  routes   GET/POST /signup, GET/POST /signin, POST /signout
  fields   email, password, over_13 (sign-up checkbox), csrf_token
  session  Flask-Login's "_user_id" in the session cookie "mydm_session"
  clock    talecast_web.auth.clock() -> float seconds; the failed-login limiter
           reads time only through it, so tests can move time forward.

CSRF is ON in every test here (csrf_app passes WTF_CSRF_ENABLED=True).
The limiter is in-process; each test uses its own email so no state leaks.
"""
import uuid

import pytest

from conftest import (
    csrf_from, dispose_app, form_token, signed_in_user_id, signin, signout,
    signup, users_by_email,
)

PASSWORD = "correct horse battery staple"


def _email(tag="user"):
    return f"{tag}-{uuid.uuid4().hex[:8]}@example.test"


def _is_redirect(resp):
    return resp.status_code in (301, 302, 303)


# ── Pages and forms ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/signup", "/signin"])
def test_form_pages_render_with_csrf_token(csrf_client, path):
    resp = csrf_client.get(path)
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert csrf_from(html)
    assert 'name="email"' in html and 'name="password"' in html


def test_signup_page_has_13_or_older_checkbox(csrf_client):
    html = csrf_client.get("/signup").get_data(as_text=True)
    assert 'name="over_13"' in html
    assert 'type="checkbox"' in html
    assert "13" in html


# ── Hashing ──────────────────────────────────────────────────────────────────

def test_stored_hash_is_argon2id(csrf_app, csrf_client):
    email = _email()
    resp = signup(csrf_client, email, PASSWORD)
    assert _is_redirect(resp), f"sign-up gave {resp.status_code}"
    [user] = users_by_email(csrf_app, email)
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash
    from argon2 import PasswordHasher
    assert PasswordHasher().verify(user.password_hash, PASSWORD)


def test_signup_records_age_confirmed(csrf_app, csrf_client):
    email = _email()
    signup(csrf_client, email, PASSWORD)
    [user] = users_by_email(csrf_app, email)
    assert user.age_confirmed is True


# ── Sign up, sign out, sign in ───────────────────────────────────────────────

def test_signup_signout_signin_round_trip(csrf_app, csrf_client):
    email = _email()

    resp = signup(csrf_client, email, PASSWORD)
    assert _is_redirect(resp), f"sign-up gave {resp.status_code}"
    [user] = users_by_email(csrf_app, email)
    assert signed_in_user_id(csrf_client) == str(user.id), "sign-up should sign in"

    resp = signout(csrf_client)
    assert _is_redirect(resp), f"sign-out gave {resp.status_code}"
    assert signed_in_user_id(csrf_client) is None

    resp = signin(csrf_client, email, PASSWORD)
    assert _is_redirect(resp), f"sign-in gave {resp.status_code}"
    assert signed_in_user_id(csrf_client) == str(user.id)


def test_signin_wrong_password_is_refused(csrf_app, csrf_client):
    email = _email()
    signup(csrf_client, email, PASSWORD)
    signout(csrf_client)
    resp = signin(csrf_client, email, "not the password")
    assert not _is_redirect(resp)
    assert resp.status_code in (200, 400, 401)
    assert signed_in_user_id(csrf_client) is None


def test_signin_unknown_email_is_refused(csrf_client):
    resp = signin(csrf_client, _email("nobody"), PASSWORD)
    assert not _is_redirect(resp)
    assert resp.status_code in (200, 400, 401)
    assert signed_in_user_id(csrf_client) is None


def test_signout_is_post_only(csrf_client):
    """A GET must not sign anyone out (a link or image could do it)."""
    email = _email()
    signup(csrf_client, email, PASSWORD)
    before = signed_in_user_id(csrf_client)
    assert before is not None
    resp = csrf_client.get("/signout")
    assert resp.status_code == 405
    assert signed_in_user_id(csrf_client) == before


# ── 13+ and duplicates ──────────────────────────────────────────────────────

def test_signup_without_13_box_is_refused(csrf_app, csrf_client):
    email = _email()
    resp = signup(csrf_client, email, PASSWORD, over_13=False)
    assert not _is_redirect(resp), "sign-up without the 13+ box was accepted"
    assert resp.status_code in (200, 400)
    assert users_by_email(csrf_app, email) == []
    assert signed_in_user_id(csrf_client) is None


def test_duplicate_email_is_refused(csrf_app, make_app):
    email = _email()
    first = csrf_app.test_client()
    assert _is_redirect(signup(first, email, PASSWORD))

    second = csrf_app.test_client()
    resp = signup(second, email, "a different password 123")
    assert not _is_redirect(resp), "a second account with the same email was made"
    assert resp.status_code in (200, 400, 409)
    assert len(users_by_email(csrf_app, email)) == 1
    assert signed_in_user_id(second) is None


# ── CSRF ─────────────────────────────────────────────────────────────────────

def test_csrf_is_on_even_in_testing(csrf_app):
    assert csrf_app.config.get("TESTING") is True
    assert csrf_app.extensions.get("csrf") is not None, "CSRFProtect not registered"


def test_signup_post_without_csrf_token_gives_400(csrf_app, csrf_client):
    email = _email()
    csrf_client.get("/signup")  # a session exists, but the form omits the token
    resp = csrf_client.post("/signup", data={
        "email": email, "password": PASSWORD, "over_13": "y"})
    assert resp.status_code == 400
    assert users_by_email(csrf_app, email) == []


def test_signin_post_without_csrf_token_gives_400(csrf_client):
    email = _email()
    signup(csrf_client, email, PASSWORD)
    signout(csrf_client)
    csrf_client.get("/signin")
    resp = csrf_client.post("/signin", data={"email": email, "password": PASSWORD})
    assert resp.status_code == 400
    assert signed_in_user_id(csrf_client) is None


def test_signin_post_with_wrong_csrf_token_gives_400(csrf_client):
    email = _email()
    signup(csrf_client, email, PASSWORD)
    signout(csrf_client)
    csrf_client.get("/signin")
    resp = csrf_client.post("/signin", data={
        "csrf_token": "forged", "email": email, "password": PASSWORD})
    assert resp.status_code == 400
    assert signed_in_user_id(csrf_client) is None


def test_signout_post_without_csrf_token_gives_400(csrf_client):
    signup(csrf_client, _email(), PASSWORD)
    before = signed_in_user_id(csrf_client)
    resp = csrf_client.post("/signout")
    assert resp.status_code == 400
    assert signed_in_user_id(csrf_client) == before


def test_json_post_accepts_x_csrftoken_header(csrf_app, csrf_client):
    """Plan S2: CSRFProtect covers JSON POSTs via the X-CSRFToken header."""
    email = _email()
    signup(csrf_client, email, PASSWORD)
    token = csrf_client.talecast_last_csrf  # read from the sign-up form, same session
    resp = csrf_client.post("/signout", headers={"X-CSRFToken": token})
    assert resp.status_code != 400
    assert signed_in_user_id(csrf_client) is None


# ── Failed-login limiter ─────────────────────────────────────────────────────

class _Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    from talecast_web import auth
    assert callable(getattr(auth, "clock", None)), \
        "talecast_web.auth.clock() is the limiter's time source"
    fake = _Clock()
    monkeypatch.setattr(auth, "clock", fake)
    return fake


def test_sixth_attempt_inside_60s_is_429_then_accepted_after(csrf_app, clock):
    email = _email("limited")
    c = csrf_app.test_client()
    assert _is_redirect(signup(c, email, PASSWORD))
    signout(c)

    t0 = clock.now
    for i in range(5):
        resp = signin(c, email, f"wrong password {i}")
        assert resp.status_code != 429, f"bad attempt {i + 1} was already limited"
        assert not _is_redirect(resp)
    assert signed_in_user_id(c) is None

    clock.now = t0 + 10
    resp = signin(c, email, PASSWORD)
    assert resp.status_code == 429, "sixth attempt inside 60 s should be refused"
    assert signed_in_user_id(c) is None

    clock.now = t0 + 75  # more than 60 s after every attempt so far
    resp = signin(c, email, PASSWORD)
    assert _is_redirect(resp), f"after 60 s the right password gave {resp.status_code}"
    assert signed_in_user_id(c) is not None


def test_four_failures_do_not_block_the_right_password(csrf_app, clock):
    email = _email("four")
    c = csrf_app.test_client()
    signup(c, email, PASSWORD)
    signout(c)
    for i in range(4):
        signin(c, email, f"wrong {i}")
    resp = signin(c, email, PASSWORD)
    assert _is_redirect(resp)
    assert signed_in_user_id(c) is not None


def test_limit_is_per_email(csrf_app, clock):
    """Five failures for one email do not lock out another email (same IP)."""
    locked, other = _email("locked"), _email("other")
    c = csrf_app.test_client()
    signup(c, other, PASSWORD)
    signout(c)
    for i in range(5):
        signin(c, locked, f"wrong {i}")
    assert signin(c, locked, PASSWORD).status_code == 429
    resp = signin(c, other, PASSWORD)
    assert _is_redirect(resp)


def test_limit_is_per_ip(csrf_app, clock):
    """Five failures from one IP do not lock the same email out from another IP."""
    email = _email("ip")
    c = csrf_app.test_client()
    signup(c, email, PASSWORD)
    signout(c)
    for i in range(5):
        signin(c, email, f"wrong {i}", environ_base={"REMOTE_ADDR": "10.0.0.1"})
    assert signin(c, email, PASSWORD,
                  environ_base={"REMOTE_ADDR": "10.0.0.1"}).status_code == 429
    resp = signin(c, email, PASSWORD, environ_base={"REMOTE_ADDR": "10.0.0.2"})
    assert _is_redirect(resp)


# ── Session cookie (D5 as changed after planning) ────────────────────────────

def _session_set_cookie(resp):
    cookies = [h for h in resp.headers.getlist("Set-Cookie")
               if h.split("=", 1)[0].strip() == "mydm_session"]
    assert cookies, "sign-in did not set the mydm_session cookie: " \
        + repr(resp.headers.getlist("Set-Cookie"))
    return [p.strip().lower() for p in cookies[-1].split(";")]


def _signin_response(app):
    c = app.test_client()
    email = _email("cookie")
    signup(c, email, PASSWORD)
    signout(c)
    return signin(c, email, PASSWORD)


def test_session_cookie_is_httponly_lax_not_secure_by_default(csrf_app):
    resp = _signin_response(csrf_app)
    assert _is_redirect(resp)
    parts = _session_set_cookie(resp)
    assert "httponly" in parts
    assert "samesite=lax" in parts
    assert "secure" not in parts


def test_session_cookie_secure_when_config_on(make_app):
    app = make_app(WTF_CSRF_ENABLED=True, MYDM_COOKIE_SECURE="1")
    try:
        parts = _session_set_cookie(_signin_response(app))
        assert "secure" in parts
        assert "httponly" in parts
        assert "samesite=lax" in parts
    finally:
        dispose_app(app)


def test_session_cookie_secure_when_env_on(make_app, monkeypatch):
    monkeypatch.setenv("MYDM_COOKIE_SECURE", "1")
    app = make_app(WTF_CSRF_ENABLED=True)
    try:
        parts = _session_set_cookie(_signin_response(app))
        assert "secure" in parts
    finally:
        dispose_app(app)


def test_session_cookie_is_signed(csrf_app):
    """A tampered session cookie must not sign anyone in."""
    c = csrf_app.test_client()
    signup(c, _email("signed"), PASSWORD)
    cookie = c.get_cookie("mydm_session")
    assert cookie is not None
    value = cookie.value
    tampered = value[:-4] + ("AAAA" if not value.endswith("AAAA") else "BBBB")
    c2 = csrf_app.test_client()
    c2.set_cookie("mydm_session", tampered)
    assert signed_in_user_id(c2) is None
