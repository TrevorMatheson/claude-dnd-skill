"""S14: Resume, room codes, join, guest join and the hand-off to the game.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S14. Covers AC11, AC13
(unit half), AC15 (other changes reach the DM at the next start), AC16 (the
chosen voice is the session's narrator), AC22 (the session page's words),
D6, D12, D22, D24, D27, D35. The browser bullets of S14 are for verify.
The ticket's acceptance by the real game server is in test_ticket_contract.py.

CONTRACT these tests assume (names are the plan's; the builder follows it)
==========================================================================

--- config (talecast_web/config.py) ----------------------------------------
    MYDM_SHARED_SECRET     the secret both servers sign with. Default:
                           seat_ticket.shared_secret() (env, else
                           rt(".mydm_secret")), reached through game.py.
    MYDM_GAME_URL          the game server, for the site's own calls.
    MYDM_GAME_PUBLIC_URL   where phones are sent. Default: the request's
                           host with port 5001 (http://localhost:5001 for
                           the test client).
    MYDM_PUBLIC_URL        the site's URL, sent as site_url to /session/start
                           (default: the request's host URL).

--- the game client (talecast_web/game.py) ---------------------------------
    create_app() puts a client at app.extensions["talecast_game"], and the
    site reads it from there on every request, so a test can swap in a fake:
        start(code, campaign, site_url, host_identity, rule) -> dict
              POST /session/start, signed {op:"start", ...}; campaign is the
              folder name; returns the game's JSON {"ok", "code", "join_url"}
        end() -> dict            POST /session/end   {op:"end"}
        note(text) -> dict       POST /session/note  {op:"note", text}
        status() -> dict         GET  /session  -> {"active": bool, "code": str|None}
    game.py is the only site module that imports seat_ticket (plan Shape).

--- talecast_web/rooms.py ---------------------------------------------------
    ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
    new_code(session, pick=None) -> str
        A 4-letter code from ALPHABET, upper case, not equal (in any case)
        to any Campaign.room_code that is set. `pick` is an optional
        zero-argument callable giving a candidate code (tests use it); by
        default 4 random letters. Candidates already in use are skipped.

--- models + migration -------------------------------------------------------
    Campaign.room_code (set while a session runs, upper case, None after),
    Campaign.code_started_at, Campaign.applied_settings: already there (0004).
    Membership(campaign_id, character_id, md_name) gains whatever it needs
    to know who holds the seat (suggested: identity "user:<id>" /
    "guest:<key>") in web/migrations/versions/0006_rooms.py,
    revision "0006_rooms", down_revision "0005_import_run". Ended codes are
    remembered in 0007_ended_codes (the single head; verify F1). The tests only
    read Membership.campaign_id and md_name.

--- routes --------------------------------------------------------------------
    Every POST needs the CSRF token (hidden csrf_token or <meta csrf-token>).
    POST /campaigns/<cid>/start      Resume, owner only (403 otherwise).
         Copies settings to applied_settings; rewrites state.md's
         `## Table Settings` (settings.dm_text(applied, ruleset, length))
         and the flags; sets display.json voice.narrator through
         cast.set_voice(folder, "narrator", None, narrator); makes a code
         (rooms.new_code) and calls game.start(code, folder, site_url,
         "user:<owner id>", rule) where rule carries the response setting's
         who / n / limit. Then 303 -> /campaigns/<cid>/session.
    GET  /campaigns/<cid>/session    The session page, owner only: the code,
         the share link <site>/join/<CODE>, the QR script
         /game-static/vendor/qrcode.js, "This screen can be a laptop, tablet
         or TV, or a Chrome tab cast to a TV: open http://<ip>:5001/tv",
         "/dm:dnd load <folder>", host controls at http://localhost:5001/host,
         and End session.
    POST /campaigns/<cid>/end        Owner only: game.end(), room_code -> None,
         303 -> /campaigns/<cid>.
    GET  /join?code=abcd             302/303 -> /join/ABCD.
    GET  /join/<CODE>                Case-insensitive.
         Unknown code: "No game with that code".
         A code the database has but the game calls inactive (status not
         active, or another code): the room_code is cleared and the page
         says "That code has ended".
         Signed out with no guest cookie: "Sign in" and "Join as a guest".
         Signed in, or a guest: the pick list, inside <main>:
           - re-entry first: if this identity already holds a character in
             the campaign, the first <button> in <main> says
             "Back to your seat as <Name>" (it posts md_name=<Name>);
           - my characters (each posts character_id=<id>);
           - characters/*.md in the campaign folder that nobody holds
             (each posts md_name=<Name>);
           - premades (each posts premade=<key>);
           - quick build: a link to /characters/new that returns here
             (the code is in the link).
    POST /join/<CODE>/guest   field `name` (1..40 chars, blank refused 400).
         Makes a Guest, sets the `mydm_guest` cookie (signed, HttpOnly,
         SameSite=Lax, Secure only when MYDM_COOKIE_SECURE), 303 -> /join/<CODE>.
    POST /join/<CODE>/seat    one of character_id / md_name / premade.
         Writes <folder>/characters/<Name>.md with render_md only if absent,
         records a Membership, mints a ticket
         seat_ticket.make_ticket(secret, {jti, campaign: folder, code,
         character: <Name>, identity: "user:<id>"|"guest:<key>",
         name: a display name (never an email), host: owner?}) and
         302/303 -> <MYDM_GAME_PUBLIC_URL>/phone?ticket=<ticket>.
         A name whose file exists and isn't this identity's own seat is
         refused (400/409): "There's already a <Name> in this campaign".
         No identity (signed out, no guest cookie): no ticket.

Cookies: the site sets only mydm_session, mydm_remember and mydm_guest;
never a cookie called "session", never the game's mydm_seat.
"""
import html as _html
import itertools
import json
import re
import urllib.parse

import pytest
import sqlalchemy as sa

from conftest import csrf_from, dispose_app, signup

PASSWORD = "correct horse battery staple"
SECRET = "s14-unit-shared-secret"
GAME_PUBLIC = "http://game.test:5001"
ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
_n = itertools.count()


# ── a fake game server client ───────────────────────────────────────────────

class FakeGame:
    """Stands in for game.py's client to the game server's /session routes."""

    def __init__(self):
        self.calls = []
        self.active = None          # the running code, as the game sees it

    def start(self, code, campaign, site_url, host_identity, rule=None):
        self.calls.append(("start", {"code": code, "campaign": campaign,
                                     "site_url": site_url,
                                     "host_identity": host_identity, "rule": rule}))
        self.active = str(code).upper()
        return {"ok": True, "code": self.active,
                "join_url": f"{str(site_url).rstrip('/')}/join/{self.active}"}

    def end(self):
        self.calls.append(("end", {}))
        self.active = None
        return {"ok": True}

    def note(self, text):
        self.calls.append(("note", {"text": text}))
        return {"ok": True}

    def status(self):
        self.calls.append(("status", {}))
        return {"active": self.active is not None, "code": self.active}

    def ops(self, op):
        return [kw for name, kw in self.calls if name == op]


# ── fixtures and helpers ────────────────────────────────────────────────────

@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "dnd"
    r.mkdir()
    monkeypatch.setenv("DND_CAMPAIGN_ROOT", str(r))
    monkeypatch.setenv("MYDM_SHARED_SECRET", SECRET)
    return r


def _email():
    return f"rooms{next(_n)}@example.com"


def _user(app, client):
    email = _email()
    resp = signup(client, email, PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    from talecast_web.models import User
    with app.extensions["talecast_sessions"]() as s:
        return s.scalar(sa.select(User).where(User.email == email))


def _new_app(make_app, **over):
    cfg = dict(WTF_CSRF_ENABLED=True, MYDM_SHARED_SECRET=SECRET,
               MYDM_GAME_PUBLIC_URL=GAME_PUBLIC)
    cfg.update(over)
    app = make_app(**cfg)
    fake = FakeGame()
    app.extensions["talecast_game"] = fake
    return app, fake


@pytest.fixture
def table(root, make_app):
    """A host (owner) and a second signed-in player, CSRF on, a fake game."""
    app, fake = _new_app(make_app)
    host, player = app.test_client(), app.test_client()
    uh, up = _user(app, host), _user(app, player)
    yield {"app": app, "game": fake, "host": host, "uh": uh,
           "player": player, "up": up}
    dispose_app(app)


def _form(**over):
    data = {
        "name": "The Lost Mine", "difficulty": "hard", "length": "short", "ruleset": "2024",
        "tone": "serious", "focus": ["combat", "mystery"], "rating": "teen",
        "narrator": "bm_lewis", "setting": "pirates", "setting_custom": "",
        "mechanics": ["milestone", "inspiration"],
        "other": "lots of talking animals", "response_who": "at_least",
        "response_n": "3", "response_limit": "120",
    }
    data.update(over)
    return data


def _token_in(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]+)"', html)
    return m.group(1) if m else csrf_from(html)


def _token(client, path="/campaigns/new"):
    resp = client.get(path)
    assert resp.status_code == 200, f"GET {path} gave {resp.status_code}"
    return _token_in(resp.get_data(as_text=True))


def _campaign(app, client, **over):
    data = _form(**over)
    data["csrf_token"] = _token(client)
    resp = client.post("/campaigns", data=data)
    assert resp.status_code in (302, 303), resp.get_data(as_text=True)[:400]
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        return s.scalars(sa.select(Campaign).order_by(Campaign.id.desc())).first()


def _one(app, cid):
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        return s.get(Campaign, cid)


def _save_settings(client, camp, **over):
    token = _token(client, f"/campaigns/{camp.id}")
    resp = client.post(f"/campaigns/{camp.id}", data=dict(_form(**over), csrf_token=token))
    assert resp.status_code in (302, 303), f"saving settings gave {resp.status_code}"


def _resume(client, camp):
    token = _token(client, f"/campaigns/{camp.id}")
    return client.post(f"/campaigns/{camp.id}/start", data={"csrf_token": token})


def _resumed(app, client, camp):
    """Resume and return the room code."""
    resp = _resume(client, camp)
    assert resp.status_code in (302, 303), \
        f"Resume gave {resp.status_code}: {resp.get_data(as_text=True)[:300]}"
    assert resp.headers["Location"].endswith(f"/campaigns/{camp.id}/session"), \
        f"Resume should open the session page, went to {resp.headers['Location']}"
    code = _one(app, camp.id).room_code
    assert code, "Resume left no room code on the campaign"
    return code


def _end(client, camp):
    token = _token(client, f"/campaigns/{camp.id}")
    return client.post(f"/campaigns/{camp.id}/end", data={"csrf_token": token})


def _text(resp):
    return _html.unescape(resp.get_data(as_text=True))


def _main(html):
    m = re.search(r"<main\b[^>]*>(.*)</main>", html, re.S)
    assert m, "the page has no <main>"
    return m.group(1)


def _join_page(client, code):
    resp = client.get(f"/join/{code}")
    assert resp.status_code == 200, f"GET /join/{code} gave {resp.status_code}"
    return resp.get_data(as_text=True)


def _guest(client, code, name="Wren"):
    token = _token_in(_join_page(client, code))
    return client.post(f"/join/{code}/guest", data={"csrf_token": token, "name": name})


def _seat(client, code, **field):
    token = _token_in(_join_page(client, code))
    return client.post(f"/join/{code}/seat", data=dict(field, csrf_token=token))


def _ticket_of(resp):
    assert resp.status_code in (302, 303), \
        f"seating gave {resp.status_code}: {_text(resp)[:300]}"
    loc = resp.headers["Location"]
    assert loc.startswith(GAME_PUBLIC + "/phone?"), f"hand-off went to {loc}"
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
    assert qs.get("ticket"), f"no ticket in {loc}"
    from talecast_web import game  # puts skills/dnd/display on sys.path
    assert game
    import seat_ticket
    return seat_ticket.read_ticket(SECRET, qs["ticket"][0])


def _char_files(root, camp):
    d = root / "campaigns" / camp.folder / "characters"
    return sorted(p.name for p in d.glob("*.md")) if d.is_dir() else []


def _char_file(root, camp, name):
    d = root / "campaigns" / camp.folder / "characters"
    hits = [p for p in d.glob("*.md")
            if p.read_text(encoding="utf-8").lstrip().startswith(f"# {name}\n")]
    assert len(hits) == 1, f"expected one sheet for {name}, found {[p.name for p in hits]}"
    return hits[0]


def _premade_key(name):
    from talecast_web.creation import premades
    return next(p["key"] for p in premades.list_premades() if p["name"] == name)


def _my_character(app, uid, name):
    """Put a built 2024 character on the account, as the creator would."""
    from talecast_web.creation import premades, rules
    from talecast_web.models import Character
    draft = premades.get(_premade_key("Hesk Thunderbrow"))
    draft["name"] = name
    with app.extensions["talecast_sessions"]() as s:
        ch = Character(owner_user_id=uid, name=name,
                       data={"choices": draft, "built": rules.build("2024", draft)})
        s.add(ch)
        s.commit()
        return ch.id


def _file_character(root, camp, name):
    """A character already in the campaign folder (an imported party)."""
    d = root / "campaigns" / camp.folder / "characters"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(f"# {name}\n\n**Class:** Fighter 1\n", encoding="utf-8")


def _memberships(app, cid):
    from talecast_web.models import Membership
    with app.extensions["talecast_sessions"]() as s:
        return [m.md_name for m in s.scalars(
            sa.select(Membership).where(Membership.campaign_id == cid))]


def _set_cookies(resp):
    return resp.headers.getlist("Set-Cookie")


def _cookie_names(headers):
    return {h.split("=", 1)[0].strip() for h in headers}


# ── codes (D22) ─────────────────────────────────────────────────────────────

def test_alphabet_is_the_plans():
    from talecast_web import rooms
    assert rooms.ALPHABET == ALPHABET


def test_codes_are_four_letters_from_the_alphabet(table):
    from talecast_web import rooms
    with table["app"].extensions["talecast_sessions"]() as s:
        codes = [rooms.new_code(s) for _ in range(300)]
    for code in codes:
        assert re.fullmatch(f"[{ALPHABET}]{{4}}", code), code
    assert len(set(codes)) > 250, "codes should be random, not a short cycle"


def test_new_code_skips_codes_in_use_in_any_case(table, root):
    from talecast_web import rooms
    app = table["app"]
    camp = _campaign(app, table["host"])
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        s.get(Campaign, camp.id).room_code = "BCDF"
        s.commit()
        candidates = iter(["bcdf", "BCDF", "ghjk"])
        assert rooms.new_code(s, pick=lambda: next(candidates)) == "GHJK"


def test_resume_gives_each_running_campaign_its_own_code(table, root):
    app, host = table["app"], table["host"]
    a = _campaign(app, host, name="Alpha Quest")
    b = _campaign(app, host, name="Beta Quest")
    ca, cb = _resumed(app, host, a), _resumed(app, host, b)
    for code in (ca, cb):
        assert re.fullmatch(f"[{ALPHABET}]{{4}}", code), code
    assert ca != cb


def test_join_form_goes_to_the_code_upper_cased(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    resp = app.test_client().get(f"/join?code={code.lower()}")
    assert resp.status_code in (302, 303), resp.status_code
    assert resp.headers["Location"].endswith(f"/join/{code}")


def test_join_code_is_case_insensitive(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    html = _main(_text(app.test_client().get(f"/join/{code.lower()}")))
    assert "No game with that code" not in html
    assert "Join as a guest" in html


# ── wrong and ended codes (AC11) ────────────────────────────────────────────

@pytest.mark.parametrize("wrong", ["ZZZZ", "AE12", "BCDFG"])
def test_wrong_code_says_no_game(table, root, wrong):
    app = table["app"]
    camp = _campaign(app, table["host"])
    _resumed(app, table["host"], camp)
    resp = app.test_client().get(f"/join/{wrong}")
    assert resp.status_code in (200, 404), resp.status_code
    assert "No game with that code" in _text(resp)


def test_ended_code_says_so_and_is_cleared(table, root):
    app, fake = table["app"], table["game"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    fake.active = None                        # the game ended it (or restarted)
    resp = app.test_client().get(f"/join/{code}")
    assert resp.status_code in (200, 404, 410), resp.status_code
    assert "That code has ended" in _text(resp)
    assert _one(app, camp.id).room_code is None, "an ended code must be cleared"
    assert fake.ops("status"), "the join page must ask the game whether the code runs"
    for _ in range(2):        # verify F1: every later visit, not just the first
        again = app.test_client().get(f"/join/{code}")
        assert "That code has ended" in _text(again)
        assert "No game with that code" not in _text(again)


def test_code_the_game_replaced_has_ended(table, root):
    app, fake = table["app"], table["game"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    fake.active = "QRST" if code != "QRST" else "VWXZ"
    resp = app.test_client().get(f"/join/{code}")
    assert "That code has ended" in _text(resp)
    assert _one(app, camp.id).room_code is None
    assert "That code has ended" in _text(app.test_client().get(f"/join/{code}"))


def test_end_session_ends_the_code(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    resp = _end(host, camp)
    assert resp.status_code in (302, 303), resp.status_code
    assert fake.ops("end"), "End session must tell the game"
    assert _one(app, camp.id).room_code is None
    for _ in range(2):        # verify F1: the site's own End, on every visit
        text = _text(app.test_client().get(f"/join/{code}"))
        assert "That code has ended" in text
        assert "No game with that code" not in text
    lower = _text(app.test_client().get(f"/join/{code.lower()}"))
    assert "That code has ended" in lower, "ended codes match in any case"


def test_never_used_code_still_says_no_game(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    _end(host, camp)
    other = next(c for c in ("BCDF", "GHJK", "LMNP") if c != code)
    assert "No game with that code" in _text(app.test_client().get(f"/join/{other}"))


def test_ended_code_issued_again_is_live(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    _end(host, camp)
    from talecast_web import rooms
    with app.extensions["talecast_sessions"]() as s:
        assert rooms.new_code(s, pick=lambda: code) == code
        s.commit()
    # The code is issued again: it isn't "ended" any more.
    assert "That code has ended" not in _text(app.test_client().get(f"/join/{code}"))
    # And a Resume that hands it out again makes it a live code.
    from talecast_web import rooms as r
    orig = r.new_code
    r.new_code = lambda s, pick=None: orig(s, pick=lambda: code)
    try:
        again = _resumed(app, host, camp)
    finally:
        r.new_code = orig
    assert again == code
    html = _main(_text(app.test_client().get(f"/join/{code}")))
    assert "That code has ended" not in html and "No game with that code" not in html
    assert "Join as a guest" in html


# ── signing in or joining as a guest (D6) ───────────────────────────────────

def test_signed_out_join_offers_sign_in_or_guest(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    main = _main(_text(app.test_client().get(f"/join/{code}")))
    assert "Sign in" in main and "/signin" in main
    assert "Join as a guest" in main


def test_guest_name_is_required(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    resp = _guest(c, code, name="   ")
    assert resp.status_code == 400, resp.status_code
    assert c.get_cookie("mydm_guest") is None


def test_guest_cookie_flags(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    resp = _guest(app.test_client(), code)
    assert resp.status_code in (302, 303), resp.status_code
    assert resp.headers["Location"].endswith(f"/join/{code}")
    guest = [h for h in _set_cookies(resp) if h.split("=", 1)[0].strip() == "mydm_guest"]
    assert guest, f"no mydm_guest cookie: {_set_cookies(resp)}"
    flags = [p.strip().lower() for p in guest[-1].split(";")]
    assert "httponly" in flags
    assert "samesite=lax" in flags
    assert "secure" not in flags, "plain http on the laptop: no Secure flag by default"


def test_guest_cookie_is_secure_when_configured(root, make_app):
    app, _ = _new_app(make_app, MYDM_COOKIE_SECURE="1")
    try:
        host = app.test_client()
        _user(app, host)
        camp = _campaign(app, host)
        code = _resumed(app, host, camp)
        resp = _guest(app.test_client(), code)
        guest = [h for h in _set_cookies(resp) if h.split("=", 1)[0].strip() == "mydm_guest"]
        assert guest, f"no mydm_guest cookie: {_set_cookies(resp)}"
        assert "secure" in [p.strip().lower() for p in guest[-1].split(";")]
    finally:
        dispose_app(app)


def test_guest_cookie_is_signed(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code)
    value = c.get_cookie("mydm_guest").value
    assert value
    forged = app.test_client()
    forged.set_cookie("mydm_guest", value[:-3] + ("AAA" if not value.endswith("AAA") else "BBB"))
    main = _main(_text(forged.get(f"/join/{code}")))
    assert "Join as a guest" in main, "a tampered guest cookie must not count as a guest"


def test_join_flow_sets_no_flask_session_cookie(table, root):
    """Plan Risks: the site uses mydm_session and mydm_guest; the game mydm_seat.
    No cookie called "session" on either."""
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    seen = []
    seen += _set_cookies(c.get(f"/join?code={code}"))
    seen += _set_cookies(c.get(f"/join/{code}"))
    g = _guest(c, code)
    assert g.status_code in (302, 303), g.status_code
    seen += _set_cookies(g)
    s = _seat(c, code, premade=_premade_key("Mira Quickcoin"))
    _ticket_of(s)
    seen += _set_cookies(s)
    seen += _set_cookies(table["player"].get(f"/join/{code}"))
    names = _cookie_names(seen)
    assert "session" not in names, f"a Flask 'session' cookie was set: {seen}"
    assert "mydm_seat" not in names, "the seat cookie belongs to the game server"
    assert names <= {"mydm_session", "mydm_remember", "mydm_guest"}, names
    assert "mydm_guest" in names


# ── the pick list ───────────────────────────────────────────────────────────

def test_pick_list_holds_mine_unheld_premades_and_quick_build(table, root):
    app, host, player, up = table["app"], table["host"], table["player"], table["up"]
    camp = _campaign(app, host)
    _file_character(root, camp, "Thorn")      # nobody holds it
    _file_character(root, camp, "Ysolde")     # a guest takes it below
    _my_character(app, up.id, "Brakka")
    code = _resumed(app, host, camp)

    g = app.test_client()
    _guest(g, code, name="Pell")
    _ticket_of(_seat(g, code, md_name="Ysolde"))

    main = _main(_text(player.get(f"/join/{code}")))
    assert "Brakka" in main, "my characters are listed"
    assert "Thorn" in main, "characters in the campaign that nobody holds are listed"
    assert "Ysolde" not in main, "a held character is not offered"
    assert "Mira Quickcoin" in main or 'name="premade"' in main, "premades are offered"
    quick = re.findall(r'href="([^"]*/characters/new[^"]*)"', main)
    assert quick, "quick build is offered"
    assert any(code in urllib.parse.unquote(h) for h in quick), \
        f"quick build must return to this join page: {quick}"


def test_pick_list_does_not_show_other_players_characters(table, root):
    app, host, player, uh = table["app"], table["host"], table["player"], table["uh"]
    camp = _campaign(app, host)
    _my_character(app, uh.id, "Hostlyn")
    code = _resumed(app, host, camp)
    assert "Hostlyn" not in _main(_text(player.get(f"/join/{code}")))


# ── seating and the .md copy (D12) ──────────────────────────────────────────

def test_guest_join_writes_the_md_once_and_records_a_membership(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code)
    before = _char_files(root, camp)
    t = _ticket_of(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
    assert t["character"] == "Mira Quickcoin"
    path = _char_file(root, camp, "Mira Quickcoin")
    assert len(_char_files(root, camp)) == len(before) + 1
    from talecast_web import game
    parsed = game.sheet_parse(path.read_text(encoding="utf-8"))
    assert parsed, "the copy must be a sheet the game can parse"
    assert "Mira Quickcoin" in _memberships(app, camp.id)


def test_second_guest_join_keeps_an_edited_copy(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code)
    _ticket_of(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
    path = _char_file(root, camp, "Mira Quickcoin")
    edited = path.read_text(encoding="utf-8") + "\nLost an eye to the goblin king.\n"
    path.write_text(edited, encoding="utf-8")
    files = _char_files(root, camp)

    t = _ticket_of(_seat(c, code, md_name="Mira Quickcoin"))
    assert t["character"] == "Mira Quickcoin"
    assert path.read_text(encoding="utf-8") == edited, "a second join must not overwrite"
    assert _char_files(root, camp) == files
    assert _memberships(app, camp.id).count("Mira Quickcoin") == 1


def test_second_join_with_my_character_keeps_an_edited_copy(table, root):
    app, player, up = table["app"], table["player"], table["up"]
    camp = _campaign(app, table["host"])
    cid = _my_character(app, up.id, "Brakka")
    code = _resumed(app, table["host"], camp)
    _ticket_of(_seat(player, code, character_id=str(cid)))
    path = _char_file(root, camp, "Brakka")
    edited = path.read_text(encoding="utf-8") + "\nHP dropped in play.\n"
    path.write_text(edited, encoding="utf-8")
    _ticket_of(_seat(player, code, character_id=str(cid)))
    assert path.read_text(encoding="utf-8") == edited
    assert _memberships(app, camp.id).count("Brakka") == 1


def test_name_taken_by_another_file_is_refused(table, root):
    app, player, up = table["app"], table["player"], table["up"]
    camp = _campaign(app, table["host"])
    _file_character(root, camp, "Havoc")
    original = (root / "campaigns" / camp.folder / "characters" / "Havoc.md").read_bytes()
    cid = _my_character(app, up.id, "Havoc")
    code = _resumed(app, table["host"], camp)
    resp = _seat(player, code, character_id=str(cid))
    assert resp.status_code in (400, 409), resp.status_code
    assert "/phone?ticket=" not in resp.headers.get("Location", "")
    assert "There's already a Havoc in this campaign" in _text(resp)
    assert (root / "campaigns" / camp.folder / "characters" / "Havoc.md").read_bytes() == original
    assert "Havoc" not in _memberships(app, camp.id)


def test_a_held_file_character_cannot_be_taken_by_someone_else(table, root):
    app, player = table["app"], table["player"]
    camp = _campaign(app, table["host"])
    _file_character(root, camp, "Ysolde")
    code = _resumed(app, table["host"], camp)
    g = app.test_client()
    _guest(g, code, name="Pell")
    _ticket_of(_seat(g, code, md_name="Ysolde"))
    resp = _seat(player, code, md_name="Ysolde")
    assert "/phone?ticket=" not in resp.headers.get("Location", "")
    assert resp.status_code in (400, 403, 409), resp.status_code


def test_no_identity_gets_no_ticket(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    _file_character(root, camp, "Thorn")
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    token = _token_in(_join_page(c, code))
    resp = c.post(f"/join/{code}/seat", data={"csrf_token": token, "md_name": "Thorn"})
    assert "/phone?ticket=" not in resp.headers.get("Location", "")
    assert resp.status_code in (302, 303, 400, 401, 403), resp.status_code


# ── the hand-off (D23) ──────────────────────────────────────────────────────

def test_guest_ticket_carries_the_seat(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code, name="Wren")
    t = _ticket_of(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
    from talecast_web.models import Guest
    with app.extensions["talecast_sessions"]() as s:
        guest = s.scalars(sa.select(Guest).where(Guest.display_name == "Wren")).one()
    assert t["identity"] == f"guest:{guest.key}"
    assert t["campaign"] == camp.folder
    assert t["code"] == code
    assert t["name"] == "Wren"
    assert t["host"] is False
    assert t.get("jti")


def test_owner_ticket_is_the_host_and_never_carries_an_email(table, root):
    app, host, uh = table["app"], table["host"], table["uh"]
    camp = _campaign(app, host)
    cid = _my_character(app, uh.id, "Hostlyn")
    code = _resumed(app, host, camp)
    t = _ticket_of(_seat(host, code, character_id=str(cid)))
    assert t["identity"] == f"user:{uh.id}"
    assert t["host"] is True
    assert t["character"] == "Hostlyn"
    assert "@" not in json.dumps(t), "emails never go to the game server"


def test_player_ticket_is_not_the_host(table, root):
    app, player, up = table["app"], table["player"], table["up"]
    camp = _campaign(app, table["host"])
    cid = _my_character(app, up.id, "Brakka")
    code = _resumed(app, table["host"], camp)
    t = _ticket_of(_seat(player, code, character_id=str(cid)))
    assert t["identity"] == f"user:{up.id}"
    assert t["host"] is False


def test_each_hand_off_has_a_fresh_ticket_id(table, root):
    app, player, up = table["app"], table["player"], table["up"]
    camp = _campaign(app, table["host"])
    cid = _my_character(app, up.id, "Brakka")
    code = _resumed(app, table["host"], camp)
    t1 = _ticket_of(_seat(player, code, character_id=str(cid)))
    t2 = _ticket_of(_seat(player, code, character_id=str(cid)))
    assert t1["jti"] != t2["jti"], "the game refuses a reused ticket id"


def test_game_public_url_defaults_to_the_request_host_on_5001(root, make_app):
    app = make_app(WTF_CSRF_ENABLED=True, MYDM_SHARED_SECRET=SECRET)
    app.extensions["talecast_game"] = FakeGame()
    try:
        host = app.test_client()
        uh = _user(app, host)
        camp = _campaign(app, host)
        cid = _my_character(app, uh.id, "Hostlyn")
        code = _resumed(app, host, camp)
        resp = _seat(host, code, character_id=str(cid))
        assert resp.status_code in (302, 303), resp.status_code
        assert resp.headers["Location"].startswith("http://localhost:5001/phone?ticket="), \
            resp.headers["Location"]
    finally:
        dispose_app(app)


# ── re-entry (AC13, D24) ────────────────────────────────────────────────────

def _first_button(html):
    m = re.search(r"<button\b[^>]*>(.*?)</button>", _main(html), re.S)
    assert m, "no <button> in <main>"
    return " ".join(re.sub(r"<[^>]+>", " ", m.group(1)).split())


def test_reentry_offers_back_to_your_seat_first(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code)
    _ticket_of(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
    first = _first_button(_text(c.get(f"/join/{code}")))
    assert "Back to your seat as Mira Quickcoin" in first, first


def test_reentry_for_a_signed_in_player(table, root):
    app, player, up = table["app"], table["player"], table["up"]
    camp = _campaign(app, table["host"])
    cid = _my_character(app, up.id, "Brakka")
    code = _resumed(app, table["host"], camp)
    _ticket_of(_seat(player, code, character_id=str(cid)))
    first = _first_button(_text(player.get(f"/join/{code.lower()}")))
    assert "Back to your seat as Brakka" in first, first


def test_no_back_to_your_seat_before_joining(table, root):
    app, player = table["app"], table["player"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    assert "Back to your seat" not in _text(player.get(f"/join/{code}"))


# ── Resume (AC11, AC15, AC16, D35) ──────────────────────────────────────────

def _state(root, camp):
    return (root / "campaigns" / camp.folder / "state.md").read_text(encoding="utf-8")


def _narrator(root, camp):
    p = root / "campaigns" / camp.folder / "display.json"
    if not p.is_file():
        return None
    return (json.loads(p.read_text(encoding="utf-8")).get("voice") or {}).get("narrator")


def _table_section(text):
    m = re.search(r"^## Table Settings[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert m, "state.md has no ## Table Settings"
    return "## Table Settings\n" + m.group(1)


def test_resume_writes_applied_settings_and_narrator(table, root):
    app, host, fake, uh = table["app"], table["host"], table["game"], table["uh"]
    camp = _campaign(app, host)
    _save_settings(host, camp, tone="silly", other="talking frogs", narrator="af_heart",
                   response_who="everyone", response_n="2", response_limit="90")
    code = _resumed(app, host, camp)

    after = _one(app, camp.id)
    assert after.applied_settings == after.settings
    assert after.code_started_at is not None
    from talecast_web.campaigns import settings as st
    expected = st.dm_text(after.settings, after.ruleset, after.length)
    assert _table_section(_state(root, camp)).rstrip("\n") == expected.rstrip("\n")
    assert _narrator(root, camp) == "af_heart"

    starts = fake.ops("start")
    assert len(starts) == 1
    call = starts[0]
    assert call["code"] == code
    assert call["campaign"] == camp.folder
    assert call["host_identity"] == f"user:{uh.id}"
    assert str(call["site_url"]).startswith(("http://", "https://"))
    rule = call["rule"]
    assert isinstance(rule, dict)
    assert (rule.get("who"), rule.get("n"), rule.get("limit")) == ("everyone", 2, 90)


def test_edit_after_resume_waits_for_the_next_resume(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host)
    _save_settings(host, camp, tone="silly", narrator="af_heart")
    _resumed(app, host, camp)
    state_before = _state(root, camp)
    applied = _one(app, camp.id).applied_settings

    _save_settings(host, camp, tone="lighthearted", other="sky pirates", narrator="bf_emma")
    assert _state(root, camp) == state_before, "an edit must not reach state.md mid-session"
    assert _narrator(root, camp) == "af_heart", "nor the narrator"
    assert _one(app, camp.id).applied_settings == applied

    assert _end(host, camp).status_code in (302, 303)
    _resumed(app, host, camp)
    state_after = _state(root, camp)
    assert "sky pirates" in state_after
    assert "**Tone:** lighthearted" in state_after
    assert _narrator(root, camp) == "bf_emma"
    assert _one(app, camp.id).applied_settings["other"] == "sky pirates"


def test_resume_keeps_the_rest_of_state_md(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host)
    path = root / "campaigns" / camp.folder / "state.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n## Party Notes\nThe mule is called Biscuit.\n",
                    encoding="utf-8")
    _save_settings(host, camp, tone="silly")
    _resumed(app, host, camp)
    text = _state(root, camp)
    assert "The mule is called Biscuit." in text
    assert text.count("## Table Settings") == 1


def test_non_owner_cannot_resume(table, root):
    app, host, player, fake = table["app"], table["host"], table["player"], table["game"]
    camp = _campaign(app, host)
    _save_settings(host, camp, tone="silly", narrator="af_heart")
    state_before = _state(root, camp)
    narrator_before = _narrator(root, camp)
    token = _token(player)
    resp = player.post(f"/campaigns/{camp.id}/start", data={"csrf_token": token})
    assert resp.status_code == 403, resp.status_code
    after = _one(app, camp.id)
    assert after.room_code is None
    assert after.applied_settings != after.settings, "nothing applied"
    assert _state(root, camp) == state_before
    assert _narrator(root, camp) == narrator_before
    assert fake.ops("start") == []


def test_non_owner_cannot_see_the_session_page_or_end(table, root):
    app, host, player, fake = table["app"], table["host"], table["player"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    assert player.get(f"/campaigns/{camp.id}/session").status_code == 403
    resp = player.post(f"/campaigns/{camp.id}/end", data={"csrf_token": _token(player)})
    assert resp.status_code == 403
    assert fake.ops("end") == []
    assert _one(app, camp.id).room_code == code


# ── the session page (AC11 laptop half, AC22, D27) ──────────────────────────

def test_session_page_shows_code_link_screen_and_steps(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    resp = host.get(f"/campaigns/{camp.id}/session")
    assert resp.status_code == 200, resp.status_code
    page = _text(resp)
    main = _main(page)
    assert code in main
    assert f"/join/{code}" in main, "the share link"
    assert "Copy" in main
    assert "/game-static/vendor/qrcode.js" in page, "the QR code script"
    assert "laptop, tablet or TV" in main, "D27: the screen can be any browser"
    assert "cast" in main.lower()
    assert ":5001/tv" in main
    assert f"/dm:dnd load {camp.folder}" in main
    assert f"{GAME_PUBLIC}/host" in main, "Open host controls: from the configured game URL"
    assert "End session" in main


def test_host_controls_link_follows_the_game_url(root, make_app):
    """verify N1: the link is built from MYDM_GAME_PUBLIC_URL, never a fixed :5001."""
    app, _fake = _new_app(make_app, MYDM_GAME_PUBLIC_URL="http://127.0.0.1:5543/")
    try:
        host = app.test_client()
        _user(app, host)
        camp = _campaign(app, host)
        _resumed(app, host, camp)
        main = _main(_text(host.get(f"/campaigns/{camp.id}/session")))
        assert 'href="http://127.0.0.1:5543/host"' in main
        assert "localhost:5001/host" not in main
    finally:
        dispose_app(app)


def test_host_controls_link_defaults_to_localhost_5001(root, make_app):
    app, _fake = _new_app(make_app, MYDM_GAME_PUBLIC_URL=None)
    try:
        host = app.test_client()
        _user(app, host)
        camp = _campaign(app, host)
        _resumed(app, host, camp)
        main = _main(_text(host.get(f"/campaigns/{camp.id}/session")))
        assert 'href="http://localhost:5001/host"' in main
    finally:
        dispose_app(app)


# ── Phase 5 verify F1: a removed player stays out (D40) ─────────────────────

REMOVED = "The host removed you from this game."


def test_removed_join_page_says_so_and_offers_no_seat(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code)
    _ticket_of(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
    # The game refused the ticket as removed (or the host's Remove sent the
    # phone here): the page says so and doesn't offer the seat back.
    resp = c.get(f"/join/{code}?removed=1")
    text = _text(resp)
    assert REMOVED in _main(text), _main(text)[:600]
    assert "Back to your seat" not in text
    assert f'action="/join/{code}/seat"' not in text, "a removed player was offered a seat"


def test_removed_page_for_someone_signed_out(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    text = _text(app.test_client().get(f"/join/{code}?removed=1"))
    assert REMOVED in _main(text)
    assert "Back to your seat" not in text


def test_without_removed_the_seat_is_still_offered(table, root):
    app = table["app"]
    camp = _campaign(app, table["host"])
    code = _resumed(app, table["host"], camp)
    c = app.test_client()
    _guest(c, code)
    _ticket_of(_seat(c, code, premade=_premade_key("Mira Quickcoin")))
    text = _text(c.get(f"/join/{code}"))
    assert REMOVED not in text
    assert "Back to your seat as Mira Quickcoin" in _first_button(text)


# ── Phase 5 verify F2: a session the game ended stops showing as running ───

def test_campaign_page_clears_a_session_the_game_ended(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    assert f"Session running · {code}" in _text(host.get(f"/campaigns/{camp.id}"))
    fake.active = None                         # ended from the Host tab or /host
    text = _text(host.get(f"/campaigns/{camp.id}"))
    assert "Session running" not in text
    assert "Start a session" in text
    assert _one(app, camp.id).room_code is None
    assert "That code has ended" in _text(app.test_client().get(f"/join/{code}"))


def test_campaign_page_clears_a_code_the_game_replaced(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    fake.active = "QRST" if code != "QRST" else "VWXZ"
    text = _text(host.get(f"/campaigns/{camp.id}"))
    assert "Session running" not in text
    assert _one(app, camp.id).room_code is None


def test_session_page_clears_a_session_the_game_ended(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    fake.active = None
    resp = host.get(f"/campaigns/{camp.id}/session")
    assert resp.status_code in (302, 303), resp.status_code
    assert resp.headers["Location"].endswith(f"/campaigns/{camp.id}")
    assert _one(app, camp.id).room_code is None
    assert code not in _text(host.get(f"/campaigns/{camp.id}"))


def test_unreachable_game_keeps_the_session_with_a_note(table, root):
    from talecast_web import game
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)

    def down():
        raise game.GameError("the game isn't reachable", unreachable=True)
    fake.status = down
    text = _text(host.get(f"/campaigns/{camp.id}"))
    assert f"Session running · {code}" in text
    assert "can't reach the game" in text
    resp = host.get(f"/campaigns/{camp.id}/session")
    assert resp.status_code == 200
    page = _text(resp)
    assert code in page and "can't reach the game" in page
    assert _one(app, camp.id).room_code == code


def test_live_session_shows_no_unreachable_note(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host)
    code = _resumed(app, host, camp)
    text = _text(host.get(f"/campaigns/{camp.id}"))
    assert f"Session running · {code}" in text
    assert "can't reach the game" not in text
    assert "can't reach the game" not in _text(host.get(f"/campaigns/{camp.id}/session"))
