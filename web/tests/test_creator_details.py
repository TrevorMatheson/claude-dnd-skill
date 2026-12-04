"""S8a: full rules for every creator choice (spec D44).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S8a. Spec:
docs/specs/2026-11-29-web-app.md, "Changes 2026-12-01", D44.

CONTRACT these tests assume (the builder follows it)
====================================================

rules.details(ruleset, kind, key) -> dict
    kind is one of DETAIL_KINDS below; key is the name exactly as it appears in
    creation_2024.json (a lineage's key is its option name, e.g. "Drow";
    lineage names are unique across species). An unknown ruleset, kind or key
    raises ValueError, as rules.defaults() does for an unknown class.
    Every result has "kind", "key" and "name" (== key). Then, by kind:
      class          hit_die, primary, saves, skills {count, options},
                     proficiencies {armor, weapons, tools}, weapon_mastery,
                     features [{name, text}], spellcasting (None, or a dict with
                     ability, cantrips, prepared, slots), equipment {options}
      species        size, speed, creature_type, traits [{name, text}],
                     lineage (None, or {name, options [{name, text}]})
      lineage        species, text
      background     abilities, feat {name, text}, skills, tool, equipment
      feat, fighting_style, invocation
                     text
      spell          level, school, casting_time, range, components, duration,
                     concentration, ritual, text
      item           cost, type, text; weapons also properties and mastery
    Every text above is a non-empty string (D44: a missing text is a data bug).

rules.grants(ruleset, draft) -> list of dicts
    Everything the choices so far give. (Ruleset first, like options(),
    validate() and build(); a draft carries no ruleset.) Each entry:
      {"source": "class" | "species" | "background",
       "kind": "feature" | "trait" | "feat" | "save" | "skill" | "armor"
               | "weapon" | "tool" | "language" | "spell" | "item",
       "name": str,
       "text": str}            # non-empty for feature, trait, feat, spell
    A feature/trait/feat whose choice is made may carry it in the name, as
    build() does: "Fighting Style (Archery)". Never raises on a partial or
    malformed draft; an empty draft gives [].

Routes (signed in; signed out a GET redirects to /signin, a POST gives 302/401)
  GET  /characters/details/<kind>/<key>?ruleset=2024
       -> 200 {"details": rules.details(...), "attribution": <data attribution>}
       unknown kind or key -> 404
  POST /characters/grants  JSON {"draft": {...}}, X-CSRFToken header
       -> 200 {"grants": rules.grants("2024", draft)}
  GET  /characters/new  also has:
       - a Details button for each of class, species and background:
         <button ... data-details-kind="class"> (and "species", "background")
       - an element id="details-view" (the phone sheet / wide side panel)
       - an element id="what-you-get" (the live summary)
       - the SRD attribution: "SRD 5.2.1" and "CC-BY-4.0" (or "Creative Commons")
       - boot JSON (#creator-boot) with "grants" == rules.grants("2024", draft)
  GET  /characters/<id>  also has data-details-src="/characters/<id>/details.json"
       and the SRD attribution.
  GET  /characters/<id>/details.json  (owner only, else 404)
       -> 200 {"attribution": str,
               "entries": {<name as on the sheet>: {kind, name, text, source}}}
       with an entry for every built feature name, every spell (class,
       innate/feat) and every inventory item name; each text non-empty.
  sheet-page.js reads data-details-src and marks names openable with a
  data-details attribute.

Browser checks (verify mode, not here): at 375x812 Details opens a full-screen
sheet, closes, and its Choose button picks the option; on a wide screen a side
panel shows the highlighted option; the summary updates when the class
changes; a feature name on the saved sheet opens its text.

Run from the worktree root:  python -m pytest web/tests/test_creator_details.py
"""
import itertools
import json
import re
import urllib.parse

import pytest

from conftest import REPO_ROOT, WEB_DIR, dispose_app, signup

RULESET = "2024"
PASSWORD = "correct horse battery staple"
DETAIL_KINDS = ("class", "species", "lineage", "background", "feat",
                "fighting_style", "invocation", "spell", "item")
SOURCES = {"class", "species", "background"}

_n = itertools.count()


def _email():
    return f"reader{next(_n)}@example.com"


@pytest.fixture(scope="module")
def rules():
    from talecast_web.creation import rules as r
    return r


@pytest.fixture(scope="module")
def data():
    with open(REPO_ROOT / "skills" / "dnd" / "data" / "creation_2024.json",
              encoding="utf-8") as fh:
        return json.load(fh)


def _keys(data):
    """Every (kind, key) the creator can offer, read straight from the data."""
    out = [("class", k) for k in data["classes"]]
    out += [("species", k) for k in data["species"]]
    for s in data["species"].values():
        if s.get("lineage"):
            out += [("lineage", o["name"]) for o in s["lineage"]["options"]]
    out += [("background", k) for k in data["backgrounds"]]
    out += [("feat", k) for k in data["origin_feats"]]
    out += [("fighting_style", k) for k in data["fighting_styles"]]
    out += [("invocation", k) for k in data["invocations"]]
    out += [("spell", k) for k in data["spells"]]
    out += [("item", k) for k in data["items"]]
    return out


def _all_keys():
    with open(REPO_ROOT / "skills" / "dnd" / "data" / "creation_2024.json",
              encoding="utf-8") as fh:
        return _keys(json.load(fh))


def _text_ok(t):
    return isinstance(t, str) and t.strip() != ""


# ── rules.details ───────────────────────────────────────────────────────────

def test_details_exists(rules):
    assert callable(getattr(rules, "details", None)), "rules.details() is missing"


def test_lineage_names_are_unique(data):
    names = [o["name"] for s in data["species"].values() if s.get("lineage")
             for o in s["lineage"]["options"]]
    assert len(names) == len(set(names)), "lineage keys must be unique to be looked up by name"


@pytest.mark.parametrize("kind,key", _all_keys(), ids=lambda v: str(v))
def test_every_option_has_details(rules, kind, key):
    d = rules.details(RULESET, kind, key)
    assert isinstance(d, dict) and d, f"{kind} {key}: empty details"
    assert d.get("kind") == kind and d.get("key") == key and d.get("name") == key
    if kind == "class":
        assert d["features"], f"{key}: no level-1 features"
        for f in d["features"]:
            assert _text_ok(f.get("name")) and _text_ok(f.get("text")), f"{key}: {f}"
    elif kind == "species":
        assert d["traits"], f"{key}: no traits"
        for t in d["traits"]:
            assert _text_ok(t.get("name")) and _text_ok(t.get("text")), f"{key}: {t}"
        if d.get("lineage"):
            for o in d["lineage"]["options"]:
                assert _text_ok(o.get("text")), f"{key} lineage {o.get('name')}: no text"
    elif kind == "background":
        assert _text_ok(d["feat"].get("name")) and _text_ok(d["feat"].get("text")), \
            f"{key}: background feat needs its full text"
    else:
        assert _text_ok(d.get("text")), f"{kind} {key}: missing text (D44: a data bug)"


def test_class_details_fields(rules, data):
    for cls, row in data["classes"].items():
        d = rules.details(RULESET, "class", cls)
        assert d["hit_die"] == row["hit_die"]
        assert d["primary"] == row["primary"]
        assert d["saves"] == row["saves"]
        assert d["skills"]["count"] == row["skills"]["count"]
        assert d["skills"]["options"] == row["skills"]["options"]
        for k in ("armor", "weapons", "tools"):
            assert d["proficiencies"][k] == row["proficiencies"][k], f"{cls} {k}"
        assert d["weapon_mastery"] == row.get("weapon_mastery")
        assert [f["name"] for f in d["features"]] == [f["name"] for f in row["features"]]
        # Word for word from the data.
        assert [f["text"] for f in d["features"]] == [f["text"] for f in row["features"]]
        assert "spellcasting" in d and "equipment" in d
        assert d["equipment"]["options"], f"{cls}: no starting equipment choices"


def test_caster_class_details_spellcasting(rules):
    sc = rules.details(RULESET, "class", "Wizard")["spellcasting"]
    assert sc and sc["ability"] == "INT"
    for k in ("cantrips", "prepared", "slots"):
        assert k in sc, f"Wizard spellcasting lacks {k}"
    assert rules.details(RULESET, "class", "Fighter")["spellcasting"] is None


def test_species_details_fields(rules, data):
    d = rules.details(RULESET, "species", "Elf")
    row = data["species"]["Elf"]
    assert d["size"] == row["size"] and d["speed"] == row["speed"]
    assert d["creature_type"] == row["creature_type"]
    assert [t["name"] for t in d["traits"]] == [t["name"] for t in row["traits"]]
    assert {o["name"] for o in d["lineage"]["options"]} == {"Drow", "High Elf", "Wood Elf"}
    assert rules.details(RULESET, "species", "Human")["lineage"] is None


def test_lineage_details(rules, data):
    d = rules.details(RULESET, "lineage", "Drow")
    assert d["species"] == "Elf"
    assert d["text"] == data["species"]["Elf"]["lineage"]["options"][0]["text"]


def test_background_details_fields(rules, data):
    d = rules.details(RULESET, "background", "Soldier")
    row = data["backgrounds"]["Soldier"]
    assert d["abilities"] == row["abilities"]
    assert d["feat"]["name"] == "Savage Attacker"
    assert d["feat"]["text"] == data["origin_feats"]["Savage Attacker"]["text"]
    assert d["skills"] == row["skills"]
    assert "Gaming Set" in d["tool"]
    assert d["equipment"]["options"]


def test_feat_style_invocation_text_word_for_word(rules, data):
    assert rules.details(RULESET, "feat", "Alert")["text"] == data["origin_feats"]["Alert"]["text"]
    assert rules.details(RULESET, "fighting_style", "Archery")["text"] == data["fighting_styles"]["Archery"]
    assert (rules.details(RULESET, "invocation", "Armor of Shadows")["text"]
            == data["invocations"]["Armor of Shadows"])


def test_spell_details_fields(rules, data):
    for name, row in data["spells"].items():
        d = rules.details(RULESET, "spell", name)
        for k in ("level", "school", "casting_time", "range", "components",
                  "duration", "concentration", "ritual", "text"):
            assert k in d, f"spell {name}: no {k}"
            assert d[k] == row[k], f"spell {name}: {k} differs from the data"


def test_weapon_item_details(rules):
    d = rules.details(RULESET, "item", "Dagger")
    assert d["cost"] == "2 GP" and d["type"] == "weapon"
    assert "Finesse" in d["properties"]
    assert d["mastery"] == "Nick"
    assert _text_ok(d.get("text")), "Dagger: items and weapons need text too (D44)"


@pytest.mark.parametrize("kind,key", [
    ("class", "Necromancer"), ("spell", "Wish"), ("item", "Vorpal Sword"),
    ("lineage", "Human"), ("nonsense", "Fighter"),
])
def test_unknown_details_raise_valueerror(rules, kind, key):
    with pytest.raises(ValueError):
        rules.details(RULESET, kind, key)


# ── rules.grants ────────────────────────────────────────────────────────────

def _base(name):
    return name.split(" (", 1)[0]


def _find(grants, source, kind, name):
    return [g for g in grants if g.get("source") == source and g.get("kind") == kind
            and (g.get("name") == name or _base(g.get("name", "")) == name)]


@pytest.fixture(scope="module")
def fighter_grants(rules):
    assert callable(getattr(rules, "grants", None)), "rules.grants() is missing"
    draft = rules.defaults(RULESET, "Fighter", "Human", "Soldier")
    return rules.grants(RULESET, draft)


def test_grants_entries_shape(fighter_grants):
    assert isinstance(fighter_grants, list) and fighter_grants
    for g in fighter_grants:
        assert g.get("source") in SOURCES, g
        assert _text_ok(g.get("kind")) and _text_ok(g.get("name")), g
        if g["kind"] in ("feature", "trait", "feat", "spell"):
            assert _text_ok(g.get("text")), f"{g['name']}: no text"


@pytest.mark.parametrize("name", ["Fighting Style", "Second Wind", "Weapon Mastery"])
def test_grants_fighter_class_features(fighter_grants, name):
    assert _find(fighter_grants, "class", "feature", name), f"no class feature {name}"


@pytest.mark.parametrize("name", ["Resourceful", "Skillful", "Versatile"])
def test_grants_human_species_traits(fighter_grants, name):
    assert _find(fighter_grants, "species", "trait", name), f"no species trait {name}"


def test_grants_soldier_feat(fighter_grants, data):
    hits = _find(fighter_grants, "background", "feat", "Savage Attacker")
    assert hits, "no background feat Savage Attacker"
    assert hits[0]["text"] == data["origin_feats"]["Savage Attacker"]["text"]


@pytest.mark.parametrize("source,kind,name", [
    ("background", "skill", "Athletics"),
    ("background", "skill", "Intimidation"),
    ("class", "armor", "Heavy armor"),
    ("class", "weapon", "Martial weapons"),
    ("class", "item", "Chain Mail"),
    ("background", "item", "Spear"),
])
def test_grants_training_and_items(fighter_grants, source, kind, name):
    assert _find(fighter_grants, source, kind, name), f"no {source} {kind} {name}"


def test_grants_background_tool(fighter_grants):
    assert any(g["source"] == "background" and g["kind"] == "tool"
               and "Gaming Set" in g["name"] for g in fighter_grants)


def test_grants_class_saves(fighter_grants):
    saves = {g["name"] for g in fighter_grants if g["source"] == "class" and g["kind"] == "save"}
    assert saves & {"STR", "Strength"} and saves & {"CON", "Constitution"}, saves


def test_grants_spells_by_source(rules):
    draft = rules.defaults(RULESET, "Wizard", "Elf", "Sage")
    assert draft.get("lineage") == "Drow"
    g = rules.grants(RULESET, draft)
    for c in draft["cantrips"]:
        assert _find(g, "class", "spell", c), f"no class spell {c}"
    assert _find(g, "species", "spell", "Dancing Lights"), "Drow's Dancing Lights not from species"
    for c in draft["feat:cantrips"]:
        assert _find(g, "background", "spell", c), f"Magic Initiate {c} not from background"


def test_grants_follow_the_class(rules):
    f = rules.grants(RULESET, rules.defaults(RULESET, "Fighter", "Human", "Soldier"))
    w = rules.grants(RULESET, rules.defaults(RULESET, "Wizard", "Human", "Soldier"))
    fn = {_base(g["name"]) for g in f if g["source"] == "class" and g["kind"] == "feature"}
    wn = {_base(g["name"]) for g in w if g["source"] == "class" and g["kind"] == "feature"}
    assert "Second Wind" in fn and "Second Wind" not in wn
    assert "Arcane Recovery" in wn


def test_grants_partial_and_bad_drafts(rules):
    assert rules.grants(RULESET, {}) == []
    only = rules.grants(RULESET, {"class": "Fighter"})
    assert only and {g["source"] for g in only} == {"class"}
    for junk in ({"class": 5}, {"class": "Necromancer"}, None, [], {"species": ["Elf"]}):
        assert rules.grants(RULESET, junk) == []


# ── routes ──────────────────────────────────────────────────────────────────

def _meta_csrf(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]*)"', html)
    assert m and m.group(1), "no csrf-token meta"
    return m.group(1)


def _signed_in(client):
    resp = signup(client, _email(), PASSWORD)
    assert resp.status_code in (302, 303)


def _url(kind, key):
    return f"/characters/details/{kind}/{urllib.parse.quote(key)}?ruleset=2024"


@pytest.fixture
def user_client(app):
    c = app.test_client()
    _signed_in(c)
    yield c
    dispose_app(app)


@pytest.mark.parametrize("kind,key", [
    ("class", "Fighter"), ("species", "Elf"), ("lineage", "Drow"),
    ("background", "Acolyte"), ("feat", "Magic Initiate"),
    ("fighting_style", "Great Weapon Fighting"), ("invocation", "Pact of the Tome"),
    ("spell", "Detect Evil and Good"), ("item", "Calligrapher's Supplies"),
])
def test_details_route(user_client, rules, kind, key):
    resp = user_client.get(_url(kind, key))
    assert resp.status_code == 200, f"GET {_url(kind, key)} gave {resp.status_code}"
    body = resp.get_json()
    assert body["details"] == rules.details(RULESET, kind, key)
    assert "SRD 5.2.1" in body["attribution"]


@pytest.mark.parametrize("kind,key", [("class", "Necromancer"), ("spellz", "Light"),
                                      ("item", "Vorpal Sword")])
def test_details_route_unknown_is_404(user_client, kind, key):
    assert user_client.get(_url(kind, key)).status_code == 404


def test_details_route_needs_sign_in(app):
    resp = app.test_client().get(_url("class", "Fighter"))
    assert resp.status_code in (302, 303) and "/signin" in resp.headers["Location"]
    dispose_app(app)


def test_grants_route(user_client, rules):
    token = _meta_csrf(user_client.get("/characters/new").get_data(as_text=True))
    draft = rules.defaults(RULESET, "Fighter", "Human", "Soldier")
    resp = user_client.post("/characters/grants", json={"draft": draft},
                            headers={"X-CSRFToken": token})
    assert resp.status_code == 200, resp.status_code
    assert resp.get_json()["grants"] == rules.grants(RULESET, draft)


def test_grants_route_needs_sign_in(app):
    resp = app.test_client().post("/characters/grants", json={"draft": {}})
    assert resp.status_code in (302, 303, 401)
    dispose_app(app)


def _attribution_ok(html):
    return "SRD 5.2.1" in html and ("CC-BY-4.0" in html or "Creative Commons" in html)


def test_creator_page_has_details_summary_and_attribution(user_client, rules):
    html = user_client.get("/characters/new").get_data(as_text=True)
    for kind in ("class", "species", "background"):
        assert re.search(rf'<button[^>]*data-details-kind="{kind}"', html), \
            f"no Details button for {kind}"
    assert 'id="details-view"' in html, "no details view (sheet / side panel)"
    assert 'id="what-you-get"' in html, "no What you get summary"
    assert _attribution_ok(html), "no SRD 5.2.1 CC-BY-4.0 attribution on the creator"
    m = re.search(r'<script id="creator-boot" type="application/json">(.*?)</script>', html, re.S)
    boot = json.loads(m.group(1))
    assert boot.get("grants") == rules.grants(RULESET, boot["draft"])


def test_creator_js_uses_details_and_grants():
    js = (WEB_DIR / "static" / "site" / "creator.js").read_text(encoding="utf-8")
    assert "/characters/details/" in js
    assert "/characters/grants" in js


# ── the saved sheet ─────────────────────────────────────────────────────────

def _save(client, rules, cls, species, bg, name):
    token = _meta_csrf(client.get("/characters/new").get_data(as_text=True))
    draft = dict(rules.defaults(RULESET, cls, species, bg), name=name)
    resp = client.post("/characters", json={"draft": draft}, headers={"X-CSRFToken": token})
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()["id"], rules.build(RULESET, draft)


def test_sheet_page_links_details(user_client, rules):
    cid, _ = _save(user_client, rules, "Fighter", "Human", "Soldier", "Brakka")
    html = user_client.get(f"/characters/{cid}").get_data(as_text=True)
    assert f'data-details-src="/characters/{cid}/details.json"' in html
    assert _attribution_ok(html), "no SRD attribution on the sheet page"


@pytest.mark.parametrize("cls,species,bg", [("Fighter", "Human", "Soldier"),
                                            ("Wizard", "Elf", "Sage")])
def test_sheet_details_json_covers_every_name(user_client, rules, cls, species, bg):
    cid, built = _save(user_client, rules, cls, species, bg, f"Hero {cls}")
    resp = user_client.get(f"/characters/{cid}/details.json")
    assert resp.status_code == 200, resp.status_code
    body = resp.get_json()
    assert "SRD 5.2.1" in body["attribution"]
    entries = body["entries"]
    names = [f["name"] for f in built["features"]]
    names += [i["name"] for i in built["inventory"]]
    sc = built.get("spellcasting") or {}
    for k in ("cantrips", "prepared", "always_prepared", "spellbook"):
        names += sc.get(k) or []
    for inn in built.get("innate_spells") or []:
        names += inn.get("cantrips", []) + inn.get("spells", [])
    missing = [n for n in names if n not in entries]
    assert not missing, f"no details for: {missing}"
    for n in names:
        e = entries[n]
        assert _text_ok(e.get("text")), f"{n}: no text"
        assert e.get("kind") in ("feature", "trait", "feat", "spell", "item"), f"{n}: kind {e.get('kind')}"


def test_sheet_details_json_owner_only(app, rules):
    a = app.test_client()
    _signed_in(a)
    cid, _ = _save(a, rules, "Fighter", "Human", "Soldier", "Mine")
    b = app.test_client()
    _signed_in(b)
    assert b.get(f"/characters/{cid}/details.json").status_code == 404
    dispose_app(app)


def test_sheet_page_js_makes_names_openable():
    js = (WEB_DIR / "static" / "site" / "sheet-page.js").read_text(encoding="utf-8")
    assert "detailsSrc" in js or "details-src" in js, "sheet-page.js never reads data-details-src"
    assert "data-details" in js, "sheet-page.js marks no names as openable"


def test_sheet_page_js_sorts_the_sheet_into_tabs():
    """6b sheet: under the header, the sections sit in accessible tabs."""
    js = (WEB_DIR / "static" / "site" / "sheet-page.js").read_text(encoding="utf-8")
    for label in ("Actions", "Features & traits", "Skills", "Inventory", "Story"):
        assert f"'{label}'" in js, f"no {label} tab"
    for attr in ("role', 'tablist'", "role', 'tab'", "role', 'tabpanel'", "aria-selected", "aria-controls"):
        assert attr in js, f"tabs miss {attr}"
    assert "has-hero" in js, "tabs should only apply under the header card"
