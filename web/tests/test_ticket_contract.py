"""S14: the site and the game server agree on tickets and commands.

Plan S14 Done when: "The redirect URL carries a ticket the real seats.read
(contract test against seat_ticket.py) accepts." The game server's reader is
seats.redeem (skills/dnd/display/seats.py, built in S13), so the tickets the
site mints here are redeemed by the real module, in a sandboxed runtime dir
(runtime_paths.RT points at tmp_path; the real session.json is never touched).

Also checked against the real seat_ticket.py: the site's game client sends
/session/start, /session/end and GET /session in the format the game server
reads (a recorder on 127.0.0.1:5511-5519 stands in for the game server and
reads each command with seat_ticket.read_command), and both servers find the
same secret when MYDM_SHARED_SECRET is unset (rt(".mydm_secret")).

The site API these tests assume is the contract at the top of test_rooms.py.
"""
import http.server
import json
import pathlib
import re
import threading
import urllib.parse

import pytest

from conftest import WEB_DIR, dispose_app
from test_rooms import (FakeGame, SECRET, _campaign, _guest, _my_character, _premade_key,
                        _resumed, _seat, _user)

GAME_PUBLIC = "http://game.test:5001"


@pytest.fixture
def game_rt(tmp_path, monkeypatch):
    """The real seats module, its runtime dir moved to tmp_path."""
    from talecast_web import game  # puts skills/dnd/display on sys.path
    assert game
    import runtime_paths
    import seats
    rt = tmp_path / "rt"
    rt.mkdir()
    monkeypatch.setattr(runtime_paths, "RT", str(rt))
    seats._load()
    assert seats.current() is None
    yield seats
    seats.end()


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "dnd"
    r.mkdir()
    monkeypatch.setenv("DND_CAMPAIGN_ROOT", str(r))
    return r


def _app(make_app, **over):
    cfg = dict(WTF_CSRF_ENABLED=True, MYDM_GAME_PUBLIC_URL=GAME_PUBLIC)
    cfg.update(over)
    app = make_app(**cfg)
    fake = FakeGame()
    app.extensions["talecast_game"] = fake
    return app, fake


def _ticket_param(resp):
    assert resp.status_code in (302, 303), f"seating gave {resp.status_code}"
    loc = resp.headers["Location"]
    assert loc.startswith(GAME_PUBLIC + "/phone?"), loc
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
    assert qs.get("ticket"), loc
    return qs["ticket"][0]


def _mirror_session(seats, fake):
    """Start the game-side session the way /session/start would."""
    call = fake.ops("start")[-1]
    seats.start(call["code"], call["campaign"], call["site_url"], call["host_identity"],
                call["rule"])


# ── tickets the real seats.redeem accepts (AC11, AC13, D23) ─────────────────

def test_guest_ticket_is_redeemed_by_the_real_game(root, make_app, game_rt, monkeypatch):
    monkeypatch.setenv("MYDM_SHARED_SECRET", SECRET)
    app, fake = _app(make_app, MYDM_SHARED_SECRET=SECRET)
    try:
        host = app.test_client()
        _user(app, host)
        camp = _campaign(app, host)
        code = _resumed(app, host, camp)
        _mirror_session(game_rt, fake)
        c = app.test_client()
        _guest(c, code, name="Wren")
        ticket = _ticket_param(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
        seat = game_rt.redeem(ticket)
        assert seat["character"] == "Mira Quickcoin"
        assert seat["identity"].startswith("guest:")
        assert seat["name"] == "Wren"
        assert seat["host"] is False
    finally:
        dispose_app(app)


def test_owner_ticket_seats_the_host(root, make_app, game_rt, monkeypatch):
    monkeypatch.setenv("MYDM_SHARED_SECRET", SECRET)
    app, fake = _app(make_app, MYDM_SHARED_SECRET=SECRET)
    try:
        host = app.test_client()
        uh = _user(app, host)
        camp = _campaign(app, host)
        cid = _my_character(app, uh.id, "Hostlyn")
        code = _resumed(app, host, camp)
        _mirror_session(game_rt, fake)
        seat = game_rt.redeem(_ticket_param(_seat(host, code, character_id=str(cid))))
        assert seat["identity"] == f"user:{uh.id}"
        assert seat["host"] is True
        assert seat["character"] == "Hostlyn"
    finally:
        dispose_app(app)


def test_reentering_the_code_gets_the_same_seat(root, make_app, game_rt, monkeypatch):
    """AC13 (unit): a second hand-off for the same player redeems to the same seat."""
    monkeypatch.setenv("MYDM_SHARED_SECRET", SECRET)
    app, fake = _app(make_app, MYDM_SHARED_SECRET=SECRET)
    try:
        host, player = app.test_client(), app.test_client()
        _user(app, host)
        up = _user(app, player)
        camp = _campaign(app, host)
        cid = _my_character(app, up.id, "Brakka")
        code = _resumed(app, host, camp)
        _mirror_session(game_rt, fake)
        first = game_rt.redeem(_ticket_param(_seat(player, code, character_id=str(cid))))
        again = game_rt.redeem(_ticket_param(_seat(player, code.lower(),
                                                   character_id=str(cid))))
        assert again["id"] == first["id"]
        assert len(game_rt.all()) == 1
    finally:
        dispose_app(app)


def test_default_secret_is_the_one_the_game_reads(root, make_app, game_rt, monkeypatch):
    """No MYDM_SHARED_SECRET anywhere: both sides use rt(".mydm_secret")."""
    monkeypatch.delenv("MYDM_SHARED_SECRET", raising=False)
    app, fake = _app(make_app)
    try:
        host = app.test_client()
        uh = _user(app, host)
        camp = _campaign(app, host)
        cid = _my_character(app, uh.id, "Hostlyn")
        code = _resumed(app, host, camp)
        _mirror_session(game_rt, fake)
        seat = game_rt.redeem(_ticket_param(_seat(host, code, character_id=str(cid))))
        assert seat["character"] == "Hostlyn"
        import runtime_paths
        assert pathlib.Path(runtime_paths.rt(".mydm_secret")).is_file()
    finally:
        dispose_app(app)


# ── signed commands the game server reads (D23, plan Shape) ─────────────────

class _Recorder(http.server.BaseHTTPRequestHandler):
    """A stand-in game server: records every call, reads commands for real."""

    def log_message(self, *a):
        pass

    def _reply(self, body, status=200):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        srv = self.server
        srv.calls.append(("GET", self.path, None))
        if self.path.split("?")[0] == "/session":
            self._reply({"active": srv.code is not None, "code": srv.code})
        else:
            self._reply({}, 404)

    def do_POST(self):
        import seat_ticket
        srv = self.server
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw or b"{}")
            cmd = seat_ticket.read_command(srv.secret, body.get("command"))
        except Exception as e:  # noqa: BLE001
            srv.calls.append(("POST", self.path, {"error": repr(e)}))
            self._reply({"ok": False, "reason": "forbidden"}, 403)
            return
        srv.calls.append(("POST", self.path, cmd))
        if self.path == "/session/start":
            srv.code = str(cmd.get("code")).upper()
            self._reply({"ok": True, "code": srv.code,
                         "join_url": f"{cmd.get('site_url')}/join/{srv.code}"})
        elif self.path == "/session/end":
            srv.code = None
            self._reply({"ok": True})
        else:
            self._reply({"ok": True})


@pytest.fixture
def recorder():
    from talecast_web import game  # seat_ticket on sys.path
    assert game
    server = None
    for port in range(5511, 5520):
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Recorder)
            break
        except OSError:
            continue
    if server is None:
        pytest.fail("no free port in 5511-5519 for the stand-in game server")
    server.calls, server.code, server.secret = [], None, SECRET
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield server
    server.shutdown()
    server.server_close()


def test_site_commands_are_read_by_the_game_format(root, make_app, recorder, monkeypatch):
    monkeypatch.setenv("MYDM_SHARED_SECRET", SECRET)
    url = f"http://127.0.0.1:{recorder.server_address[1]}"
    app = make_app(WTF_CSRF_ENABLED=True, MYDM_SHARED_SECRET=SECRET, MYDM_GAME_URL=url,
                   MYDM_GAME_PUBLIC_URL=GAME_PUBLIC, MYDM_PUBLIC_URL="http://site.test:5000")
    try:
        host = app.test_client()
        uh = _user(app, host)
        camp = _campaign(app, host)
        code = _resumed(app, host, camp)

        posts = [(p, cmd) for m, p, cmd in recorder.calls if m == "POST"]
        assert posts and posts[0][0] == "/session/start", recorder.calls
        cmd = posts[0][1]
        assert "error" not in cmd, f"the game could not read the command: {cmd}"
        assert cmd["op"] == "start"
        assert cmd["code"] == code
        assert re.fullmatch(r"[A-Za-z0-9]{3,8}", cmd["code"]), "the game's _CODE_RE"
        assert cmd["campaign"] == camp.folder
        assert cmd["site_url"] == "http://site.test:5000"
        assert cmd["host_identity"] == f"user:{uh.id}"
        assert isinstance(cmd["rule"], dict)

        joiner = app.test_client()
        resp = joiner.get(f"/join/{code}")
        assert resp.status_code == 200, resp.status_code
        assert any(m == "GET" and p.split("?")[0] == "/session"
                   for m, p, _ in recorder.calls), "the join page must ask GET /session"

        from test_rooms import _end
        assert _end(host, camp).status_code in (302, 303)
        ends = [cmd for m, p, cmd in recorder.calls if m == "POST" and p == "/session/end"]
        assert ends and ends[-1].get("op") == "end", recorder.calls
    finally:
        dispose_app(app)


# ── one door to the game code (plan Shape) ──────────────────────────────────

def test_only_game_py_imports_seat_ticket():
    pkg = WEB_DIR / "talecast_web"
    offenders = [str(p.relative_to(pkg)) for p in pkg.rglob("*.py")
                 if p.name != "game.py" or p.parent != pkg
                 if re.search(r"^\s*(import|from)\s+seat_ticket\b",
                              p.read_text(encoding="utf-8"), re.M)]
    assert offenders == []
    assert re.search(r"seat_ticket", (pkg / "game.py").read_text(encoding="utf-8")), \
        "game.py should expose the ticket and command helpers"


# ── migration 0006 ──────────────────────────────────────────────────────────

def test_migration_0006_file_revises_0005():
    path = WEB_DIR / "migrations" / "versions" / "0006_rooms.py"
    assert path.is_file(), "web/migrations/versions/0006_rooms.py is missing"
    text = path.read_text(encoding="utf-8")
    assert re.search(r'revision\s*=\s*"0006_rooms"', text)
    assert re.search(r'down_revision\s*=\s*"0005_import_run"', text)


def test_migration_0007_file_revises_0006():
    path = WEB_DIR / "migrations" / "versions" / "0007_ended_codes.py"
    assert path.is_file(), "web/migrations/versions/0007_ended_codes.py is missing"
    text = path.read_text(encoding="utf-8")
    assert re.search(r'revision\s*=\s*"0007_ended_codes"', text)
    assert re.search(r'down_revision\s*=\s*"0006_rooms"', text)


def test_one_alembic_head_is_0007():
    from alembic.script import ScriptDirectory
    from talecast_web import db
    script = ScriptDirectory.from_config(db.alembic_config("sqlite://"))
    assert script.get_heads() == ["0007_ended_codes"]
