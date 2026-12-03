"""S1: web app skeleton — factory, config, database, migrations, /healthz.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S1.
Covers AC1 (unit part), AC14 (/healthz), D1, D2, D4, D25.
"""
import os
import pathlib
import subprocess

import pytest
import sqlalchemy as sa

from conftest import REPO_ROOT, WEB_DIR

DISPLAY_STATIC = REPO_ROOT / "skills" / "dnd" / "display" / "static"
TOKENS_CSS = DISPLAY_STATIC / "tv" / "tokens.css"


def _schema(url):
    """{table: sorted column names} plus the alembic revision, for comparing."""
    engine = sa.create_engine(url)
    try:
        insp = sa.inspect(engine)
        tables = {
            t: sorted(c["name"] for c in insp.get_columns(t))
            for t in insp.get_table_names()
        }
        version = None
        if "alembic_version" in tables:
            with engine.connect() as conn:
                version = sorted(
                    r[0] for r in conn.execute(sa.text("SELECT version_num FROM alembic_version"))
                )
        return tables, version
    finally:
        engine.dispose()


def _find_table(tables, *names):
    for name in names:
        if name in tables:
            return name
    return None


def _dispose(app):
    """Release SQLite file handles so Windows can clean up tmp dirs."""
    for value in list(app.extensions.values()) + [app.config.get("MYDM_ENGINE")]:
        dispose = getattr(value, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                pass


# ── create_app and the database ──────────────────────────────────────────────

def test_create_app_creates_db_file(make_app, db_path):
    assert not db_path.exists()
    app = make_app()
    assert db_path.exists(), "create_app should create the SQLite file at MYDM_DATABASE_URL"
    _dispose(app)


def test_create_app_creates_user_and_guest_tables(make_app, db_url):
    app = make_app()
    tables, _ = _schema(db_url)
    user = _find_table(tables, "user", "users")
    guest = _find_table(tables, "guest", "guests")
    assert user, f"no User table; tables are {sorted(tables)}"
    assert guest, f"no Guest table; tables are {sorted(tables)}"
    assert "email" in tables[user]
    assert "age_confirmed" in tables[user]
    assert "key" in tables[guest]
    assert "display_name" in tables[guest]
    _dispose(app)


def test_create_app_runs_alembic_upgrade_on_start(make_app, db_url):
    app = make_app()
    _, version = _schema(db_url)
    assert version, "create_app should stamp the database via alembic upgrade head"
    assert len(version) == 1
    _dispose(app)


def test_second_start_leaves_schema_unchanged(make_app, db_url):
    app1 = make_app()
    first = _schema(db_url)
    _dispose(app1)
    app2 = make_app()
    second = _schema(db_url)
    _dispose(app2)
    assert first[0], "first start created no tables"
    assert second == first


def test_database_url_comes_from_environment(monkeypatch, tmp_path):
    from talecast_web import create_app

    env_db = tmp_path / "from-env.db"
    monkeypatch.setenv("MYDM_DATABASE_URL", "sqlite:///" + env_db.as_posix())
    app = create_app({"TESTING": True, "MYDM_SECRET_KEY": "test"})
    assert env_db.exists(), "MYDM_DATABASE_URL from the environment was not used"
    _dispose(app)


def test_models_expose_user_and_guest():
    from talecast_web import models

    assert hasattr(models, "User")
    assert hasattr(models, "Guest")


# ── migrations ───────────────────────────────────────────────────────────────

def test_alembic_ini_and_migrations_exist():
    assert (WEB_DIR / "alembic.ini").is_file()
    assert (WEB_DIR / "migrations" / "env.py").is_file()
    assert (WEB_DIR / "migrations" / "script.py.mako").is_file()


def test_alembic_has_exactly_one_head(monkeypatch):
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    ini = WEB_DIR / "alembic.ini"
    assert ini.is_file(), "web/alembic.ini is missing"
    # Same as running `alembic heads` from web/.
    monkeypatch.chdir(WEB_DIR)
    cfg = Config(str(ini))
    script = ScriptDirectory.from_config(cfg)
    assert pathlib.Path(script.dir).resolve() == (WEB_DIR / "migrations").resolve()
    heads = script.get_heads()
    assert len(heads) == 1, f"expected one alembic head, got {heads}"


# ── /healthz ────────────────────────────────────────────────────────────────

def test_healthz_reports_ok(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"ok": True, "db": "ok"}


# ── never writes under the repo ──────────────────────────────────────────────

def _repo_files():
    """Every untracked or ignored file in the repo, minus Python/pytest caches."""
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--ignored"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    ).stdout
    keep = set()
    for line in out.splitlines():
        path = line[3:].strip().strip('"')
        if "__pycache__" in path or ".pytest_cache" in path:
            continue
        keep.add(path)
    return keep


def test_default_database_lives_under_data_root_not_repo(sandbox, monkeypatch):
    from talecast_web import create_app

    monkeypatch.delenv("MYDM_DATABASE_URL", raising=False)
    before = _repo_files()
    app = create_app({"TESTING": True})
    resp = app.test_client().get("/healthz")
    assert resp.status_code == 200

    expected = sandbox["data_root"] / "web" / "mydm.db"
    assert expected.is_file(), f"default database should be at {expected}"
    assert REPO_ROOT not in expected.resolve().parents

    new = _repo_files() - before
    assert not new, f"the app wrote into the repo: {sorted(new)}"
    _dispose(app)


def test_secret_key_is_not_written_into_repo(sandbox, monkeypatch, db_url):
    from talecast_web import create_app

    before = _repo_files()
    app = create_app({"TESTING": True, "MYDM_DATABASE_URL": db_url})
    assert app.config.get("SECRET_KEY") or app.secret_key, "no secret key configured"
    new = _repo_files() - before
    assert not new, f"the app wrote into the repo: {sorted(new)}"
    _dispose(app)


# ── /game-static ────────────────────────────────────────────────────────────

def test_game_static_serves_tokens_css(client):
    resp = client.get("/game-static/tv/tokens.css")
    assert resp.status_code == 200
    assert resp.mimetype == "text/css"
    assert resp.data == TOKENS_CSS.read_bytes()


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_game_static_is_read_only(client, method):
    resp = getattr(client, method)("/game-static/tv/tokens.css", data=b"x")
    assert resp.status_code in (403, 405), f"{method.upper()} was not refused: {resp.status_code}"
    assert TOKENS_CSS.read_bytes() != b"x"


@pytest.mark.parametrize("path", [
    "/game-static/../x",
    "/game-static/../dnd-display-app.py",
    "/game-static/%2e%2e/dnd-display-app.py",
    "/game-static/..%2fdnd-display-app.py",
    "/game-static/..%2Fdnd-display-app.py",
    "/game-static/..%5cdnd-display-app.py",
    "/game-static/tv/..%2f..%2fdnd-display-app.py",
    "/game-static/tv/../../dnd-display-app.py",
])
def test_game_static_refuses_path_traversal(client, path):
    # Positive control first: without it a missing route would pass as 404.
    assert client.get("/game-static/tv/tokens.css").status_code == 200
    resp = client.get(path)
    assert resp.status_code == 404, f"{path} gave {resp.status_code}"
    secret = (REPO_ROOT / "skills" / "dnd" / "display" / "dnd-display-app.py").read_bytes()[:200]
    assert secret not in resp.data, f"{path} leaked a file outside static/"


# ── base template ───────────────────────────────────────────────────────────

def test_base_template_file_references_tokens_css():
    base = WEB_DIR / "templates" / "base.html"
    assert base.is_file(), "web/templates/base.html is missing"
    assert "/game-static/tv/tokens.css" in base.read_text(encoding="utf-8")


def test_base_template_renders_tokens_css_link(app):
    from flask import render_template

    with app.test_request_context("/"):
        html = render_template("base.html")
    assert "/game-static/tv/tokens.css" in html


# ── dependencies (D25) ─────────────────────────────────────────────────────

def test_web_requirements_list_the_d25_packages():
    req = WEB_DIR / "requirements.txt"
    assert req.is_file(), "web/requirements.txt is missing"
    text = req.read_text(encoding="utf-8").lower()
    for pkg in ("flask", "sqlalchemy", "alembic", "flask-login", "flask-wtf", "argon2-cffi"):
        assert pkg in text, f"{pkg} missing from web/requirements.txt"
    assert "psycopg" not in text, "the Postgres driver belongs in requirements-hosted.txt"


def test_root_requirements_include_display_and_web():
    req = REPO_ROOT / "requirements.txt"
    assert req.is_file(), "root requirements.txt is missing"
    text = req.read_text(encoding="utf-8").replace("\\", "/")
    assert "skills/dnd/display/requirements.txt" in text
    assert "web/requirements.txt" in text
