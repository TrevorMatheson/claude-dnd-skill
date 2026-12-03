"""S5: render_md(character) writes a character-sheet.md the game parses whole.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S5 (D12: the campaign's
.md copy; plan fact 8: the parser is skills/dnd/display/sheet.py parse()).

CONTRACT these tests assume
  talecast_web.creation.render.render_md(character) -> str
      character is rules.build()'s output (see test_rules_2024.py).
      The text follows skills/dnd/templates/character-sheet.md. Every `## `
      heading must be one sheet.parse() reads (Identity, Ability Scores,
      Combat Stats, Saving Throws, Skills, Attacks, Spell Slots, Known
      Spells / Cantrips, Features & Traits, Equipment & Inventory,
      Backstory & Notes). The template's "Character Pillar" and "Campaign
      History" have no parser and would land in `plain`, so a fresh
      level-1 sheet leaves them out.
      Casters write their spellcasting ability, spell save DC and spell
      attack in the slots or spells section so parse()["spellcasting"]
      finds them; non-casters write no "save DC".
  talecast_web.game.sheet_parse(text) -> dict
      game.py is the only file that imports repo game code (plan "Shape"),
      so the parser is reached through it: a thin wrapper over
      skills/dnd/display/sheet.py parse().
"""
import importlib
import re

import pytest

RULESET = "2024"
ABILS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
MARTIAL = ("Fighter",)
CASTERS = ("Bard", "Cleric", "Druid", "Paladin", "Ranger", "Sorcerer", "Warlock", "Wizard")
CASE = {   # class: (species, background)
    "Fighter": ("Dwarf", "Soldier"),
    "Bard": ("Halfling", "Acolyte"),
    "Cleric": ("Dwarf", "Acolyte"),
    "Druid": ("Elf", "Sage"),
    "Paladin": ("Dragonborn", "Soldier"),
    "Ranger": ("Elf", "Criminal"),
    "Sorcerer": ("Tiefling", "Acolyte"),
    "Warlock": ("Human", "Sage"),
    "Wizard": ("Gnome", "Sage"),
}


@pytest.fixture(scope="module")
def rules():
    try:
        return importlib.import_module("talecast_web.creation.rules")
    except ImportError as e:
        pytest.fail(f"S5 not built: talecast_web.creation.rules can't be imported ({e})")


@pytest.fixture(scope="module")
def render():
    try:
        return importlib.import_module("talecast_web.creation.render")
    except ImportError as e:
        pytest.fail(f"S5 not built: talecast_web.creation.render can't be imported ({e})")


@pytest.fixture(scope="module")
def sheet_parse():
    from talecast_web import game
    fn = getattr(game, "sheet_parse", None)
    if fn is None:
        pytest.fail("S5 not built: talecast_web.game.sheet_parse (wrapper over sheet.parse) is missing")
    return fn


def _norm(s):
    return re.sub(r"\s+", " ", str(s).replace("’", "'")).strip().lower()


def built(rules, cls, gold=False):
    species, bg = CASE[cls]
    draft = rules.defaults(RULESET, cls, species, bg)
    draft["name"] = f"Test {cls}"
    if gold:
        from talecast_web.creation import data as d
        opts = d.load(RULESET)["classes"][cls]["equipment"]["options"]
        draft["class_equipment"] = [o["id"] for o in opts if not o["items"]][0]
        draft["background_equipment"] = "B"
    assert rules.validate(RULESET, draft) == []
    return rules.build(RULESET, draft)


def roundtrip(rules, render, sheet_parse, cls, **kw):
    c = built(rules, cls, **kw)
    md = render.render_md(c)
    assert isinstance(md, str) and md.startswith(f"# {c['name']}\n"), md[:80]
    return c, md, sheet_parse(md)


def _check_common(c, s, md):
    assert s["plain"] == [], f"sections fell back to plain: {[p['title'] for p in s['plain']]}"
    assert s["name"] == c["name"]

    ident = s["identity"]
    assert c["class"].lower() in ident.get("class", "").lower(), ident
    assert re.search(r"\b1\b", ident.get("level", "")), ident
    race = ident.get("species") or ident.get("race") or ""
    assert c["species"].lower() in race.lower(), ident
    assert c["background"].lower() in ident.get("background", "").lower(), ident

    for a in ABILS:
        assert s["abilities"][a]["score"] == c["abilities"][a]["score"], a
        assert s["abilities"][a]["mod"] == c["abilities"][a]["mod"], a

    combat = s["combat"]
    assert combat["hp"] == {"current": c["hp"]["max"], "max": c["hp"]["max"]}
    assert combat["ac"] == c["ac"]
    assert combat["initiative"] == c["initiative"]
    assert combat["hit_dice"] and combat["hit_dice"]["die"] == c["hit_dice"]

    for a in ABILS:
        assert s["saves"][a]["bonus"] == c["saves"][a]["bonus"], a
        assert s["saves"][a]["proficient"] == c["saves"][a]["proficient"], a

    skills = {sk["name"]: sk for sk in s["skills"]}
    assert set(skills) == set(c["skills"]), "all 18 skills"
    for name, sk in c["skills"].items():
        assert skills[name]["bonus"] == sk["bonus"], name
        assert skills[name]["proficient"] == sk["proficient"], name

    assert s["attacks"], "every package-A character has a weapon"
    assert [_norm(a["name"]) for a in s["attacks"]] == [_norm(a["name"]) for a in c["attacks"]]
    for got, want in zip(s["attacks"], c["attacks"]):
        assert got["bonus"] == want["bonus"], want["name"]

    items = [it for g in s["inventory"]["groups"] for it in g["items"]]
    for want in c["inventory"]:
        hits = [it for it in items if _norm(want["name"]) in _norm(it["name"])]
        assert hits, f"{want['name']} missing from parsed inventory {items}"
        assert any(it["qty"] == want["qty"] for it in hits), f"{want['name']} qty {want['qty']}: {hits}"
    want_coins = {k: v for k, v in c["currency"].items() if v}
    got_coins = {k: v for k, v in s["inventory"]["currency"].items() if v}
    assert got_coins == want_coins


@pytest.mark.parametrize("cls", MARTIAL)
def test_martial_sheet_roundtrips(rules, render, sheet_parse, cls):
    c, md, s = roundtrip(rules, render, sheet_parse, cls)
    _check_common(c, s, md)
    assert not s.get("slots"), "a non-caster has no slots"
    assert s.get("spellcasting") is None, "a non-caster sheet must not mention a save DC"


@pytest.mark.parametrize("cls", CASTERS)
def test_caster_sheet_roundtrips(rules, render, sheet_parse, cls):
    c, md, s = roundtrip(rules, render, sheet_parse, cls)
    _check_common(c, s, md)
    sc = c["spellcasting"]
    assert s["slots"] == [{"level": 1, "total": sc["slots"][0]["total"], "used": 0,
                           "label": s["slots"][0]["label"]}]
    got = s["spellcasting"]
    assert got, "spellcasting ability, DC and attack must be on the sheet"
    assert got["dc"] == sc["dc"]
    assert got["attack"] == sc["attack"]
    assert got["ability"] == sc["ability"]
    names = {_norm(n) for entry in s["spells"] for n in entry["names"]}
    for spell in list(sc["cantrips"]) + list(sc["prepared"]):
        assert _norm(spell) in names, f"{spell} not in parsed spells {sorted(names)}"


def test_gold_option_roundtrips_currency(rules, render, sheet_parse):
    c, md, s = roundtrip(rules, render, sheet_parse, "Wizard", gold=True)
    assert s["plain"] == []
    assert {k: v for k, v in s["inventory"]["currency"].items() if v} == {"gp": 105}


def test_no_template_placeholders_left(rules, render):
    md = render.render_md(built(rules, "Cleric"))
    for placeholder in ("<Name>", "<player>", "XX (+X)", "+X", "Xd[Y]", "<Class>", "<Race>"):
        assert placeholder not in md, placeholder
