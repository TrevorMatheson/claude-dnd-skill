"""S4: 2024 creation data from SRD 5.2.1.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S4.
Covers D18 (2024), AC5 (data part). The shape required here is the one S5's
rules engine (rules.py) builds from, so it is stricter than S4's "Done when".

Required file: skills/dnd/data/creation_2024.json (UTF-8 JSON object)

  {
    "ruleset": "2024",
    "source":  "... System Reference Document 5.2.1 ...",   # must name SRD 5.2.1
    "license": "CC-BY-4.0",
    "attribution": "<the CC-BY attribution sentence>",
    "classes":      {"<Name>": CLASS, ...},          # exactly the 12 SRD classes
    "species":      {"<Name>": SPECIES, ...},        # exactly the 9 SRD species
    "backgrounds":  {"<Name>": BACKGROUND, ...},     # Acolyte, Criminal, Sage, Soldier
    "origin_feats": {"<Name>": FEAT, ...},           # Alert, Magic Initiate, Savage Attacker, Skilled
    "spells":       {"<Name>": {"level": 0|1, "school": str, "text": str}, ...},
    "items":        {"<Name>": {"cost": "30 GP"?, "text": str?}, ...}   # cost or text, non-empty
  }

  Abilities everywhere are "STR" "DEX" "CON" "INT" "WIS" "CHA".
  Skills are the 18 standard names ("Animal Handling", "Sleight of Hand", ...).

  CLASS = {
    "hit_die": 6|8|10|12,
    "saves": [ABIL, ABIL],
    "skills": {"count": int, "options": [skill, ...]},   # Bard lists all 18
    "proficiencies": {"armor": [str], "weapons": [str], "tools": [str]},
    "weapon_mastery": int,                                # 0 when none
    "features": [{"name": str, "text": str,
                  "choice": {"count": int, "options": [str]} | {"count": int, "from": str}  # optional
                 }, ...],                                 # level-1 features only
    "spellcasting": null | {
        "ability": ABIL,
        "cantrips": int,          # cantrips known at level 1
        "prepared": int,          # spells prepared at level 1
        "slots": int,             # level-1 slots at character level 1 (Warlock: pact slots)
        "spellbook": int,         # Wizard only: spells in the level-1 spellbook
        "spell_list": {"cantrips": [spell name], "level1": [spell name]}
    },
    "equipment": EQUIPMENT
  }
  EQUIPMENT = {"options": [{"id": "A"|"B"|"C",
                            "items": [{"item": <key in items>, "qty": int, "note": str?}, ...],
                            "gp": int}, ...]}
     at least one option with items (a package) and exactly one with no items
     and gp > 0 (the gold). Fighter has A, B (packages) and C (gold).
  SPECIES = {"size": ["Medium"] | ["Small"] | ["Small", "Medium"], "speed": int,
             "traits": [{"name": str, "text": str}, ...],
             "lineage": null | {"name": str, "options": [{"name": str, "text": str}, ...]}}
  BACKGROUND = {"abilities": [ABIL, ABIL, ABIL],
                "feat": {"name": <key in origin_feats>, "spell_list": str?},
                "skills": [skill, skill], "tool": str, "equipment": EQUIPMENT}
                (two options: the package and 50 GP)
  FEAT = {"text": str, "choices": [{"id": str, "count": int,
                                    "options": [str]? , "from": str?}, ...]}
     Magic Initiate choices ids: "spell_list" (Cleric/Druid/Wizard),
     "cantrips" (count 2), "spell" (count 1), "ability" (INT/WIS/CHA).
     Skilled: one choice with count 3.

Loader: web/talecast_web/creation/data.py
  load(ruleset="2024") -> dict   parsed file; cached (same object each call);
                                 reads with encoding="utf-8" explicitly;
                                 an unknown ruleset raises ValueError.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

from conftest import REPO_ROOT, WEB_DIR

DATA_DIR = REPO_ROOT / "skills" / "dnd" / "data"
CREATION_FILE = DATA_DIR / "creation_2024.json"
SRD_FILE = DATA_DIR / "dnd5e_srd.json"
README = REPO_ROOT / "README.md"

ABILITIES = {"STR", "DEX", "CON", "INT", "WIS", "CHA"}
SKILLS = {
    "Acrobatics", "Animal Handling", "Arcana", "Athletics", "Deception",
    "History", "Insight", "Intimidation", "Investigation", "Medicine",
    "Nature", "Perception", "Performance", "Persuasion", "Religion",
    "Sleight of Hand", "Stealth", "Survival",
}
CLASSES = {
    "Barbarian", "Bard", "Cleric", "Druid", "Fighter", "Monk", "Paladin",
    "Ranger", "Rogue", "Sorcerer", "Warlock", "Wizard",
}
SPECIES = {
    "Dragonborn", "Dwarf", "Elf", "Gnome", "Goliath", "Halfling", "Human",
    "Orc", "Tiefling",
}
BACKGROUNDS = {"Acolyte", "Criminal", "Sage", "Soldier"}
ORIGIN_FEATS = {"Alert", "Magic Initiate", "Savage Attacker", "Skilled"}

# SRD 5.2.1 class tables (2024 PHB), level 1.
HIT_DIE = {
    "Barbarian": 12, "Fighter": 10, "Paladin": 10, "Ranger": 10,
    "Bard": 8, "Cleric": 8, "Druid": 8, "Monk": 8, "Rogue": 8, "Warlock": 8,
    "Sorcerer": 6, "Wizard": 6,
}
SAVES = {
    "Barbarian": {"STR", "CON"}, "Bard": {"DEX", "CHA"}, "Cleric": {"WIS", "CHA"},
    "Druid": {"INT", "WIS"}, "Fighter": {"STR", "CON"}, "Monk": {"STR", "DEX"},
    "Paladin": {"WIS", "CHA"}, "Ranger": {"STR", "DEX"}, "Rogue": {"DEX", "INT"},
    "Sorcerer": {"CON", "CHA"}, "Warlock": {"WIS", "CHA"}, "Wizard": {"INT", "WIS"},
}
SKILL_COUNT = {c: 2 for c in CLASSES} | {"Bard": 3, "Ranger": 3, "Rogue": 4}
WEAPON_MASTERY = {c: 0 for c in CLASSES} | {
    "Barbarian": 2, "Fighter": 3, "Paladin": 2, "Ranger": 2, "Rogue": 2,
}
# (ability, cantrips, prepared, level-1 slots)
CASTERS = {
    "Bard": ("CHA", 2, 4, 2),
    "Cleric": ("WIS", 3, 4, 2),
    "Druid": ("WIS", 2, 4, 2),
    "Paladin": ("CHA", 0, 2, 2),
    "Ranger": ("WIS", 0, 2, 2),
    "Sorcerer": ("CHA", 4, 2, 2),
    "Warlock": ("CHA", 2, 2, 1),
    "Wizard": ("INT", 3, 4, 2),
}
NON_CASTERS = CLASSES - set(CASTERS)
# The gold-only starting option for each class.
CLASS_GOLD = {
    "Barbarian": 75, "Bard": 90, "Cleric": 110, "Druid": 50, "Fighter": 155,
    "Monk": 50, "Paladin": 150, "Ranger": 150, "Rogue": 100, "Sorcerer": 50,
    "Warlock": 100, "Wizard": 55,
}
# A level-1 feature every class must list (spot check, not the full list).
SIGNATURE_FEATURES = {
    "Barbarian": {"Rage", "Unarmored Defense", "Weapon Mastery"},
    "Bard": {"Bardic Inspiration", "Spellcasting"},
    "Cleric": {"Divine Order", "Spellcasting"},
    "Druid": {"Druidic", "Primal Order", "Spellcasting"},
    "Fighter": {"Fighting Style", "Second Wind", "Weapon Mastery"},
    "Monk": {"Martial Arts", "Unarmored Defense"},
    "Paladin": {"Lay on Hands", "Spellcasting", "Weapon Mastery"},
    "Ranger": {"Favored Enemy", "Spellcasting", "Weapon Mastery"},
    "Rogue": {"Expertise", "Sneak Attack", "Thieves' Cant", "Weapon Mastery"},
    "Sorcerer": {"Innate Sorcery", "Spellcasting"},
    "Warlock": {"Eldritch Invocations", "Pact Magic"},
    "Wizard": {"Arcane Recovery", "Ritual Adept", "Spellcasting"},
}
# A spell each caster's list must hold.
SIGNATURE_SPELLS = {
    "Bard": ("Vicious Mockery", "Healing Word"),
    "Cleric": ("Sacred Flame", "Cure Wounds"),
    "Druid": ("Druidcraft", "Entangle"),
    "Paladin": (None, "Bless"),
    "Ranger": (None, "Hunter's Mark"),
    "Sorcerer": ("Fire Bolt", "Magic Missile"),
    "Warlock": ("Eldritch Blast", "Hex"),
    "Wizard": ("Fire Bolt", "Magic Missile"),
}
BACKGROUND_FACTS = {
    # abilities, feat, spell_list for Magic Initiate, skills, tool word
    "Acolyte": ({"INT", "WIS", "CHA"}, "Magic Initiate", "Cleric",
                {"Insight", "Religion"}, "calligrapher"),
    "Criminal": ({"DEX", "CON", "INT"}, "Alert", None,
                 {"Sleight of Hand", "Stealth"}, "thieves"),
    "Sage": ({"CON", "INT", "WIS"}, "Magic Initiate", "Wizard",
             {"Arcana", "History"}, "calligrapher"),
    "Soldier": ({"STR", "DEX", "CON"}, "Savage Attacker", None,
                {"Athletics", "Intimidation"}, "gaming"),
}


def _norm(name):
    return name.replace("’", "'").strip().lower()


@pytest.fixture(scope="module")
def data():
    if not CREATION_FILE.exists():
        pytest.fail(f"S4 not built: {CREATION_FILE.relative_to(REPO_ROOT)} is missing")
    with open(CREATION_FILE, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _options(equipment):
    assert isinstance(equipment, dict) and isinstance(equipment.get("options"), list), \
        "equipment must be {'options': [...]}"
    return equipment["options"]


def _packages(equipment):
    return [o for o in _options(equipment) if o.get("items")]


def _gold_only(equipment):
    return [o for o in _options(equipment) if not o.get("items")]


def _all_packages(data):
    for name, cls in data["classes"].items():
        for opt in _options(cls["equipment"]):
            yield f"class {name} option {opt.get('id')}", opt
    for name, bg in data["backgrounds"].items():
        for opt in _options(bg["equipment"]):
            yield f"background {name} option {opt.get('id')}", opt


# --- header and licence ------------------------------------------------------

def test_header_names_srd_521_and_cc_by(data):
    assert data.get("ruleset") == "2024"
    assert "5.2.1" in data.get("source", ""), "source must name SRD 5.2.1"
    assert data.get("license") == "CC-BY-4.0"
    assert data.get("attribution"), "a CC-BY attribution sentence is required"


def test_readme_has_srd_521_attribution():
    text = README.read_text(encoding="utf-8")
    lines = [
        ln for ln in text.splitlines()
        if "5.2.1" in ln and "Wizards of the Coast" in ln
        and ("CC-BY-4.0" in ln or "Creative Commons Attribution 4.0" in ln)
    ]
    assert lines, ("README.md needs one line naming SRD 5.2.1, Wizards of the Coast "
                   "and CC-BY-4.0 / Creative Commons Attribution 4.0")


# --- counts ------------------------------------------------------------------

def test_exactly_the_srd_classes(data):
    assert set(data["classes"]) == CLASSES


def test_exactly_the_srd_species(data):
    assert set(data["species"]) == SPECIES


def test_exactly_the_srd_backgrounds(data):
    assert set(data["backgrounds"]) == BACKGROUNDS


def test_exactly_the_srd_origin_feats(data):
    assert set(data["origin_feats"]) == ORIGIN_FEATS


# --- classes -----------------------------------------------------------------

@pytest.mark.parametrize("cls", sorted(CLASSES))
def test_class_core_numbers(data, cls):
    c = data["classes"][cls]
    assert c["hit_die"] in {6, 8, 10, 12}
    assert c["hit_die"] == HIT_DIE[cls]
    assert len(c["saves"]) == 2 and set(c["saves"]) <= ABILITIES
    assert set(c["saves"]) == SAVES[cls]
    assert c["weapon_mastery"] == WEAPON_MASTERY[cls]


@pytest.mark.parametrize("cls", sorted(CLASSES))
def test_class_skills_and_proficiencies(data, cls):
    c = data["classes"][cls]
    sk = c["skills"]
    assert sk["count"] == SKILL_COUNT[cls]
    assert set(sk["options"]) <= SKILLS, set(sk["options"]) - SKILLS
    assert len(set(sk["options"])) >= sk["count"]
    if cls == "Bard":
        assert set(sk["options"]) == SKILLS, "Bard picks any 3 skills"
    prof = c["proficiencies"]
    for key in ("armor", "weapons", "tools"):
        assert isinstance(prof.get(key), list), f"{cls} proficiencies.{key}"
    assert prof["weapons"], f"{cls} has weapon proficiencies"


@pytest.mark.parametrize("cls", sorted(CLASSES))
def test_class_level1_features(data, cls):
    feats = data["classes"][cls]["features"]
    assert feats, f"{cls} has level-1 features"
    for f in feats:
        assert f.get("name") and f.get("text"), f"{cls}: feature needs name and text: {f}"
        if "choice" in f:
            ch = f["choice"]
            assert isinstance(ch.get("count"), int) and ch["count"] >= 1
            assert ch.get("options") or ch.get("from"), f"{cls} {f['name']}: choice needs options or from"
    names = {_norm(f["name"]) for f in feats}
    missing = {n for n in SIGNATURE_FEATURES[cls] if _norm(n) not in names}
    assert not missing, f"{cls} is missing level-1 features {missing}"


def _feature(data, cls, name):
    for f in data["classes"][cls]["features"]:
        if _norm(f["name"]) == _norm(name):
            return f
    pytest.fail(f"{cls} has no feature {name}")


def test_level1_feature_choices(data):
    """Choices S5 must validate at level 1."""
    order = _feature(data, "Cleric", "Divine Order")["choice"]
    assert order["count"] == 1 and set(order["options"]) == {"Protector", "Thaumaturge"}
    order = _feature(data, "Druid", "Primal Order")["choice"]
    assert order["count"] == 1 and set(order["options"]) == {"Magician", "Warden"}
    style = _feature(data, "Fighter", "Fighting Style")["choice"]
    assert style["count"] == 1 and style.get("options")
    assert _feature(data, "Rogue", "Expertise")["choice"]["count"] == 2
    assert _feature(data, "Warlock", "Eldritch Invocations")["choice"]["count"] == 1


@pytest.mark.parametrize("cls", sorted(NON_CASTERS))
def test_non_casters_have_no_spellcasting_at_level1(data, cls):
    assert data["classes"][cls]["spellcasting"] is None


@pytest.mark.parametrize("cls", sorted(CASTERS))
def test_caster_level1_numbers(data, cls):
    sc = data["classes"][cls]["spellcasting"]
    assert sc, f"{cls} casts at level 1"
    ability, cantrips, prepared, slots = CASTERS[cls]
    assert sc["ability"] == ability
    assert sc["cantrips"] == cantrips
    assert sc["prepared"] == prepared
    assert sc["slots"] == slots
    if cls == "Wizard":
        assert sc["spellbook"] == 6
    lists = sc["spell_list"]
    assert len(lists["cantrips"]) >= sc["cantrips"]
    if cantrips == 0:
        assert lists["cantrips"] == []
    assert len(lists["level1"]) >= max(sc["prepared"], sc.get("spellbook", 0))
    cantrip, spell = SIGNATURE_SPELLS[cls]
    if cantrip:
        assert _norm(cantrip) in {_norm(s) for s in lists["cantrips"]}
    assert _norm(spell) in {_norm(s) for s in lists["level1"]}


def test_every_class_list_spell_is_in_the_spell_table_at_its_level(data):
    table = {_norm(k): v for k, v in data["spells"].items()}
    problems = []
    for cls, c in data["classes"].items():
        sc = c["spellcasting"]
        if not sc:
            continue
        for key, level in (("cantrips", 0), ("level1", 1)):
            for name in sc["spell_list"][key]:
                entry = table.get(_norm(name))
                if entry is None:
                    problems.append(f"{cls} {key}: {name} not in spells")
                elif entry.get("level") != level:
                    problems.append(f"{cls} {key}: {name} has level {entry.get('level')}")
    assert not problems, problems


def test_spell_table_entries_are_described(data):
    assert data["spells"]
    for name, s in data["spells"].items():
        assert s.get("level") in (0, 1), name
        assert s.get("school") and s.get("text"), name


# --- equipment ---------------------------------------------------------------

@pytest.mark.parametrize("cls", sorted(CLASSES))
def test_class_has_package_and_gold_options(data, cls):
    eq = data["classes"][cls]["equipment"]
    assert _packages(eq), f"{cls} needs an item package (option A)"
    gold = _gold_only(eq)
    assert len(gold) == 1, f"{cls} needs exactly one gold-only option"
    assert gold[0]["gp"] == CLASS_GOLD[cls]
    ids = [o.get("id") for o in _options(eq)]
    assert len(ids) == len(set(ids)) and all(ids)
    if cls == "Fighter":
        assert len(_packages(eq)) == 2, "Fighter has packages A and B, gold C"


@pytest.mark.parametrize("bg", sorted(BACKGROUNDS))
def test_background_has_package_and_50_gp(data, bg):
    eq = data["backgrounds"][bg]["equipment"]
    assert len(_packages(eq)) == 1
    gold = _gold_only(eq)
    assert len(gold) == 1 and gold[0]["gp"] == 50


def test_every_package_item_is_priced_or_described(data):
    items = data["items"]
    problems = []
    for where, opt in _all_packages(data):
        assert isinstance(opt.get("gp"), int) and opt["gp"] >= 0, f"{where}: gp"
        for entry in opt.get("items", []):
            name = entry.get("item")
            qty = entry.get("qty", 1)
            if not isinstance(qty, int) or qty < 1:
                problems.append(f"{where}: bad qty for {name}")
            if name not in items:
                problems.append(f"{where}: {name!r} not in items")
                continue
            it = items[name]
            if not (it.get("cost") or it.get("text")):
                problems.append(f"{where}: {name!r} has neither cost nor text")
    assert not problems, problems


# --- species -----------------------------------------------------------------

@pytest.mark.parametrize("sp", sorted(SPECIES))
def test_species_shape(data, sp):
    s = data["species"][sp]
    assert s["size"] and set(s["size"]) <= {"Small", "Medium"}
    assert isinstance(s["speed"], int) and s["speed"] >= 25
    assert s["traits"]
    for t in s["traits"]:
        assert t.get("name") and t.get("text"), f"{sp}: trait {t}"
    lin = s.get("lineage")
    if lin is not None:
        assert lin.get("name") and lin.get("options")
        for o in lin["options"]:
            assert o.get("name") and o.get("text"), f"{sp}: lineage option {o}"


def test_species_facts(data):
    sp = data["species"]
    assert set(sp["Human"]["size"]) == {"Small", "Medium"}
    assert set(sp["Tiefling"]["size"]) == {"Small", "Medium"}
    assert sp["Gnome"]["size"] == ["Small"]
    assert sp["Halfling"]["size"] == ["Small"]
    assert sp["Goliath"]["speed"] == 35
    for name in ("Dragonborn", "Dwarf", "Elf", "Gnome", "Halfling", "Human", "Orc", "Tiefling"):
        assert sp[name]["speed"] == 30, name

    def lineage_names(name):
        return " | ".join(_norm(o["name"]) for o in sp[name]["lineage"]["options"])

    assert len(sp["Elf"]["lineage"]["options"]) == 3
    for word in ("drow", "high", "wood"):
        assert word in lineage_names("Elf")
    assert len(sp["Gnome"]["lineage"]["options"]) == 2
    for word in ("forest", "rock"):
        assert word in lineage_names("Gnome")
    assert len(sp["Tiefling"]["lineage"]["options"]) == 3
    for word in ("abyssal", "chthonic", "infernal"):
        assert word in lineage_names("Tiefling")
    assert len(sp["Dragonborn"]["lineage"]["options"]) == 10
    assert len(sp["Goliath"]["lineage"]["options"]) == 6


# --- backgrounds and origin feats -------------------------------------------

@pytest.mark.parametrize("bg", sorted(BACKGROUNDS))
def test_background_facts(data, bg):
    b = data["backgrounds"][bg]
    abilities, feat, spell_list, skills, tool = BACKGROUND_FACTS[bg]
    assert len(b["abilities"]) == 3 and set(b["abilities"]) == abilities
    assert b["feat"]["name"] == feat
    assert b["feat"]["name"] in data["origin_feats"]
    if spell_list:
        assert b["feat"].get("spell_list") == spell_list
    assert set(b["skills"]) == skills
    assert tool in _norm(b["tool"])


def _choice(feat, cid):
    for ch in feat.get("choices", []):
        if ch.get("id") == cid:
            return ch
    pytest.fail(f"no choice {cid!r} in {feat}")


def test_origin_feats(data):
    feats = data["origin_feats"]
    for name, f in feats.items():
        assert f.get("text"), name
        assert isinstance(f.get("choices", []), list), name
    mi = feats["Magic Initiate"]
    assert set(_choice(mi, "spell_list")["options"]) == {"Cleric", "Druid", "Wizard"}
    assert _choice(mi, "cantrips")["count"] == 2
    assert _choice(mi, "spell")["count"] == 1
    assert set(_choice(mi, "ability")["options"]) == {"INT", "WIS", "CHA"}
    skilled = feats["Skilled"]["choices"]
    assert len(skilled) == 1 and skilled[0]["count"] == 3
    assert feats["Alert"].get("choices", []) == []
    assert feats["Savage Attacker"].get("choices", []) == []


def test_magic_initiate_lists_are_available(data):
    """Magic Initiate draws from the Cleric, Druid and Wizard class lists."""
    for cls in ("Cleric", "Druid", "Wizard"):
        sc = data["classes"][cls]["spellcasting"]
        assert len(sc["spell_list"]["cantrips"]) >= 2
        assert len(sc["spell_list"]["level1"]) >= 1


# --- loader ------------------------------------------------------------------

def _loader():
    try:
        from talecast_web.creation import data as mod
    except ImportError as exc:
        pytest.fail(f"S4 not built: talecast_web.creation.data cannot be imported ({exc})")
    return mod


def test_loader_returns_the_file_and_caches(data):
    mod = _loader()
    first = mod.load()
    assert first == data
    assert mod.load("2024") is first, "load() must be cached"


def test_loader_rejects_unknown_ruleset():
    mod = _loader()
    with pytest.raises(ValueError):
        mod.load("1999")


def test_loader_works_under_an_ascii_locale():
    """Mirror the CI ascii-locale job, and make any read without an explicit
    encoding fatal (EncodingWarning as error), so this bites on Windows too."""
    env = dict(os.environ)
    env.update({
        "PYTHONUTF8": "0",
        "PYTHONIOENCODING": "ascii",
        "PYTHONCOERCECLOCALE": "0",
        "LANG": "C",
        "LC_ALL": "C",
    })
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);\n"
        "from talecast_web.creation.data import load\n"
        "d = load()\n"
        "print(len(d['classes']), len(d['species']), len(d['backgrounds']), len(d['origin_feats']))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-X", "warn_default_encoding", "-W", "error::EncodingWarning",
         "-c", code, str(WEB_DIR)],
        capture_output=True, text=True, encoding="ascii", errors="replace",
        env=env, cwd=str(REPO_ROOT), timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["12", "9", "4", "4"]


# --- the existing 2014 dataset ----------------------------------------------

def test_existing_srd_dataset_unchanged():
    git = shutil.which("git")
    if not git:
        pytest.skip("not checked: git not on PATH")
    rel = SRD_FILE.relative_to(REPO_ROOT).as_posix()
    proc = subprocess.run(
        [git, "diff", "--quiet", "HEAD", "--", rel],
        cwd=str(REPO_ROOT), capture_output=True,
    )
    assert proc.returncode == 0, f"{rel} differs from HEAD; S4 must leave it as it is"
    tracked = subprocess.run(
        [git, "ls-files", "--error-unmatch", rel], cwd=str(REPO_ROOT), capture_output=True,
    )
    assert tracked.returncode == 0, f"{rel} is no longer tracked"
