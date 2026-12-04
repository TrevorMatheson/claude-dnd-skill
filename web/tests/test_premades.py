"""S7: premade characters — the 12 premades, the premades page, picking one.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S7. Covers AC19 and D36
(and D15's "Pick a premade"). Guests (D6) arrive in S14: guest picks are not
tested here.

CONTRACT these tests assume (the builder follows it)
====================================================

File web/talecast_web/creation/premades_2024.json (UTF-8, read-only at runtime):
  a JSON list of exactly 12 entries, one per 2024 class:
    {
      "key":         str, unique, [a-z0-9_-]+ (used in URLs),
      "personality": str, non-empty (a line or two),
      "backstory":   str, non-empty (a short paragraph),
      "draft":       a complete 2024 draft (the rules contract in
                     web/tests/test_rules_2024.py), name included.
                     ability_method is "standard" or "point_buy" — never
                     "roll": a premade can't rely on a session's 4d6 roll.
    }
  Names are original (not famous characters) and unique.

Module talecast_web.creation.premades:
  list_premades() -> [{"key", "name", "class", "species", "background",
                       "summary"}, ...]   12 rows, file order; "summary" is
                                          non-empty text (e.g. the personality)
  get(key)        -> a deep copy of that premade's draft; KeyError for an
                     unknown key. Changing the returned dict never changes a
                     later get().
  entry(key)      -> a deep copy of the whole entry (key, personality,
                     backstory, draft); KeyError for an unknown key.
  Nothing in the module writes the JSON file.

Routes (sign-in required, as in test_character_routes.py: signed-out GET
redirects to /signin, signed-out POST gives 302 to /signin or 401; POSTs are
JSON with X-CSRFToken from the page's <meta name="csrf-token">):

  GET  /characters/premades           Lists all 12 by name, with a pick
                                      action per premade that refers to
                                      /characters/premades/<key>. Carries
                                      <meta name="csrf-token">.
  GET  /characters/new                Links to /characters/premades with the
                                      text "Pick a premade".
  POST /characters/premades/<key>     JSON {} -> 201 {"id": int,
                                      "url": "/characters/<id>"}. Makes a new
                                      Character: owner_user_id = the picker,
                                      premade_key = key, name = the premade's
                                      name, data = {"choices": get(key),
                                      "built": rules.build("2024", get(key)),
                                      "personality": ..., "backstory": ...}.
                                      Unknown key -> 404, nothing saved.

Run from the worktree root:  python -m pytest web/tests/test_premades.py
"""
import copy
import hashlib
import itertools
import json
import re

import pytest
import sqlalchemy as sa

from conftest import WEB_DIR, dispose_app, signup

RULESET = "2024"
PASSWORD = "correct horse battery staple"
CLASSES = ("Barbarian", "Bard", "Cleric", "Druid", "Fighter", "Monk", "Paladin",
           "Ranger", "Rogue", "Sorcerer", "Warlock", "Wizard")
PREMADES_FILE = WEB_DIR / "talecast_web" / "creation" / "premades_2024.json"

# Well-known characters a premade must not be named after (D36: original names).
FAMOUS = {
    "drizzt", "drizzt do'urden", "elminster", "mordenkainen", "bigby", "tasha",
    "vecna", "strahd", "raistlin", "caramon", "tanis", "sturm", "tasslehoff",
    "bruenor", "wulfgar", "catti-brie", "regis", "minsc", "jaheira", "imoen",
    "volo", "gale", "astarion", "shadowheart", "karlach", "lae'zel", "wyll",
    "gandalf", "aragorn", "legolas", "gimli", "frodo", "bilbo", "conan",
    "vax", "vex", "grog", "percy", "scanlan", "keyleth", "pike", "vox machina",
    "jester", "caleb", "beauregard", "fjord", "caduceus", "mollymauk",
}

_n = itertools.count()


def _email():
    return f"picker{next(_n)}@example.com"


@pytest.fixture(scope="module")
def rules():
    from talecast_web.creation import rules as r
    return r


@pytest.fixture(scope="module")
def premades():
    from talecast_web.creation import premades as p
    return p


@pytest.fixture(scope="module")
def raw():
    assert PREMADES_FILE.is_file(), f"{PREMADES_FILE} is missing"
    return json.loads(PREMADES_FILE.read_text(encoding="utf-8"))


def _digest():
    return hashlib.sha256(PREMADES_FILE.read_bytes()).hexdigest()


# ── the data file ────────────────────────────────────────────────────────────

def test_file_holds_exactly_12_entries(raw):
    assert isinstance(raw, list), "premades_2024.json should be a JSON list"
    assert len(raw) == 12, f"expected 12 premades, found {len(raw)}"


def test_one_premade_per_class(raw):
    classes = sorted(e["draft"]["class"] for e in raw)
    assert classes == sorted(CLASSES), f"one of each class expected, got {classes}"


def test_keys_are_unique_and_url_safe(raw):
    keys = [e.get("key") for e in raw]
    assert all(isinstance(k, str) and re.fullmatch(r"[a-z0-9_-]+", k) for k in keys), keys
    assert len(set(keys)) == 12, f"duplicate keys: {keys}"


def test_names_are_unique_non_empty_and_original(raw):
    names = [e["draft"].get("name") for e in raw]
    assert all(isinstance(n, str) and n.strip() for n in names), names
    assert len({n.strip().lower() for n in names}) == 12, f"duplicate names: {names}"
    for n in names:
        low = n.strip().lower()
        hits = [f for f in FAMOUS if f == low or re.search(r"\b%s\b" % re.escape(f), low)]
        assert not hits, f"{n!r} borrows a famous character's name ({hits})"


@pytest.mark.parametrize("field", ["personality", "backstory"])
def test_every_premade_has_personality_and_backstory(raw, field):
    for e in raw:
        text = e.get(field)
        assert isinstance(text, str) and text.strip(), \
            f"premade {e.get('key')!r} has no {field}"
    texts = [e[field].strip() for e in raw]
    assert len(set(texts)) == 12, f"every premade should have its own {field}"


def test_backstories_are_more_than_a_line(raw):
    for e in raw:
        assert len(e["backstory"].split()) >= 25, \
            f"premade {e['key']!r} backstory is too short to be a backstory"


def test_no_premade_relies_on_a_roll(raw):
    for e in raw:
        method = e["draft"].get("ability_method")
        assert method in ("standard", "point_buy"), \
            f"premade {e['key']!r} uses ability method {method!r}"
        assert "rolled" not in e["draft"], f"premade {e['key']!r} carries a roll"


@pytest.mark.parametrize("index", range(12))
def test_each_premade_validates_and_builds(raw, rules, index):
    assert len(raw) > index, "fewer than 12 premades"
    e = raw[index]
    errors = rules.validate(RULESET, e["draft"])
    assert errors == [], f"premade {e['key']!r} is invalid: {errors}"
    built = rules.build(RULESET, e["draft"])
    assert built["level"] == 1
    assert built["class"] == e["draft"]["class"]
    assert built["name"] == e["draft"]["name"].strip()


# ── the premades module ──────────────────────────────────────────────────────

def test_list_premades_shape(premades, raw):
    rows = premades.list_premades()
    assert len(rows) == 12
    for row, e in zip(rows, raw):
        for f in ("key", "name", "class", "species", "background", "summary"):
            assert f in row, f"list_premades() row lacks {f!r}: {row}"
        assert row["key"] == e["key"]
        assert row["name"] == e["draft"]["name"]
        assert row["class"] == e["draft"]["class"]
        assert row["species"] == e["draft"]["species"]
        assert row["background"] == e["draft"]["background"]
        assert isinstance(row["summary"], str) and row["summary"].strip()


def test_get_returns_the_draft(premades, raw):
    for e in raw:
        assert premades.get(e["key"]) == e["draft"]


def test_entry_returns_the_whole_entry(premades, raw):
    for e in raw:
        assert premades.entry(e["key"]) == e


def test_get_unknown_key_raises_keyerror(premades):
    with pytest.raises(KeyError):
        premades.get("no-such-premade")
    with pytest.raises(KeyError):
        premades.entry("no-such-premade")


def test_get_returns_a_deep_copy(premades, raw):
    key = raw[0]["key"]
    original = copy.deepcopy(premades.get(key))
    got = premades.get(key)
    got["name"] = "Changed"
    got["scores"]["STR"] = 3
    if isinstance(got.get("skills"), list):
        got["skills"].append("Nonsense")
    ent = premades.entry(key)
    ent["backstory"] = "changed"
    ent["draft"]["name"] = "Changed again"
    assert premades.get(key) == original
    assert premades.entry(key)["backstory"] == raw[0]["backstory"]
    rows = premades.list_premades()
    rows[0]["name"] = "Changed"
    assert premades.list_premades()[0]["name"] == raw[0]["draft"]["name"]


def test_module_never_writes_the_file(premades, raw):
    before = _digest()
    for e in raw:
        premades.get(e["key"])["name"] = "x"
        premades.entry(e["key"])
    premades.list_premades()
    assert _digest() == before


# ── pages and routes ─────────────────────────────────────────────────────────

def _meta_csrf(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]*)"', html)
    assert m and m.group(1), "no <meta name=\"csrf-token\"> with a token on the page"
    return m.group(1)


def _token(client):
    resp = client.get("/characters/premades")
    assert resp.status_code == 200, f"GET /characters/premades gave {resp.status_code}"
    return _meta_csrf(resp.get_data(as_text=True))


def _pick(client, key, token=None):
    headers = {"X-CSRFToken": token if token is not None else _token(client)}
    return client.post(f"/characters/premades/{key}", json={}, headers=headers)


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


def _character(app, char_id):
    from talecast_web.models import Character
    with app.extensions["talecast_sessions"]() as s:
        return s.get(Character, char_id)


@pytest.fixture
def signed_in(csrf_app, csrf_client):
    user = _user(csrf_app, csrf_client)
    return csrf_app, csrf_client, user


@pytest.fixture
def two_users(make_app):
    app = make_app(WTF_CSRF_ENABLED=True)
    a, b = app.test_client(), app.test_client()
    ua, ub = _user(app, a), _user(app, b)
    yield app, (a, ua), (b, ub)
    dispose_app(app)


def test_premades_page_redirects_to_signin_when_signed_out(client):
    resp = client.get("/characters/premades")
    assert resp.status_code in (302, 303), f"signed out gave {resp.status_code}"
    assert "/signin" in resp.headers["Location"]


def test_pick_refused_when_signed_out(app, client, raw):
    resp = client.post(f"/characters/premades/{raw[0]['key']}", json={})
    assert resp.status_code in (302, 303, 401), f"signed out gave {resp.status_code}"
    if resp.status_code != 401:
        assert "/signin" in resp.headers["Location"]
    assert _characters(app) == []


def test_premades_page_lists_all_12_with_a_pick_action(signed_in, raw):
    _, client, _ = signed_in
    resp = client.get("/characters/premades")
    assert resp.status_code == 200, f"GET /characters/premades gave {resp.status_code}"
    html = resp.get_data(as_text=True)
    _meta_csrf(html)
    for e in raw:
        name = e["draft"]["name"]
        assert name in html or name.replace("'", "&#39;") in html, f"{name!r} not listed"
        assert f"/characters/premades/{e['key']}" in html, \
            f"no pick action for premade {e['key']!r}"
        assert e["draft"]["class"] in html


def test_creator_links_to_pick_a_premade(signed_in):
    _, client, _ = signed_in
    html = client.get("/characters/new").get_data(as_text=True)
    assert re.search(r'<a[^>]*href="/characters/premades"[^>]*>[^<]*Pick a premade', html), \
        'the creator has no "Pick a premade" link to /characters/premades'


def test_pick_needs_csrf(signed_in, raw):
    app, client, _ = signed_in
    resp = client.post(f"/characters/premades/{raw[0]['key']}", json={})
    assert resp.status_code == 400, f"a pick without CSRF gave {resp.status_code}"
    assert _characters(app) == []


def test_pick_unknown_key_is_404_and_saves_nothing(signed_in):
    app, client, _ = signed_in
    resp = _pick(client, "no-such-premade")
    assert resp.status_code == 404, f"unknown premade gave {resp.status_code}"
    assert _characters(app) == []


@pytest.mark.parametrize("index", range(12))
def test_pick_makes_a_character_owned_by_the_picker(signed_in, premades, rules, raw, index):
    app, client, user = signed_in
    e = raw[index]
    resp = _pick(client, e["key"])
    assert resp.status_code == 201, f"pick {e['key']!r} gave {resp.status_code}: {resp.get_data(as_text=True)[:300]}"
    body = resp.get_json()
    assert isinstance(body.get("id"), int)
    assert body["url"] == f"/characters/{body['id']}"
    ch = _character(app, body["id"])
    assert ch is not None
    assert ch.owner_user_id == user.id
    assert ch.owner_guest_id is None
    assert ch.premade_key == e["key"]
    assert ch.name == e["draft"]["name"].strip()
    assert ch.data["choices"] == e["draft"]
    assert ch.data["built"] == rules.build(RULESET, e["draft"])
    assert ch.data.get("personality") == e["personality"]
    assert ch.data.get("backstory") == e["backstory"]


def test_picked_character_shows_on_my_characters_and_its_sheet(signed_in, raw):
    _, client, _ = signed_in
    e = raw[0]
    body = _pick(client, e["key"]).get_json()
    listing = client.get("/characters").get_data(as_text=True)
    assert f"/characters/{body['id']}" in listing
    assert client.get(body["url"]).status_code == 200
    sheet = client.get(f"{body['url']}/sheet.json")
    assert sheet.status_code == 200
    assert e["draft"]["name"] in json.dumps(sheet.get_json())


def test_editing_the_copy_leaves_the_premade_untouched(signed_in, premades, raw):
    """No edit route exists yet: edit the DB row directly, as an edit would."""
    app, client, _ = signed_in
    e = raw[0]
    before_bytes = PREMADES_FILE.read_bytes()
    before_mtime = PREMADES_FILE.stat().st_mtime_ns

    first = _pick(client, e["key"])
    assert first.status_code == 201
    first_id = first.get_json()["id"]

    from talecast_web.models import Character
    with app.extensions["talecast_sessions"]() as s:
        ch = s.get(Character, first_id)
        ch.name = "Renamed by player"
        data = copy.deepcopy(ch.data)
        data["choices"]["name"] = "Renamed by player"
        data["built"]["name"] = "Renamed by player"
        data["notes"] = "My own notes."
        data["backstory"] = "A backstory I rewrote."
        ch.data = data
        s.commit()

    assert PREMADES_FILE.read_bytes() == before_bytes, "premades_2024.json changed"
    assert PREMADES_FILE.stat().st_mtime_ns == before_mtime, "premades_2024.json was rewritten"
    assert premades.get(e["key"]) == e["draft"]

    second = _pick(client, e["key"])
    assert second.status_code == 201
    second_id = second.get_json()["id"]
    assert second_id != first_id
    ch2 = _character(app, second_id)
    assert ch2.name == e["draft"]["name"].strip()
    assert ch2.data["choices"] == e["draft"]
    assert ch2.data["built"]["name"] == e["draft"]["name"].strip()
    assert ch2.data.get("backstory") == e["backstory"]
    assert "notes" not in ch2.data

    ch1 = _character(app, first_id)
    assert ch1.name == "Renamed by player", "the second pick changed the first copy"
    assert PREMADES_FILE.read_bytes() == before_bytes


def test_two_users_picking_get_independent_characters(two_users, raw):
    app, (a, ua), (b, ub) = two_users
    key = raw[0]["key"]
    ra, rb = _pick(a, key), _pick(b, key)
    assert ra.status_code == 201 and rb.status_code == 201
    ida, idb = ra.get_json()["id"], rb.get_json()["id"]
    assert ida != idb
    ca, cb = _character(app, ida), _character(app, idb)
    assert ca.owner_user_id == ua.id
    assert cb.owner_user_id == ub.id
    # Each owner sees only their own copy.
    assert a.get(f"/characters/{idb}").status_code == 404
    assert b.get(f"/characters/{ida}").status_code == 404

    from talecast_web.models import Character
    with app.extensions["talecast_sessions"]() as s:
        ch = s.get(Character, ida)
        ch.name = "Only A's"
        s.commit()
    assert _character(app, idb).name == raw[0]["draft"]["name"].strip()
