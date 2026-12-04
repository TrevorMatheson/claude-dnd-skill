"""S6: characters — quick build page, My characters, sheet page.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S6. Covers AC5 (the server
side of the browser check), AC8 (the sheet page's server side), D11 (one sheet
component), D15 (quick build), D17 (2024 outside a campaign; characters carry
no ruleset). Guests (D6) arrive in S14 and are not tested here.

CONTRACT these tests assume (the builder follows it)
====================================================

Table `characters` (migration web/migrations/versions/0002_characters.py,
revises 0001_users; still exactly one alembic head), model
talecast_web.models.Character:
  id, owner_user_id (FK users.id, nullable), owner_guest_id (FK guests.id,
  nullable), name, data (JSON), premade_key (nullable), created_at,
  updated_at.  No `ruleset` column (D17).
  data = {"choices": <the saved draft>, "built": rules.build("2024", draft)}

Every route below needs a signed-in user; signed out, a GET redirects to
/signin and a POST gives 302 to /signin or 401. Every POST needs CSRF: the
pages carry <meta name="csrf-token" content="...">, and JSON POSTs send it in
the X-CSRFToken header. The ruleset outside a campaign is "2024".

  GET  /characters             My characters: only the signed-in user's
                               characters, each linking to /characters/<id>.
  GET  /characters/new         The quick-build creator. <select name="class">,
                               <select name="species">, <select name="background">
                               (every 2024 key as an option value, one option
                               `selected` in each = the quick-build default),
                               <input name="name">, and an ability-method
                               picker named "ability_method" offering
                               standard, point_buy and roll.
  POST /characters/options     JSON {"draft": {...}}
                               -> 200 {"options": rules.options("2024", draft)}
  POST /characters/defaults    JSON {"class", "species", "background"}
                               -> 200 {"draft": rules.defaults("2024", c, s, b)}
                               unknown key -> 400 {"errors": [...]}
  POST /characters/roll        JSON {} -> 200 {"rolled": [6 ints, 3..18]}.
                               The roll is kept server-side (in the signed
                               session or keyed by a draft token); a new roll
                               replaces the old one.
  POST /characters             JSON {"draft": {...}}. The server drops any
                               client "rolled" and, for method "roll", puts
                               in the stored server roll before validate().
                               valid   -> 201 {"id": int, "url": "/characters/<id>"}
                               invalid -> 400 {"errors": validate() list},
                                          nothing saved
  GET  /characters/<id>        The sheet page (owner only; else 404). Loads
                               /game-static/phone/phone.css and
                               /game-static/phone/sheet.js, has a mount
                               element whose id starts with "sheet", and
                               references /characters/<id>/sheet.json.
  GET  /characters/<id>/sheet.json
                               sheet_parse(render_md(data.built)) — owner
                               only, else 404; "plain" is empty.

Run from the worktree root:  python -m pytest web/tests/test_character_routes.py
"""
import itertools
import re

import pytest
import sqlalchemy as sa

from conftest import dispose_app, signup

RULESET = "2024"
PASSWORD = "correct horse battery staple"
CLASSES = ("Barbarian", "Bard", "Cleric", "Druid", "Fighter", "Monk", "Paladin",
           "Ranger", "Rogue", "Sorcerer", "Warlock", "Wizard")
SPECIES = ("Dragonborn", "Dwarf", "Elf", "Gnome", "Goliath", "Halfling", "Human",
           "Orc", "Tiefling")
BACKGROUNDS = ("Acolyte", "Criminal", "Sage", "Soldier")
ABILS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")

_n = itertools.count()


def _email():
    return f"hero{next(_n)}@example.com"


@pytest.fixture(scope="module")
def rules():
    from talecast_web.creation import rules as r
    return r


def _meta_csrf(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]*)"', html)
    assert m and m.group(1), "no <meta name=\"csrf-token\"> with a token on the page"
    return m.group(1)


def _token(client):
    """A CSRF token for this signed-in session, read from the creator page."""
    resp = client.get("/characters/new")
    assert resp.status_code == 200, f"GET /characters/new gave {resp.status_code}"
    return _meta_csrf(resp.get_data(as_text=True))


def _post(client, path, payload, token=None):
    headers = {"X-CSRFToken": token if token is not None else _token(client)}
    return client.post(path, json=payload, headers=headers)


def _user(app, client, email=None):
    email = email or _email()
    resp = signup(client, email, PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    from talecast_web.models import User
    with app.extensions["talecast_sessions"]() as s:
        return s.scalar(sa.select(User).where(User.email == email))


def _characters(app):
    from talecast_web.models import Character
    with app.extensions["talecast_sessions"]() as s:
        return list(s.scalars(sa.select(Character).order_by(Character.id)))


def _draft(rules, cls="Fighter", species="Human", background="Soldier", name="Brannoc"):
    d = rules.defaults(RULESET, cls, species, background)
    d["name"] = name
    return d


def _create(client, draft, token=None):
    return _post(client, "/characters", {"draft": draft}, token)


@pytest.fixture
def two_users(make_app):
    """Two signed-up users, each with its own client; CSRF on."""
    app = make_app(WTF_CSRF_ENABLED=True)
    a, b = app.test_client(), app.test_client()
    ua, ub = _user(app, a), _user(app, b)
    yield app, (a, ua), (b, ub)
    dispose_app(app)


@pytest.fixture
def signed_in(csrf_app, csrf_client):
    user = _user(csrf_app, csrf_client)
    return csrf_app, csrf_client, user


# ── migration 0002 ───────────────────────────────────────────────────────────

def test_migration_0002_adds_characters_table(app):
    engine = app.extensions["talecast_db"]
    insp = sa.inspect(engine)
    assert "characters" in insp.get_table_names(), "no characters table after upgrade head"
    cols = {c["name"] for c in insp.get_columns("characters")}
    for col in ("id", "owner_user_id", "owner_guest_id", "name", "data",
                "premade_key", "created_at", "updated_at"):
        assert col in cols, f"characters.{col} missing (have {sorted(cols)})"
    assert "ruleset" not in cols, "D17: characters are not tagged with a ruleset"
    fks = {(fk["referred_table"], tuple(fk["constrained_columns"]))
           for fk in insp.get_foreign_keys("characters")}
    assert ("users", ("owner_user_id",)) in fks
    assert ("guests", ("owner_guest_id",)) in fks
    with engine.connect() as conn:
        version = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    # Later steps add migrations on top (0003_api_keys in S8b).
    assert version >= "0002", f"head is {version}, expected 0002_characters or later"


def test_migration_0002_file_revises_0001():
    from conftest import WEB_DIR
    path = WEB_DIR / "migrations" / "versions" / "0002_characters.py"
    assert path.is_file(), "web/migrations/versions/0002_characters.py is missing"
    text = path.read_text(encoding="utf-8")
    assert re.search(r'down_revision\s*=\s*"0001_users"', text)


def test_migration_0002_downgrades(app, db_url):
    from alembic import command
    from talecast_web import db
    engine = app.extensions["talecast_db"]
    cfg = db.alembic_config(db_url)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0001_users")
    assert "characters" not in sa.inspect(engine).get_table_names()
    assert "users" in sa.inspect(engine).get_table_names()


def test_character_model_exists():
    from talecast_web import models
    assert hasattr(models, "Character"), "talecast_web.models.Character is missing"
    assert models.Character.__tablename__ == "characters"


# ── sign-in required ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/characters", "/characters/new", "/characters/1",
                                  "/characters/1/sheet.json"])
def test_pages_redirect_to_signin_when_signed_out(client, path):
    resp = client.get(path)
    assert resp.status_code in (302, 303), f"GET {path} signed out gave {resp.status_code}"
    assert "/signin" in resp.headers["Location"]


@pytest.mark.parametrize("path", ["/characters", "/characters/options",
                                  "/characters/defaults", "/characters/roll"])
def test_posts_refused_when_signed_out(client, path):
    resp = client.post(path, json={"draft": {}})
    assert resp.status_code in (302, 303, 401), f"POST {path} signed out gave {resp.status_code}"
    if resp.status_code != 401:
        assert "/signin" in resp.headers["Location"]


def test_signed_out_post_saves_nothing(app, client, rules):
    client.post("/characters", json={"draft": _draft(rules)})
    assert _characters(app) == []


# ── the creator page ─────────────────────────────────────────────────────────

def _select(html, name):
    m = re.search(r'<select[^>]*name="%s"[^>]*>(.*?)</select>' % re.escape(name), html, re.S)
    assert m, f'no <select name="{name}"> on the creator'
    return m.group(1)


def _option_values(select_html):
    return re.findall(r'<option[^>]*value="([^"]*)"', select_html)


def _selected(select_html):
    return re.findall(r'<option[^>]*\bselected\b[^>]*value="([^"]*)"'
                      r'|<option[^>]*value="([^"]*)"[^>]*\bselected\b', select_html)


@pytest.mark.parametrize("field,keys", [("class", CLASSES), ("species", SPECIES),
                                        ("background", BACKGROUNDS)])
def test_creator_lists_every_2024_choice_with_a_default_selected(signed_in, field, keys):
    _, client, _ = signed_in
    html = client.get("/characters/new").get_data(as_text=True)
    sel = _select(html, field)
    values = _option_values(sel)
    for k in keys:
        assert k in values, f"{field} option {k} missing (have {values})"
    picked = [a or b for a, b in _selected(sel)]
    assert len(picked) == 1 and picked[0] in keys, \
        f"quick build should show one default {field} selected, got {picked}"


def test_creator_has_name_field_and_method_picker(signed_in):
    _, client, _ = signed_in
    resp = client.get("/characters/new")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert re.search(r'<input[^>]*name="name"', html), "no name input"
    assert 'name="ability_method"' in html, "no ability-method picker"
    for method in ("standard", "point_buy", "roll"):
        assert re.search(r'value="%s"' % method, html), f"method {method} not offered"
    assert _meta_csrf(html)


def test_creator_loads_its_script(signed_in):
    _, client, _ = signed_in
    html = client.get("/characters/new").get_data(as_text=True)
    assert "/static/site/creator.js" in html


def test_home_links_reach_character_pages(signed_in):
    _, client, _ = signed_in
    assert client.get("/characters").status_code == 200
    assert client.get("/characters/new").status_code == 200


# ── options and defaults (2024 outside a campaign, D17) ──────────────────────

def test_options_endpoint_returns_rules_options_for_2024(signed_in, rules):
    _, client, _ = signed_in
    draft = _draft(rules, "Wizard", "Gnome", "Sage")
    resp = _post(client, "/characters/options", {"draft": draft})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["options"] == rules.options(RULESET, draft)


def test_options_follow_the_draft(signed_in, rules):
    _, client, _ = signed_in
    token = _token(client)
    fighter = _post(client, "/characters/options",
                    {"draft": _draft(rules)}, token).get_json()["options"]
    wizard = _post(client, "/characters/options",
                   {"draft": _draft(rules, "Wizard", "Gnome", "Sage")}, token).get_json()["options"]
    assert "cantrips" not in fighter
    assert "cantrips" in wizard and "spellbook" in wizard


def test_defaults_endpoint_returns_quick_build_draft(signed_in, rules):
    _, client, _ = signed_in
    resp = _post(client, "/characters/defaults",
                 {"class": "Cleric", "species": "Dwarf", "background": "Acolyte"})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["draft"] == rules.defaults(RULESET, "Cleric", "Dwarf", "Acolyte")


def test_defaults_endpoint_refuses_unknown_class(signed_in):
    _, client, _ = signed_in
    resp = _post(client, "/characters/defaults",
                 {"class": "Artificer", "species": "Human", "background": "Sage"})
    assert resp.status_code == 400
    assert resp.get_json()["errors"]


# ── 4d6: the roll lives on the server ────────────────────────────────────────

def test_roll_returns_six_4d6_scores(signed_in):
    _, client, _ = signed_in
    resp = _post(client, "/characters/roll", {})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    rolled = resp.get_json()["rolled"]
    assert isinstance(rolled, list) and len(rolled) == 6
    assert all(isinstance(x, int) and 3 <= x <= 18 for x in rolled)


def _roll_draft(rules, rolled, cls="Fighter"):
    draft = _draft(rules, cls)
    draft["ability_method"] = "roll"
    prio = ("STR", "CON", "DEX", "WIS", "INT", "CHA")
    draft["scores"] = dict(zip(prio, sorted(rolled, reverse=True)))
    draft.pop("rolled", None)
    return draft


def test_save_with_roll_uses_the_server_roll(signed_in, rules):
    app, client, user = signed_in
    token = _token(client)
    rolled = _post(client, "/characters/roll", {}, token).get_json()["rolled"]
    draft = _roll_draft(rules, rolled)
    draft["increase"] = {"STR": 1, "CON": 1, "DEX": 1}
    draft["rolled"] = [3, 3, 3, 3, 3, 3]          # a client lie: must be ignored
    resp = _create(client, draft, token)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    [ch] = _characters(app)
    assert ch.data["choices"]["rolled"] == rolled, "saved roll must be the server's"
    expect = dict(draft, rolled=rolled)
    assert ch.data["built"] == rules.build(RULESET, expect)


def test_save_with_roll_refuses_client_rolled_without_server_roll(signed_in, rules):
    app, client, _ = signed_in
    draft = _draft(rules)
    draft["ability_method"] = "roll"
    draft["rolled"] = [18, 18, 18, 18, 18, 18]
    draft["scores"] = {a: 18 for a in ABILS}
    draft["increase"] = {"STR": 1, "CON": 1, "DEX": 1}
    resp = _create(client, draft)
    assert resp.status_code == 400
    assert resp.get_json()["errors"]
    assert _characters(app) == []


def test_save_with_roll_refuses_scores_from_a_client_roll(signed_in, rules):
    app, client, _ = signed_in
    token = _token(client)
    rolled = _post(client, "/characters/roll", {}, token).get_json()["rolled"]
    fake = [18, 18, 18, 18, 18, 18]
    if sorted(rolled) == fake:   # 1 in 6**24; keep the test honest anyway
        pytest.skip("server rolled six 18s")
    draft = _draft(rules)
    draft["ability_method"] = "roll"
    draft["rolled"] = fake
    draft["scores"] = {a: 18 for a in ABILS}
    draft["increase"] = {"STR": 1, "CON": 1, "DEX": 1}
    resp = _create(client, draft, token)
    assert resp.status_code == 400
    assert _characters(app) == []


def test_roll_is_per_session(two_users, rules):
    app, (a, _), (b, _) = two_users
    rolled = _post(a, "/characters/roll", {}).get_json()["rolled"]
    draft = _roll_draft(rules, rolled)
    draft["increase"] = {"STR": 1, "CON": 1, "DEX": 1}
    draft["rolled"] = rolled                       # b never rolled
    resp = _create(b, draft)
    assert resp.status_code == 400, "a roll from another session must not count"
    assert _characters(app) == []


# ── creating a character ─────────────────────────────────────────────────────

@pytest.mark.parametrize("cls,species,bg", [("Fighter", "Human", "Soldier"),
                                            ("Wizard", "Gnome", "Sage")])
def test_create_valid_character_saves_choices_and_built(signed_in, rules, cls, species, bg):
    app, client, user = signed_in
    draft = _draft(rules, cls, species, bg, name=f"Test {cls}")
    resp = _create(client, draft)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    body = resp.get_json()
    [ch] = _characters(app)
    assert body["id"] == ch.id
    assert body["url"] == f"/characters/{ch.id}"
    assert ch.owner_user_id == user.id
    assert ch.owner_guest_id is None
    assert ch.premade_key is None
    assert ch.name == f"Test {cls}"
    assert ch.data["choices"] == draft
    assert ch.data["built"] == rules.build(RULESET, draft)
    assert ch.created_at is not None


def test_saved_character_carries_no_ruleset(signed_in, rules):
    app, client, _ = signed_in
    assert _create(client, _draft(rules)).status_code == 201
    [ch] = _characters(app)
    assert "ruleset" not in ch.data
    assert "ruleset" not in ch.data["choices"]


def test_create_invalid_gives_400_with_errors_and_saves_nothing(signed_in, rules):
    app, client, _ = signed_in
    draft = _draft(rules, name="")
    draft["class"] = "Artificer"
    resp = _create(client, draft)
    assert resp.status_code == 400
    errors = resp.get_json()["errors"]
    assert errors == rules.validate(RULESET, draft)
    fields = {e["field"] for e in errors}
    assert {"name", "class"} <= fields
    assert _characters(app) == []


def test_create_bad_standard_array_refused(signed_in, rules):
    app, client, _ = signed_in
    draft = _draft(rules)
    draft["scores"] = {a: 15 for a in ABILS}
    resp = _create(client, draft)
    assert resp.status_code == 400
    assert any(e["field"] == "scores" for e in resp.get_json()["errors"])
    assert _characters(app) == []


@pytest.mark.parametrize("payload", [{}, {"draft": None}, {"draft": "Fighter"}, {"draft": []}])
def test_create_malformed_payload_is_400(signed_in, payload):
    app, client, _ = signed_in
    resp = _post(client, "/characters", payload)
    assert resp.status_code == 400
    assert _characters(app) == []


# ── My characters ────────────────────────────────────────────────────────────

def test_my_characters_lists_only_mine(two_users, rules):
    app, (a, _), (b, _) = two_users
    assert _create(a, _draft(rules, name="Alderic Mine")).status_code == 201
    assert _create(b, _draft(rules, "Wizard", "Gnome", "Sage", name="Zyphra Theirs")).status_code == 201
    html = a.get("/characters").get_data(as_text=True)
    assert "Alderic Mine" in html
    assert "Zyphra Theirs" not in html
    [mine, _theirs] = _characters(app)
    assert f'/characters/{mine.id}"' in html


def test_my_characters_empty_list_renders(signed_in):
    _, client, _ = signed_in
    resp = client.get("/characters")
    assert resp.status_code == 200
    assert "/characters/new" in resp.get_data(as_text=True)


# ── owner-only access ────────────────────────────────────────────────────────

@pytest.mark.parametrize("suffix", ["", "/sheet.json"])
def test_another_users_character_is_404(two_users, rules, suffix):
    app, (a, _), (b, _) = two_users
    assert _create(a, _draft(rules, name="Private Pip")).status_code == 201
    [ch] = _characters(app)
    assert a.get(f"/characters/{ch.id}{suffix}").status_code == 200
    resp = b.get(f"/characters/{ch.id}{suffix}")
    assert resp.status_code == 404
    assert "Private Pip" not in resp.get_data(as_text=True)


@pytest.mark.parametrize("suffix", ["", "/sheet.json"])
def test_nonexistent_character_is_404(signed_in, suffix):
    _, client, _ = signed_in
    assert client.get(f"/characters/999999{suffix}").status_code == 404


# ── the sheet page and its JSON (AC8, D11) ───────────────────────────────────

def test_sheet_json_is_parsed_rendered_md(signed_in, rules):
    app, client, _ = signed_in
    from talecast_web.creation.render import render_md
    from talecast_web.game import sheet_parse
    draft = _draft(rules, "Wizard", "Gnome", "Sage", name="Quill Ashdown")
    assert _create(client, draft).status_code == 201
    [ch] = _characters(app)
    resp = client.get(f"/characters/{ch.id}/sheet.json")
    assert resp.status_code == 200
    assert resp.mimetype == "application/json"
    sheet = resp.get_json()
    assert sheet == sheet_parse(render_md(ch.data["built"]))
    assert sheet["plain"] == []
    assert sheet["name"] == "Quill Ashdown"


def test_sheet_page_uses_the_phone_sheet_component(signed_in, rules):
    app, client, _ = signed_in
    assert _create(client, _draft(rules, name="Tamsin Vale")).status_code == 201
    [ch] = _characters(app)
    resp = client.get(f"/characters/{ch.id}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert re.search(r'<script[^>]*src="/game-static/phone/sheet\.js"', html)
    assert re.search(r'<link[^>]*href="/game-static/phone/phone\.css"', html)
    assert re.search(r'id="sheet[\w-]*"', html), "no sheet mount element"
    assert f"/characters/{ch.id}/sheet.json" in html
    assert "Tamsin Vale" in html


def test_sheet_page_assets_are_served(client):
    for path in ("/game-static/phone/sheet.js", "/game-static/phone/phone.css"):
        assert client.get(path).status_code == 200, path


def test_create_then_open_round_trip(signed_in, rules):
    _, client, _ = signed_in
    url = _create(client, _draft(rules, name="Roundtrip Rook")).get_json()["url"]
    assert client.get(url).status_code == 200
    assert client.get(url + "/sheet.json").get_json()["name"] == "Roundtrip Rook"


# ── CSRF on every POST ───────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/characters", "/characters/options",
                                  "/characters/defaults", "/characters/roll"])
def test_json_posts_need_csrf(signed_in, rules, path):
    app, client, _ = signed_in
    payload = {"/characters": {"draft": _draft(rules)},
               "/characters/options": {"draft": _draft(rules)},
               "/characters/defaults": {"class": "Fighter", "species": "Human",
                                        "background": "Soldier"},
               "/characters/roll": {}}[path]
    resp = client.post(path, json=payload)
    assert resp.status_code == 400, f"POST {path} with no CSRF token gave {resp.status_code}"
    resp = client.post(path, json=payload, headers={"X-CSRFToken": "not-a-token"})
    assert resp.status_code == 400
    assert _characters(app) == []
    resp = _post(client, path, payload)
    assert resp.status_code in (200, 201), f"POST {path} with the token gave {resp.status_code}"
