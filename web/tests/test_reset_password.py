"""S2: the local reset command (AC3, D7).

    python -m talecast_web reset-password EMAIL --password-stdin

Plan: docs/specs/2026-11-29-web-app.plan.md, step S2.
Assumes talecast_web.__main__.main(argv) -> int (or SystemExit with the code):
0 on success, 2 for an unknown email. The new password is read from stdin
(one line, trailing newline stripped). The command uses MYDM_DATABASE_URL.
"""
import io
import os
import subprocess
import sys
import uuid

import pytest

from conftest import (
    WEB_DIR, dispose_app, signed_in_user_id, signin, signout, signup,
    users_by_email,
)

OLD = "old password for reset 1"
NEW = "brand new password 2"


def _email():
    return f"reset-{uuid.uuid4().hex[:8]}@example.test"


def _is_redirect(resp):
    return resp.status_code in (301, 302, 303)


@pytest.fixture
def no_server(monkeypatch):
    """If main() falls through to running the site, fail instead of hanging."""
    import flask

    def _refuse(*a, **k):
        raise AssertionError("main() tried to start the web server instead of "
                             "running reset-password")

    monkeypatch.setattr(flask.Flask, "run", _refuse)


def _make_user(make_app, email):
    app = make_app(WTF_CSRF_ENABLED=True)
    try:
        c = app.test_client()
        assert _is_redirect(signup(c, email, OLD))
        [user] = users_by_email(app, email)
        return user.password_hash
    finally:
        dispose_app(app)


def _run_main(argv, stdin_text, monkeypatch):
    from talecast_web.__main__ import main
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))
    try:
        rc = main(argv)
    except SystemExit as exc:
        rc = exc.code
    return 0 if rc is None else rc


def _can_sign_in(make_app, email, password):
    app = make_app(WTF_CSRF_ENABLED=True)
    try:
        c = app.test_client()
        resp = signin(c, email, password)
        return _is_redirect(resp) and signed_in_user_id(c) is not None
    finally:
        dispose_app(app)


def _hash(make_app, email):
    app = make_app()
    try:
        [user] = users_by_email(app, email)
        return user.password_hash
    finally:
        dispose_app(app)


# ── In process ───────────────────────────────────────────────────────────────

def test_reset_changes_hash_and_new_password_signs_in(make_app, db_url, monkeypatch, no_server):
    email = _email()
    old_hash = _make_user(make_app, email)
    monkeypatch.setenv("MYDM_DATABASE_URL", db_url)

    rc = _run_main(["reset-password", email, "--password-stdin"], NEW + "\n", monkeypatch)
    assert rc == 0

    new_hash = _hash(make_app, email)
    assert new_hash != old_hash
    assert new_hash.startswith("$argon2id$")
    assert _can_sign_in(make_app, email, NEW)
    assert not _can_sign_in(make_app, email, OLD)


def test_reset_unknown_email_exits_2(make_app, db_url, monkeypatch, no_server):
    known = _email()
    old_hash = _make_user(make_app, known)
    monkeypatch.setenv("MYDM_DATABASE_URL", db_url)

    rc = _run_main(["reset-password", "nobody@example.test", "--password-stdin"],
                   NEW + "\n", monkeypatch)
    assert rc == 2
    assert _hash(make_app, known) == old_hash  # nobody else was touched


def test_reset_strips_trailing_newline_only(make_app, db_url, monkeypatch, no_server):
    """The stdin newline is not part of the password (Windows CRLF too)."""
    email = _email()
    _make_user(make_app, email)
    monkeypatch.setenv("MYDM_DATABASE_URL", db_url)
    rc = _run_main(["reset-password", email, "--password-stdin"], NEW + "\r\n", monkeypatch)
    assert rc == 0
    assert _can_sign_in(make_app, email, NEW)


# ── Subprocess, against a temp DB ────────────────────────────────────────────

def _cli(db_url, *args, stdin_text):
    env = dict(os.environ)
    env["MYDM_DATABASE_URL"] = db_url
    env["PYTHONPATH"] = str(WEB_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "talecast_web", *args],
        cwd=str(WEB_DIR), env=env, input=stdin_text, capture_output=True,
        text=True, timeout=30,
    )


def test_cli_subprocess_reset_and_unknown_email(make_app, db_url):
    email = _email()
    old_hash = _make_user(make_app, email)

    try:
        ok = _cli(db_url, "reset-password", email, "--password-stdin",
                  stdin_text=NEW + "\n")
    except subprocess.TimeoutExpired:
        pytest.fail("reset-password did not exit (it probably started the server)")
    assert ok.returncode == 0, ok.stderr
    assert NEW not in ok.stdout and NEW not in ok.stderr, "password echoed"
    assert _hash(make_app, email) != old_hash
    assert _can_sign_in(make_app, email, NEW)

    try:
        bad = _cli(db_url, "reset-password", "nobody@example.test", "--password-stdin",
                   stdin_text=NEW + "\n")
    except subprocess.TimeoutExpired:
        pytest.fail("reset-password did not exit (it probably started the server)")
    assert bad.returncode == 2, (bad.returncode, bad.stderr)
