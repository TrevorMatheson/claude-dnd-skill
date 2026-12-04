"""S12: one-time import of existing campaigns (AC10, D14 as changed 2026-11-30).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S12. Spec "Changes after
planning": imported campaigns KEEP the ruleset their state.md records (read
with paths.campaign_ruleset, so 2014 for a legacy file without the header);
the first account that signs in on the laptop (a loopback address) owns the
import; a CLI command can also assign an owner. Files are never written.

Builds on S9's Campaign model (contract: the docstring of
test_campaign_settings.py; fields owner_id, name, folder, difficulty,
length, ruleset, settings, applied_settings, imported, ...).

PROPOSED INTERFACE (the builder follows it)
===========================================

--- models + migration 0005 ---------------------------------------------------

web/migrations/versions/0005_import_run.py: revision "0005_import_run",
down_revision "0004_campaigns"; one alembic head.
    ImportRun  table "import_runs": id, owner_id (FK users.id, nullable),
               count (int), ran_at (DateTime tz). One row per run.

--- talecast_web/campaigns/importer.py -------------------------------------------

    candidates() -> list[str]
        Folder names under game.campaigns_dir() (= paths.campaigns_dir(), so
        DND_CAMPAIGN_ROOT moves it) that are directories holding a state.md,
        sorted. Reads only.
    run_once(app, owner_id) -> list[str]
        When an ImportRun row exists: returns [] and changes nothing.
        Otherwise, for each candidate with no Campaign record of that folder,
        adds a Campaign:
            owner_id   = owner_id
            folder     = the folder name
            name       = the text after "# Campaign:" on state.md's first
                         heading, stripped; the folder name when there is none
            ruleset    = paths.campaign_ruleset(folder) ("2014" when unset)
            imported   = True
            settings   = {}   (empty: "not set from the site")
            difficulty = a value of settings.DIFFICULTIES ("difficulty: x"
                         under ## Session Flags when valid, else "standard")
            length     = a value of settings.LENGTHS ("ongoing")
        then writes one ImportRun row, and returns the folders it imported.
        Never writes, renames or touches a file on disk.
    assign(app, owner_id) -> int
        The CLI's job: imports what run_once would (even when an ImportRun
        exists), then makes every imported=True Campaign owned by owner_id
        (records made on the site, imported=False, are left alone). Writes
        an ImportRun row when there is none. Returns how many imported
        records owner_id now has.

--- auth.py -------------------------------------------------------------------

    After a successful sign-in (POST /signin) - and after a sign-up, which
    signs the new account in - when request.remote_addr is a loopback
    address (127.0.0.0/8 or ::1), call importer.run_once(app, user.id).
    X-Forwarded-For is not trusted for this. An import error never fails
    the sign-in. Any other address never imports and writes no ImportRun.

--- __main__.py ---------------------------------------------------------------

    python -m talecast_web import-campaigns --owner EMAIL
        EMAIL matched like sign-in (trimmed, case-insensitive).
        Unknown email -> exit 2, a message on stderr naming the email,
        nothing changes. Else importer.assign(); prints a line with the
        count; exit 0. Never starts the server.

Run from the worktree root:
    python -m pytest web/tests/test_import.py -q
"""
import flask
import hashlib
import io
import itertools
import os
import pathlib
import re
import sys

import pytest
import sqlalchemy as sa

from conftest import WEB_DIR, dispose_app, signin, signup

PASSWORD = "correct horse battery staple"
_n = itertools.count()


# ── a scratch data root with two campaigns ──────────────────────────────────

SUNKEN_STATE = (
    "# Campaign: The Sunken Crown\n"
    "**Created:** 2026-10-01  **Last session:** 2026-11-20  **Session count:** 4  "
    "**Ruleset:** 2024\n\n"
    "## Current Situation\n- **Location:** The drowned chapel\n\n"
    "## Session Flags\ndifficulty: hard\nstory_tone: classic\n"
)
# A legacy file: no Ruleset field, CRLF line endings, a non-ASCII character.
OLD_ROAD_STATE = (
    "# Campaign: Old Road\r\n"
    "**Created:** 2025-05-01  **Last session:** 2025-06-01  **Session count:** 9\r\n\r\n"
    "## Current Situation\r\n- **Location:** The toll bridge — at dusk\r\n"
)


def _build_root(root: pathlib.Path):
    camps = root / "campaigns"
    (camps / "sunken-crown" / "characters").mkdir(parents=True)
    (camps / "sunken-crown" / "state.md").write_bytes(SUNKEN_STATE.encode("utf-8"))
    (camps / "sunken-crown" / "world.md").write_bytes(b"# World\nA flooded kingdom.\n")
    (camps / "sunken-crown" / "characters" / "Brannoc.md").write_bytes(
        b"# Brannoc\n**Class:** Fighter 3\n")
    (camps / "old-road").mkdir()
    (camps / "old-road" / "state.md").write_bytes(OLD_ROAD_STATE.encode("utf-8"))
    (camps / "old-road" / "npcs.md").write_bytes(b"# NPCs\r\n- Tollkeeper Brin\r\n")
    # Not campaigns: a folder without state.md, and a loose file.
    (camps / "notes-only").mkdir()
    (camps / "notes-only" / "notes.txt").write_bytes(b"just notes\n")
    (camps / "stray.md").write_bytes(b"# not a campaign folder\n")
    (root / "characters").mkdir()
    (root / "characters" / "Loner.md").write_bytes(b"# Loner\n")
    return root


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    root = _build_root(tmp_path / "dnd")
    monkeypatch.setenv("DND_CAMPAIGN_ROOT", str(root))
    return root


def _tree_hashes(root: pathlib.Path):
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        else:
            out[rel + "/"] = "dir"
    return out


# ── db helpers ───────────────────────────────────────────────────────────────

def _models():
    from talecast_web import models
    return models


def _sessions(app):
    return app.extensions["talecast_sessions"]


def _make_user(app, email):
    from talecast_web.auth import hash_password
    User = _models().User
    with _sessions(app)() as s:
        u = User(email=email, password_hash=hash_password(PASSWORD), age_confirmed=True)
        s.add(u)
        s.commit()
        return u.id


def _campaigns(app):
    Campaign = _models().Campaign
    with _sessions(app)() as s:
        rows = s.scalars(sa.select(Campaign).order_by(Campaign.folder)).all()
        return [dict(folder=c.folder, name=c.name, owner_id=c.owner_id, ruleset=c.ruleset,
                     imported=c.imported, settings=c.settings, difficulty=c.difficulty,
                     length=c.length) for c in rows]


def _import_runs(app):
    ImportRun = _models().ImportRun
    with _sessions(app)() as s:
        return s.scalars(sa.select(ImportRun)).all()


def _add_site_campaign(app, owner_id, folder, name="Site Made"):
    from talecast_web.campaigns import settings as cs
    Campaign = _models().Campaign
    with _sessions(app)() as s:
        s.add(Campaign(owner_id=owner_id, name=name, folder=folder, difficulty="standard",
                       length="ongoing", ruleset="2024", settings=cs.defaults(),
                       applied_settings=cs.defaults(), imported=False))
        s.commit()


def _email():
    return f"host{next(_n)}@example.com"


def _client(app, addr="127.0.0.1"):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = addr
    return c


def _signin_ok(client, email):
    resp = signin(client, email, PASSWORD)
    assert resp.status_code in (302, 303), f"sign-in gave {resp.status_code}"


@pytest.fixture
def imp_app(make_app, scratch):
    app = make_app()
    yield app
    dispose_app(app)


# ── migration ────────────────────────────────────────────────────────────────

def test_migration_0005_file_revises_0004():
    path = WEB_DIR / "migrations" / "versions" / "0005_import_run.py"
    assert path.is_file(), "web/migrations/versions/0005_import_run.py is missing"
    text = path.read_text(encoding="utf-8")
    assert re.search(r'revision\s*=\s*"0005_import_run"', text)
    assert re.search(r'down_revision\s*=\s*"0004_campaigns"', text)


def test_migration_adds_import_runs(app):
    insp = sa.inspect(app.extensions["talecast_db"])
    assert "import_runs" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("import_runs")}
    assert {"id", "owner_id", "count", "ran_at"} <= cols


def test_one_alembic_head():
    from alembic.script import ScriptDirectory
    from talecast_web import db
    script = ScriptDirectory.from_config(db.alembic_config("sqlite://"))
    assert script.get_heads() == ["0007_ended_codes"]


# ── the importer ─────────────────────────────────────────────────────────────

def test_candidates_are_folders_with_state_md(scratch):
    from talecast_web.campaigns import importer
    assert importer.candidates() == ["old-road", "sunken-crown"]


def _add_backup(root, name="sunken-crown.backup-20261112-221717"):
    """A `.backup-...` copy, as the game's backups leave in the data root."""
    bak = root / "campaigns" / name
    bak.mkdir()
    (bak / "state.md").write_bytes(SUNKEN_STATE.encode("utf-8"))
    return bak


@pytest.mark.parametrize("name", ["camp.backup-20261112-221717", "Old Road copy", "-leading"])
def test_folders_with_invalid_names_are_not_candidates(scratch, name):
    """D14 refined 2026-12-01: only valid folder names ([A-Za-z0-9_-], as
    files.folder_name gives them) are campaigns; the backups are skipped."""
    from talecast_web.campaigns import importer
    _add_backup(scratch, name)
    assert importer.candidates() == ["old-road", "sunken-crown"]


def test_backup_folder_is_not_imported(imp_app, scratch):
    from talecast_web.campaigns import importer
    _add_backup(scratch, "camp.backup-20261112-221717")
    before = _tree_hashes(scratch)
    done = importer.run_once(imp_app, _make_user(imp_app, _email()))
    assert sorted(done) == ["old-road", "sunken-crown"]
    assert [r["folder"] for r in _campaigns(imp_app)] == ["old-road", "sunken-crown"]
    assert _tree_hashes(scratch) == before


def test_first_run_imports_two_and_keeps_their_rulesets(imp_app):
    from talecast_web.campaigns import importer
    from talecast_web.campaigns import settings as cs
    uid = _make_user(imp_app, _email())
    done = importer.run_once(imp_app, uid)
    assert sorted(done) == ["old-road", "sunken-crown"]
    rows = _campaigns(imp_app)
    assert [r["folder"] for r in rows] == ["old-road", "sunken-crown"]
    by = {r["folder"]: r for r in rows}
    assert by["sunken-crown"]["ruleset"] == "2024", "keeps the ruleset state.md records"
    assert by["old-road"]["ruleset"] == "2014", "a legacy file without the header is 2014"
    assert by["sunken-crown"]["name"] == "The Sunken Crown"
    assert by["old-road"]["name"] == "Old Road"
    for r in rows:
        assert r["owner_id"] == uid
        assert r["imported"] is True
        assert r["settings"] == {}, "imported campaigns have empty settings"
        assert r["difficulty"] in cs.DIFFICULTIES
        assert r["length"] in cs.LENGTHS
    assert by["sunken-crown"]["difficulty"] == "hard", "reads the difficulty flag"
    assert len(_import_runs(imp_app)) == 1


def test_ruleset_matches_paths_campaign_ruleset(imp_app):
    from talecast_web.campaigns import importer
    from talecast_web import game
    importer.run_once(imp_app, _make_user(imp_app, _email()))
    for r in _campaigns(imp_app):
        assert r["ruleset"] == game.paths.campaign_ruleset(r["folder"])


def test_second_run_imports_none(imp_app):
    from talecast_web.campaigns import importer
    a = _make_user(imp_app, _email())
    b = _make_user(imp_app, _email())
    importer.run_once(imp_app, a)
    # a new campaign appears on disk after the first run: still not imported
    new = pathlib.Path(os.environ["DND_CAMPAIGN_ROOT"]) / "campaigns" / "later"
    new.mkdir()
    (new / "state.md").write_text("# Campaign: Later\n", encoding="utf-8")
    assert importer.run_once(imp_app, b) == []
    rows = _campaigns(imp_app)
    assert len(rows) == 2 and all(r["owner_id"] == a for r in rows)
    assert len(_import_runs(imp_app)) == 1


def test_folder_with_a_record_is_skipped(imp_app):
    from talecast_web.campaigns import importer
    uid = _make_user(imp_app, _email())
    other = _make_user(imp_app, _email())
    _add_site_campaign(imp_app, other, "sunken-crown")
    assert importer.run_once(imp_app, uid) == ["old-road"]
    by = {r["folder"]: r for r in _campaigns(imp_app)}
    assert by["sunken-crown"]["owner_id"] == other
    assert by["sunken-crown"]["imported"] is False
    assert by["sunken-crown"]["name"] == "Site Made"


def test_name_falls_back_to_the_folder(make_app, tmp_path, monkeypatch):
    from talecast_web.campaigns import importer
    root = tmp_path / "bare"
    (root / "campaigns" / "no-header").mkdir(parents=True)
    (root / "campaigns" / "no-header" / "state.md").write_text(
        "## Current Situation\n- nothing yet\n", encoding="utf-8")
    monkeypatch.setenv("DND_CAMPAIGN_ROOT", str(root))
    app = make_app()
    try:
        importer.run_once(app, _make_user(app, _email()))
        rows = _campaigns(app)
        assert [(r["folder"], r["name"], r["ruleset"]) for r in rows] == [
            ("no-header", "no-header", "2014")]
    finally:
        dispose_app(app)


def test_import_writes_nothing_to_disk(imp_app, scratch):
    from talecast_web.campaigns import importer
    before = _tree_hashes(scratch)
    importer.run_once(imp_app, _make_user(imp_app, _email()))
    assert len(_campaigns(imp_app)) == 2
    assert _tree_hashes(scratch) == before, "the import changed, added or removed a file"


# ── triggered by the first loopback sign-in ─────────────────────────────────

def test_first_loopback_signin_imports_for_that_user(imp_app, scratch):
    email = _email()
    uid = _make_user(imp_app, email)
    before = _tree_hashes(scratch)
    _signin_ok(_client(imp_app), email)
    rows = _campaigns(imp_app)
    assert sorted((r["folder"], r["ruleset"]) for r in rows) == [
        ("old-road", "2014"), ("sunken-crown", "2024")]
    assert all(r["owner_id"] == uid and r["imported"] is True and r["settings"] == {}
               for r in rows)
    assert len(_import_runs(imp_app)) == 1
    assert _tree_hashes(scratch) == before, "sign-in import changed a file"


def test_second_signin_imports_none(imp_app, scratch):
    a, b = _email(), _email()
    uid_a = _make_user(imp_app, a)
    _make_user(imp_app, b)
    _signin_ok(_client(imp_app), a)
    _signin_ok(_client(imp_app), b)
    _signin_ok(_client(imp_app), a)
    rows = _campaigns(imp_app)
    assert len(rows) == 2, f"expected 2 records, got {len(rows)}"
    assert all(r["owner_id"] == uid_a for r in rows), "the first account owns the import"
    assert len(_import_runs(imp_app)) == 1


def test_ipv6_loopback_imports(imp_app):
    email = _email()
    _make_user(imp_app, email)
    _signin_ok(_client(imp_app, "::1"), email)
    assert len(_campaigns(imp_app)) == 2


@pytest.mark.parametrize("addr", ["192.168.1.5", "10.0.0.7", "fe80::1"])
def test_non_loopback_signin_does_not_import(imp_app, addr):
    email = _email()
    _make_user(imp_app, email)
    _signin_ok(_client(imp_app, addr), email)
    assert _campaigns(imp_app) == []
    assert _import_runs(imp_app) == [], "a phone's sign-in must not use up the import"


def test_forwarded_for_loopback_is_not_trusted(imp_app):
    email = _email()
    _make_user(imp_app, email)
    c = _client(imp_app, "192.168.1.5")
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "127.0.0.1"
    _signin_ok(c, email)
    assert _campaigns(imp_app) == []


def test_phone_first_then_laptop_imports_for_the_laptop_user(imp_app):
    phone, laptop = _email(), _email()
    _make_user(imp_app, phone)
    uid = _make_user(imp_app, laptop)
    _signin_ok(_client(imp_app, "192.168.1.5"), phone)
    _signin_ok(_client(imp_app), laptop)
    rows = _campaigns(imp_app)
    assert len(rows) == 2 and all(r["owner_id"] == uid for r in rows)


def test_failed_signin_does_not_import(imp_app):
    email = _email()
    _make_user(imp_app, email)
    resp = signin(_client(imp_app), email, "wrong password!!")
    assert resp.status_code == 401
    assert _campaigns(imp_app) == [] and _import_runs(imp_app) == []


def test_loopback_signup_imports_for_the_new_account(imp_app):
    """Sign-up signs the account in: the host's very first visit on the laptop."""
    c = _client(imp_app)
    resp = signup(c, _email(), PASSWORD)
    assert resp.status_code in (302, 303)
    rows = _campaigns(imp_app)
    assert len(rows) == 2
    with c.session_transaction() as sess:
        uid = int(sess["_user_id"])
    assert all(r["owner_id"] == uid for r in rows)


def test_signin_still_works_when_the_import_fails(imp_app, monkeypatch):
    from talecast_web.campaigns import importer

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(importer, "run_once", boom)
    email = _email()
    _make_user(imp_app, email)
    c = _client(imp_app)
    _signin_ok(c, email)
    with c.session_transaction() as sess:
        assert sess.get("_user_id"), "the sign-in didn't stick"


# ── the CLI ──────────────────────────────────────────────────────────────────

@pytest.fixture
def no_server(monkeypatch):
    def _refuse(*a, **k):
        raise AssertionError("main() tried to start the web server")
    monkeypatch.setattr(flask.Flask, "run", _refuse)


def _run_cli(argv, monkeypatch, db_url):
    from talecast_web.__main__ import main
    monkeypatch.setenv("MYDM_DATABASE_URL", db_url)
    monkeypatch.setenv("MYDM_SECRET_KEY", "test-secret-key")
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    try:
        rc = main(argv)
    except SystemExit as exc:
        rc = exc.code
    return rc, out.getvalue(), err.getvalue()


def test_cli_imports_for_the_owner(make_app, scratch, db_url, monkeypatch, no_server):
    app = make_app()
    email = _email()
    uid = _make_user(app, email)
    dispose_app(app)
    before = _tree_hashes(scratch)
    rc, out, _ = _run_cli(["import-campaigns", "--owner", email.upper() + " "],
                          monkeypatch, db_url)
    assert rc == 0
    assert "2" in out, f"the CLI should say how many it imported: {out!r}"
    app = make_app()
    try:
        rows = _campaigns(app)
        assert sorted((r["folder"], r["ruleset"]) for r in rows) == [
            ("old-road", "2014"), ("sunken-crown", "2024")]
        assert all(r["owner_id"] == uid and r["imported"] for r in rows)
        assert len(_import_runs(app)) == 1, "the CLI run counts as the one import"
    finally:
        dispose_app(app)
    assert _tree_hashes(scratch) == before


def test_cli_reassigns_an_earlier_import(make_app, scratch, db_url, monkeypatch, no_server):
    app = make_app()
    first, host = _email(), _email()
    uid_first = _make_user(app, first)
    uid_host = _make_user(app, host)
    _signin_ok(_client(app), first)                 # the wrong account got the import
    _add_site_campaign(app, uid_first, "made-on-site")
    assert len(_campaigns(app)) == 3
    dispose_app(app)
    rc, _, _ = _run_cli(["import-campaigns", "--owner", host], monkeypatch, db_url)
    assert rc == 0
    app = make_app()
    try:
        by = {r["folder"]: r for r in _campaigns(app)}
        assert len(by) == 3, "no duplicate records"
        assert by["old-road"]["owner_id"] == uid_host
        assert by["sunken-crown"]["owner_id"] == uid_host
        assert by["made-on-site"]["owner_id"] == uid_first, "site-made campaigns stay put"
    finally:
        dispose_app(app)


def test_cli_unknown_email_exits_2_and_changes_nothing(make_app, scratch, db_url,
                                                        monkeypatch, no_server):
    app = make_app()
    _make_user(app, _email())
    dispose_app(app)
    rc, _, err = _run_cli(["import-campaigns", "--owner", "nobody@example.test"],
                          monkeypatch, db_url)
    assert rc == 2
    assert "nobody@example.test" in err
    app = make_app()
    try:
        assert _campaigns(app) == []
        assert _import_runs(app) == []
    finally:
        dispose_app(app)
