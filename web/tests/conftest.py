"""pytest setup for the web app: keep every test away from real data.

This mirrors tests/__init__.py for the game suite. At import time (before any
test module imports talecast_web) it points the data root, runtime dir, TTS cache
and home directory at a throwaway temp directory, so neither the site nor the
repo game code it imports can touch ~/.claude/dnd or the code folder.

It also puts web/ on sys.path so tests can `import talecast_web`.

Run from the repo (worktree) root:

    python -m pytest web/tests

Do not add an __init__.py to web/tests: the repo's own tests/ package is named
"tests" and the two would clash.
"""
import atexit
import os
import pathlib
import shutil
import sys
import tempfile

import pytest

WEB_DIR = pathlib.Path(__file__).resolve().parents[1]
REPO_ROOT = WEB_DIR.parent

if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))

REAL_HOME = os.path.expanduser("~")

if not os.environ.get("DND_TEST_SANDBOX"):
    _sandbox = pathlib.Path(tempfile.mkdtemp(prefix="talecast-web-tests-"))
    _home = _sandbox / "home"
    _home.mkdir()
    os.environ["DND_TEST_SANDBOX"] = str(_sandbox)
    os.environ["DND_TEST_REAL_HOME"] = REAL_HOME
    os.environ["DND_CAMPAIGN_ROOT"] = str(_sandbox / "dnd")
    os.environ["DND_RUNTIME_DIR"] = str(_sandbox / "dnd" / ".runtime")
    os.environ["DND_TTS_CACHE_DIR"] = str(_sandbox / "tts-cache")
    # Nothing listens on the discard port: a call to the live TV/game server
    # gets "connection refused" instead of reaching a real game.
    os.environ["DND_DISPLAY_URL"] = "http://127.0.0.1:9"
    for _k in ("GEMINI_API_KEY", "DND_TTS_KEY", "GOOGLE_API_KEY"):
        os.environ.pop(_k, None)
    os.environ["HOME"] = str(_home)
    os.environ["USERPROFILE"] = str(_home)
    atexit.register(shutil.rmtree, str(_sandbox), ignore_errors=True)

# No site setting may leak in from the developer's shell.
for _k in list(os.environ):
    if _k.startswith("MYDM_"):
        os.environ.pop(_k)
os.environ["MYDM_GAME_URL"] = "http://127.0.0.1:9"
os.environ["MYDM_COMPANION"] = "fake"

SANDBOX = pathlib.Path(os.environ["DND_TEST_SANDBOX"])
DATA_ROOT = pathlib.Path(os.environ["DND_CAMPAIGN_ROOT"])
RUNTIME_DIR = pathlib.Path(os.environ["DND_RUNTIME_DIR"])


@pytest.fixture
def sandbox():
    """The temp data root, runtime dir and repo root the tests run against."""
    return {
        "sandbox": SANDBOX,
        "data_root": DATA_ROOT,
        "runtime_dir": RUNTIME_DIR,
        "repo_root": REPO_ROOT,
        "web_dir": WEB_DIR,
    }


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "talecast-test.db"


# TALECAST_TEST_DATABASE_URL runs the database tests on another server (the CI
# Postgres job). Every test starts from an empty public schema, so point it only
# at a throwaway database. MYDM_DATABASE_URL is never used here: it is cleared
# above so a developer's real database can't be touched.
TEST_DATABASE_URL = os.environ.get("TALECAST_TEST_DATABASE_URL", "").strip()


def _empty_database(url):
    import sqlalchemy as _sa
    engine = _sa.create_engine(url, poolclass=_sa.pool.NullPool)
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                # Fail loudly, rather than hang, if a test left a transaction open.
                conn.execute(_sa.text("SET LOCAL lock_timeout = '15s'"))
                conn.execute(_sa.text("DROP SCHEMA public CASCADE"))
                conn.execute(_sa.text("CREATE SCHEMA public"))
            else:
                meta = _sa.MetaData()
                meta.reflect(conn)
                meta.drop_all(conn)
    finally:
        engine.dispose()


@pytest.fixture
def db_url(db_path):
    if TEST_DATABASE_URL:
        _empty_database(TEST_DATABASE_URL)
        return TEST_DATABASE_URL
    return "sqlite:///" + db_path.as_posix()


@pytest.fixture
def make_app(db_url):
    """Build an app on a temp SQLite file; extra config overrides defaults."""
    from talecast_web import create_app

    def _make(**overrides):
        config = {
            "TESTING": True,
            "MYDM_DATABASE_URL": db_url,
            "MYDM_SECRET_KEY": "test-secret-key",
        }
        config.update(overrides)
        return create_app(config)

    return _make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app):
    return app.test_client()


# ── Account helpers (S2 onward) ──────────────────────────────────────────────
# Route and field names the S2 tests assume (see web/tests/test_auth.py):
#   GET/POST /signup  fields: email, password, over_13 (checkbox, value "y")
#   GET/POST /signin  fields: email, password
#   POST     /signout
#   Flask-WTF hidden field: csrf_token

import re as _re

_CSRF_RE = _re.compile(
    r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"'
    r'|<input[^>]*value="([^"]+)"[^>]*name="csrf_token"'
)


def csrf_from(html: str) -> str:
    """The CSRF token from a rendered form; fails the test if there is none."""
    m = _CSRF_RE.search(html)
    assert m, "no csrf_token hidden field in the rendered form"
    return m.group(1) or m.group(2)


def form_token(client, path: str) -> str:
    resp = client.get(path)
    assert resp.status_code == 200, f"GET {path} gave {resp.status_code}"
    token = csrf_from(resp.get_data(as_text=True))
    client.talecast_last_csrf = token
    return token


def signup(client, email, password, over_13=True):
    data = {"csrf_token": form_token(client, "/signup"),
            "email": email, "password": password}
    if over_13:
        data["over_13"] = "y"
    return client.post("/signup", data=data)


def signin(client, email, password, **kw):
    data = {"csrf_token": form_token(client, "/signin"),
            "email": email, "password": password}
    return client.post("/signin", data=data, **kw)


def signout(client):
    """POST /signout with the session's CSRF token.

    The token comes from /signin if it still renders a form while signed in;
    otherwise the last token this client read (same session) is reused.
    """
    resp = client.get("/signin")
    if resp.status_code == 200 and "csrf_token" in resp.get_data(as_text=True):
        token = csrf_from(resp.get_data(as_text=True))
    else:
        token = getattr(client, "talecast_last_csrf", None)
        assert token, "no CSRF token available to sign out with"
    return client.post("/signout", data={"csrf_token": token})


def signed_in_user_id(client):
    """Flask-Login keeps the signed-in user's id in the session as _user_id."""
    with client.session_transaction() as sess:
        return sess.get("_user_id")


def dispose_app(app):
    """Release SQLite file handles so Windows can clean up tmp dirs."""
    for value in list(app.extensions.values()) + [app.config.get("MYDM_ENGINE")]:
        dispose = getattr(value, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                pass


def users_by_email(app, email):
    from talecast_web.models import User
    import sqlalchemy as _sa
    with app.extensions["talecast_sessions"]() as s:
        return list(s.scalars(_sa.select(User).where(User.email == email)))


@pytest.fixture
def csrf_app(make_app):
    """An app with CSRF on, as in production (TESTING must not turn it off)."""
    app = make_app(WTF_CSRF_ENABLED=True)
    yield app
    dispose_app(app)


@pytest.fixture
def csrf_client(csrf_app):
    return csrf_app.test_client()
