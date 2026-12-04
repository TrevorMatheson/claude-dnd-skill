"""S5: the 2024 rules engine (web/talecast_web/creation/rules.py).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S5. Covers AC5 (unit), D15
(quick build defaults), D16 (level 1 only; standard array, point buy, 4d6).

CONTRACT these tests assume (the builder follows it)
====================================================

Module: talecast_web.creation.rules

  options(ruleset, draft)   -> {field: {"values": [...], "pick": int}}
  validate(ruleset, draft)  -> [error, ...]   ([] when valid; never raises on a
                                               bad draft; reports every error,
                                               not only the first)
  build(ruleset, draft)     -> character dict (raises InvalidDraft when
                                               validate() is non-empty)
  defaults(ruleset, cls, species, background) -> a complete draft (name "")
  roll_4d6()                -> [6 ints], each the sum of the highest 3 of
                               4 dice, every die = secrets.randbelow(6) + 1
  class InvalidDraft(ValueError): .errors is the validate() list
  An unknown ruleset raises ValueError in all four functions.

DRAFT (plain JSON; every options() field is a top-level key)
  "name":            str (required, non-empty)
  "class", "species", "background": data keys
  "lineage":         species lineage option name (Dragonborn, Elf, Gnome,
                     Goliath, Tiefling) — absent/None for the others
  "size":            "Small" | "Medium" when the species offers both
  "ability_method":  "standard" | "point_buy" | "roll"
  "scores":          {"STR": int, ... all six}   BASE scores, before the
                     background increase
  "rolled":          [6 ints, 3..18]  the server's 4d6 roll; only meaningful
                     with method "roll". The server writes it (roll_4d6());
                     tests seed it by setting the key directly.
  "increase":        {"STR": 2, "CON": 1} or {"A":1,"B":1,"C":1} — the
                     background's +2/+1 or +1/+1/+1, keys among its three
  "skills":          [class skill picks]
  "cantrips", "spells": [names]   (casters; "spells" = prepared level-1)
  "spellbook":       [names]      (Wizard: 6 level-1 spells; prepared spells
                                   must come from it)
  "class_equipment", "background_equipment": option id ("A", "B", "C")
  "tools":           class tool_choice picks (Bard, Monk)
  "background_tool": background tool_choice pick (Soldier)
  "languages":       [2 standard languages]
  "weapon_masteries": [names] (classes with weapon_mastery > 0)
  "feature:<Class feature name>": a class feature's choice, e.g.
                     "feature:Fighting Style", "feature:Divine Order",
                     "feature:Primal Order", "feature:Eldritch Invocations",
                     "feature:Expertise", "feature:Thieves' Cant"
  "trait:<Species trait name>": e.g. "trait:Keen Senses", "trait:Skillful",
                     "trait:Versatile"
  "feat:<choice id>": the background origin feat's choices, e.g.
                     "feat:spell_list", "feat:cantrips", "feat:spell",
                     "feat:ability", "feat:proficiencies"
  "versatile:<choice id>": the choices of the origin feat Human's Versatile
                     picked (same ids as "feat:")
  A field whose "pick" is 1 holds a scalar; pick > 1 holds a list of exactly
  "pick" values. "scores" and "increase" hold dicts (see above).

OPTIONS: {field: {"values": [allowed values], "pick": int}}
  Fields that don't apply to the draft are absent (no "cantrips" for a
  Fighter, no "lineage" for a Human, no "size" for a one-size species).
  "class"/"species"/"background": the data keys.
  "ability_method": ["standard", "point_buy", "roll"].
  "scores": values = the allowed score values for one ability under the
     draft's method (standard: the array; point_buy: 8..15; roll: the stored
     roll), pick 6.  "increase": values = the background's three abilities.
  "skills": the class list, pick = class count.  "cantrips"/"spells": the
     class lists, pick = cantrips (+1 for Thaumaturge / Magician) / prepared.
  Every value defaults() puts in a draft is in its field's values (S8's chip
  filter relies on this).

ERROR: {"field": <draft key>, "code": <code>, "message": <human sentence>}
  codes: required, not_allowed, wrong_count, not_in_array, point_buy_over,
         point_buy_range, no_roll, bad_roll, not_rolled, bad_increase, over_20

CHARACTER (build output; render_md's input)
  name, class, species, lineage, background, level (1), size, speed,
  proficiency_bonus (2),
  abilities: {"STR": {"score", "mod"}, ...}         final scores
  hp: {"max", "current"}  ac: int  ac_note: str  initiative: int
  hit_dice: "1d<die>"
  saves:  {"STR": {"bonus", "proficient"}, ...}
  skills: {"<all 18>": {"ability", "bonus", "proficient", "expertise"}}
  attacks: [{"name", "bonus", "damage", "type", "notes"}]
  spellcasting: None | {"ability", "dc", "attack",
                        "slots": [{"level": 1, "total": n}],
                        "cantrips": [...], "prepared": [...],
                        "spellbook": [...] (Wizard), "always_prepared": [...]}
     Only class spellcasting; feat/species spells go in features or a
     separate key, they never make a non-caster's spellcasting non-None.
  features: [{"source", "name", "text"}]
  inventory: [{"name", "qty"}]     currency: {"gp": n, ...}

defaults(): picks class equipment "A" and background equipment "A", the
first listed option for single feature choices, the standard array
(method "standard"), and a valid increase. Everything else is free as long
as validate() passes.
"""
import importlib
import itertools

import pytest

RULESET = "2024"
ABILS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
CLASSES = ("Barbarian", "Bard", "Cleric", "Druid", "Fighter", "Monk", "Paladin",
           "Ranger", "Rogue", "Sorcerer", "Warlock", "Wizard")
SPECIES = ("Dragonborn", "Dwarf", "Elf", "Gnome", "Goliath", "Halfling", "Human",
           "Orc", "Tiefling")
BACKGROUNDS = ("Acolyte", "Criminal", "Sage", "Soldier")
STANDARD = [15, 14, 13, 12, 10, 8]
POINT_BUY = [15, 15, 13, 10, 10, 8]          # 9 + 9 + 5 + 2 + 2 + 0 = 27
ROLLED = [11, 17, 6, 14, 9, 12]              # stored order (not sorted)
ROLLED_DESC = [17, 14, 12, 11, 9, 6]


@pytest.fixture(scope="module")
def rules():
    try:
        return importlib.import_module("talecast_web.creation.rules")
    except ImportError as e:
        pytest.fail(f"S5 not built: talecast_web.creation.rules can't be imported ({e})")


@pytest.fixture(scope="module")
def data():
    from talecast_web.creation import data as d
    return d.load(RULESET)


# ── the hand-worked cases ───────────────────────────────────────────────────
# Each class: species, background, ability priority (highest score first),
# background increase, and for each method the expected (HP max, AC, DC).
# Worked by hand:
#   HP = hit die + CON mod (+1 Dwarven Toughness)
#   AC = armour from equipment option A (Fighter style fixed to Defense)
#   DC = 8 + 2 + casting mod; None for non-casters.
CASES = {
    #             species      background  priority                          increase
    "Barbarian": ("Orc", "Soldier", ("STR", "CON", "DEX", "WIS", "CHA", "INT"), {"STR": 2, "CON": 1},
                  # 10 + DEX + CON (Unarmored Defense)
                  {"standard": (14, 13, None), "point_buy": (15, 14, None), "roll": (14, 13, None)}),
    "Bard": ("Halfling", "Acolyte", ("CHA", "DEX", "CON", "WIS", "INT", "STR"), {"CHA": 2, "WIS": 1},
             # Leather 11 + DEX
             {"standard": (9, 13, 13), "point_buy": (9, 13, 13), "roll": (9, 13, 14)}),
    "Cleric": ("Dwarf", "Acolyte", ("WIS", "CON", "STR", "DEX", "CHA", "INT"), {"WIS": 2, "CHA": 1},
               # Chain Shirt 13 + DEX (max 2) + Shield 2; Dwarven Toughness +1 HP
               {"standard": (11, 16, 13), "point_buy": (11, 15, 13), "roll": (11, 15, 14)}),
    "Druid": ("Elf", "Sage", ("WIS", "CON", "DEX", "INT", "STR", "CHA"), {"CON": 1, "INT": 1, "WIS": 1},
              # Leather 11 + DEX + Shield 2
              {"standard": (10, 14, 13), "point_buy": (11, 14, 13), "roll": (10, 14, 14)}),
    "Fighter": ("Human", "Soldier", ("STR", "CON", "DEX", "WIS", "INT", "CHA"), {"STR": 2, "CON": 1},
                # Chain Mail 16 (no DEX) + Defense 1
                {"standard": (12, 17, None), "point_buy": (13, 17, None), "roll": (12, 17, None)}),
    "Monk": ("Gnome", "Criminal", ("DEX", "WIS", "CON", "STR", "INT", "CHA"), {"DEX": 2, "CON": 1},
             # 10 + DEX + WIS (Unarmored Defense)
             {"standard": (10, 15, None), "point_buy": (10, 15, None), "roll": (9, 16, None)}),
    "Paladin": ("Dragonborn", "Soldier", ("STR", "CHA", "CON", "WIS", "DEX", "INT"), {"STR": 2, "CON": 1},
                # Chain Mail 16 + Shield 2
                {"standard": (12, 18, 12), "point_buy": (12, 18, 12), "roll": (11, 18, 12)}),
    "Ranger": ("Elf", "Criminal", ("DEX", "WIS", "CON", "STR", "INT", "CHA"), {"DEX": 1, "CON": 1, "INT": 1},
               # Studded Leather 12 + DEX
               {"standard": (12, 15, 12), "point_buy": (12, 15, 12), "roll": (11, 16, 12)}),
    "Rogue": ("Halfling", "Criminal", ("DEX", "CON", "WIS", "INT", "CHA", "STR"), {"DEX": 2, "INT": 1},
              # Leather 11 + DEX
              {"standard": (10, 14, None), "point_buy": (10, 14, None), "roll": (10, 15, None)}),
    "Sorcerer": ("Tiefling", "Acolyte", ("CHA", "CON", "DEX", "WIS", "INT", "STR"), {"CHA": 2, "INT": 1},
                 # no armour: 10 + DEX
                 {"standard": (8, 11, 13), "point_buy": (8, 11, 13), "roll": (8, 11, 14)}),
    "Warlock": ("Human", "Sage", ("CHA", "CON", "DEX", "WIS", "INT", "STR"), {"CON": 2, "WIS": 1},
                # Leather 11 + DEX
                {"standard": (11, 12, 12), "point_buy": (11, 12, 12), "roll": (11, 12, 13)}),
    "Wizard": ("Gnome", "Sage", ("INT", "CON", "DEX", "WIS", "CHA", "STR"), {"INT": 2, "CON": 1},
               # no armour: 10 + DEX
               {"standard": (8, 11, 13), "point_buy": (9, 11, 13), "roll": (8, 11, 14)}),
}
METHODS = ("standard", "point_buy", "roll")
SLOTS = {"Bard": 2, "Cleric": 2, "Druid": 2, "Paladin": 2, "Ranger": 2,
         "Sorcerer": 2, "Warlock": 1, "Wizard": 2}


def quick(rules, cls, method="standard", name="Test Hero"):
    """defaults() for the class's case, with the abilities fixed by the test."""
    species, bg, prio, inc, _ = CASES[cls]
    draft = rules.defaults(RULESET, cls, species, bg)
    draft["name"] = name
    values = {"standard": STANDARD, "point_buy": POINT_BUY, "roll": ROLLED_DESC}[method]
    draft["ability_method"] = method
    draft["scores"] = dict(zip(prio, values))
    if method == "roll":
        draft["rolled"] = list(ROLLED)
    else:
        draft.pop("rolled", None)
    draft["increase"] = dict(inc)
    draft["class_equipment"] = "A"
    draft["background_equipment"] = "A"
    if cls == "Fighter":
        draft["feature:Fighting Style"] = "Defense"
    return draft


def codes(errors, field=None):
    out = set()
    for e in errors:
        assert isinstance(e, dict) and {"field", "code", "message"} <= set(e), \
            f"an error must be {{field, code, message}}: {e!r}"
        assert e["message"], f"error {e!r} has no message"
        if field is None or e["field"] == field:
            out.add(e["code"])
    return out


# ── quick build per class and method ────────────────────────────────────────

@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("cls", CLASSES)
def test_quick_build_is_valid_and_matches_hand_worked_values(rules, cls, method):
    draft = quick(rules, cls, method)
    errors = rules.validate(RULESET, draft)
    assert errors == [], f"{cls} {method}: {errors}"
    c = rules.build(RULESET, draft)
    hp, ac, dc = CASES[cls][4][method]
    assert c["level"] == 1 and c["proficiency_bonus"] == 2
    assert c["hp"]["max"] == hp, f"{cls} {method} HP"
    assert c["hp"]["current"] == hp
    assert c["ac"] == ac, f"{cls} {method} AC ({c.get('ac_note')})"
    if dc is None:
        assert c["spellcasting"] is None, f"{cls} is not a caster at level 1"
    else:
        sc = c["spellcasting"]
        assert sc["dc"] == dc, f"{cls} {method} spell save DC"
        assert sc["attack"] == dc - 8, "spell attack = prof + mod"
        assert sc["ability"] == rules_data_ability(cls)
        assert sc["slots"] == [{"level": 1, "total": SLOTS[cls]}]


def rules_data_ability(cls):
    from talecast_web.creation import data as d
    return d.load(RULESET)["classes"][cls]["spellcasting"]["ability"]


@pytest.mark.parametrize("cls", CLASSES)
def test_final_scores_include_the_background_increase(rules, cls):
    _, _, prio, inc, _ = CASES[cls]
    c = rules.build(RULESET, quick(rules, cls, "roll"))
    base = dict(zip(prio, ROLLED_DESC))
    for a in ABILS:
        want = base[a] + inc.get(a, 0)
        assert c["abilities"][a]["score"] == want, f"{cls} {a}"
        assert c["abilities"][a]["mod"] == (want - 10) // 2


def test_hand_worked_fighter_details(rules):
    """Fighter, Human, Soldier, standard array: STR 17 DEX 13 CON 15."""
    c = rules.build(RULESET, quick(rules, "Fighter"))
    assert c["hit_dice"] == "1d10"
    assert c["saves"]["STR"] == {"bonus": 5, "proficient": True}
    assert c["saves"]["CON"] == {"bonus": 4, "proficient": True}
    assert c["saves"]["DEX"] == {"bonus": 1, "proficient": False}
    # Soldier gives Athletics: STR +3 + prof 2.
    assert c["skills"]["Athletics"]["proficient"] is True
    assert c["skills"]["Athletics"]["bonus"] == 5
    assert len(c["skills"]) == 18
    great = [a for a in c["attacks"] if a["name"] == "Greatsword"]
    assert great, f"Greatsword is in package A: {c['attacks']}"
    assert great[0]["bonus"] == 5
    assert great[0]["damage"].replace(" ", "") == "2d6+3"
    # Package A (4 gp) + Soldier package A (14 gp).
    assert {k: v for k, v in c["currency"].items() if v} == {"gp": 18}
    names = {i["name"]: i["qty"] for i in c["inventory"]}
    assert names.get("Chain Mail") == 1 and names.get("Javelin") == 8
    assert names.get("Healer's Kit") == 1, "background package items are in the inventory"


def test_gold_options_give_gold_and_no_package(rules):
    draft = quick(rules, "Fighter")
    draft["class_equipment"] = "C"
    draft["background_equipment"] = "B"
    assert rules.validate(RULESET, draft) == []
    c = rules.build(RULESET, draft)
    assert {k: v for k, v in c["currency"].items() if v} == {"gp": 205}
    names = {i["name"] for i in c["inventory"]}
    assert "Chain Mail" not in names and "Healer's Kit" not in names
    # No armour: 10 + DEX 1, Defense needs armour.
    assert c["ac"] == 11


def test_rogue_expertise_doubles_proficiency(rules):
    draft = quick(rules, "Rogue")
    c = rules.build(RULESET, draft)
    picks = draft["feature:Expertise"]
    assert isinstance(picks, list) and len(picks) == 2
    for s in picks:
        sk = c["skills"][s]
        assert sk["proficient"] and sk["expertise"]
        mod = c["abilities"][sk["ability"]]["mod"]
        assert sk["bonus"] == mod + 4, s


def test_build_does_not_change_the_draft(rules):
    import copy
    draft = quick(rules, "Wizard", "roll")
    before = copy.deepcopy(draft)
    rules.build(RULESET, draft)
    assert draft == before


def test_build_refuses_an_invalid_draft(rules):
    draft = quick(rules, "Wizard")
    draft["cantrips"] = ["Sacred Flame"] + list(draft["cantrips"][1:])
    with pytest.raises(rules.InvalidDraft) as exc:
        rules.build(RULESET, draft)
    assert isinstance(exc.value, ValueError)
    assert "not_allowed" in codes(exc.value.errors, "cantrips")


@pytest.mark.parametrize("cls,species,bg", list(itertools.product(CLASSES, SPECIES, BACKGROUNDS)))
def test_defaults_alone_are_valid_for_every_combination(rules, cls, species, bg):
    draft = rules.defaults(RULESET, cls, species, bg)
    assert draft["class"] == cls and draft["species"] == species and draft["background"] == bg
    assert draft["ability_method"] == "standard"
    assert sorted(draft["scores"].values(), reverse=True) == STANDARD
    assert draft["class_equipment"] == "A" and draft["background_equipment"] == "A"
    draft["name"] = "Quick"
    assert rules.validate(RULESET, draft) == [], f"{cls}/{species}/{bg}"
    rules.build(RULESET, draft)


def test_unknown_ruleset_raises(rules):
    with pytest.raises(ValueError):
        rules.defaults("1999", "Fighter", "Human", "Soldier")
    with pytest.raises(ValueError):
        rules.validate("1999", {})
    with pytest.raises(ValueError):
        rules.options("1999", {})


def test_validate_never_raises_on_an_empty_draft(rules):
    errors = rules.validate(RULESET, {})
    assert errors, "an empty draft is invalid"
    c = codes(errors)
    assert "required" in c
    assert {"class", "species", "background", "name"} <= {e["field"] for e in errors}


# ── 4d6 on the server ───────────────────────────────────────────────────────

def test_roll_4d6_drops_the_lowest_die_using_secrets(rules, monkeypatch):
    # randbelow(6) + 1 gives the die. Six scores x four dice.
    dice = [6, 6, 6, 1,  5, 4, 3, 2,  1, 1, 1, 1,  6, 5, 1, 4,  2, 2, 3, 6,  3, 3, 3, 3]
    seq2 = iter(d - 1 for d in dice)

    def randbelow(n):
        assert n == 6, f"a d6 is randbelow(6), got randbelow({n})"
        return next(seq2)

    monkeypatch.setattr(rules.secrets, "randbelow", randbelow)
    assert rules.roll_4d6() == [18, 12, 3, 15, 11, 9]


def test_real_rolls_are_in_range(rules):
    for _ in range(50):
        r = rules.roll_4d6()
        assert len(r) == 6 and all(isinstance(v, int) and 3 <= v <= 18 for v in r)


# ── refusals, each with a named error ───────────────────────────────────────

def test_standard_array_score_not_in_array(rules):
    draft = quick(rules, "Fighter")
    draft["scores"]["STR"] = 16
    assert "not_in_array" in codes(rules.validate(RULESET, draft), "scores")


def test_standard_array_must_be_a_permutation(rules):
    draft = quick(rules, "Fighter")
    draft["scores"] = dict(zip(ABILS, [15, 15, 13, 12, 10, 8]))
    assert "not_in_array" in codes(rules.validate(RULESET, draft), "scores")


def test_point_buy_over_27(rules):
    draft = quick(rules, "Fighter", "point_buy")
    draft["scores"] = dict(zip(ABILS, [15, 15, 15, 15, 8, 8]))   # 36 points
    assert "point_buy_over" in codes(rules.validate(RULESET, draft), "scores")


@pytest.mark.parametrize("bad", [16, 7, 3, 18])
def test_point_buy_score_outside_8_to_15(rules, bad):
    draft = quick(rules, "Fighter", "point_buy")
    draft["scores"] = dict(zip(ABILS, [bad, 8, 8, 8, 8, 8]))
    assert "point_buy_range" in codes(rules.validate(RULESET, draft), "scores")


def test_point_buy_under_27_is_allowed(rules):
    draft = quick(rules, "Fighter", "point_buy")
    draft["scores"] = dict(zip(ABILS, [8, 8, 8, 8, 8, 8]))
    assert rules.validate(RULESET, draft) == []


def test_point_buy_exactly_27_is_allowed(rules):
    draft = quick(rules, "Fighter", "point_buy")
    draft["scores"] = dict(zip(ABILS, [15, 15, 15, 8, 8, 8]))
    assert rules.validate(RULESET, draft) == []


def test_roll_assignment_not_the_stored_roll(rules):
    draft = quick(rules, "Fighter", "roll")
    draft["scores"]["STR"] = 18          # 17 was rolled, 18 was not
    assert "not_rolled" in codes(rules.validate(RULESET, draft), "scores")


def test_roll_assignment_reusing_a_value_is_not_the_stored_roll(rules):
    draft = quick(rules, "Fighter", "roll")
    draft["scores"] = dict(zip(ABILS, [17, 17, 12, 11, 9, 6]))
    assert "not_rolled" in codes(rules.validate(RULESET, draft), "scores")


def test_roll_method_without_a_stored_roll(rules):
    draft = quick(rules, "Fighter", "roll")
    del draft["rolled"]
    assert "no_roll" in codes(rules.validate(RULESET, draft), "rolled")


@pytest.mark.parametrize("rolled", [[19, 14, 12, 11, 9, 6], [2, 14, 12, 11, 9, 6],
                                    [17, 14, 12, 11, 9], "17,14,12,11,9,6"])
def test_impossible_stored_roll(rules, rolled):
    draft = quick(rules, "Fighter", "roll")
    draft["rolled"] = rolled
    assert "bad_roll" in codes(rules.validate(RULESET, draft), "rolled")


def test_score_of_20_after_increase_is_allowed(rules):
    draft = quick(rules, "Fighter", "roll")
    draft["rolled"] = [18, 14, 12, 11, 9, 6]
    draft["scores"] = dict(zip(CASES["Fighter"][2], [18, 14, 12, 11, 9, 6]))
    assert rules.validate(RULESET, draft) == []
    assert rules.build(RULESET, draft)["abilities"]["STR"]["score"] == 20


def test_final_score_over_20_is_refused(rules):
    # Only an impossible roll can get there; both problems are reported.
    draft = quick(rules, "Fighter", "roll")
    draft["rolled"] = [19, 14, 12, 11, 9, 6]
    draft["scores"] = dict(zip(CASES["Fighter"][2], [19, 14, 12, 11, 9, 6]))
    errors = rules.validate(RULESET, draft)
    assert "bad_roll" in codes(errors, "rolled")
    assert "over_20" in codes(errors)
    with pytest.raises(rules.InvalidDraft):
        rules.build(RULESET, draft)


def test_cantrip_not_on_the_class_list(rules):
    draft = quick(rules, "Wizard")
    draft["cantrips"] = ["Sacred Flame"] + list(draft["cantrips"][1:])
    assert "not_allowed" in codes(rules.validate(RULESET, draft), "cantrips")


def test_too_many_cantrips(rules, data):
    draft = quick(rules, "Wizard")
    extra = [s for s in data["classes"]["Wizard"]["spellcasting"]["spell_list"]["cantrips"]
             if s not in draft["cantrips"]][0]
    draft["cantrips"] = list(draft["cantrips"]) + [extra]
    assert "wrong_count" in codes(rules.validate(RULESET, draft), "cantrips")


def test_too_many_spells(rules, data):
    draft = quick(rules, "Cleric")
    extra = [s for s in data["classes"]["Cleric"]["spellcasting"]["spell_list"]["level1"]
             if s not in draft["spells"]][0]
    draft["spells"] = list(draft["spells"]) + [extra]
    assert "wrong_count" in codes(rules.validate(RULESET, draft), "spells")


def test_level1_spell_not_on_the_class_list(rules):
    draft = quick(rules, "Cleric")
    draft["spells"] = ["Magic Missile"] + list(draft["spells"][1:])
    assert "not_allowed" in codes(rules.validate(RULESET, draft), "spells")


def test_duplicate_spell_is_refused(rules):
    draft = quick(rules, "Cleric")
    draft["spells"] = [draft["spells"][0]] * len(draft["spells"])
    errs = codes(rules.validate(RULESET, draft), "spells")
    assert errs & {"wrong_count", "not_allowed"}, errs


def test_wizard_prepares_from_its_spellbook(rules, data):
    draft = quick(rules, "Wizard")
    assert len(draft["spellbook"]) == 6
    outside = [s for s in data["classes"]["Wizard"]["spellcasting"]["spell_list"]["level1"]
               if s not in draft["spellbook"]][0]
    draft["spells"] = [outside] + list(draft["spells"][1:])
    assert "not_allowed" in codes(rules.validate(RULESET, draft), "spells")


def test_cleric_thaumaturge_gets_an_extra_cantrip(rules, data):
    draft = quick(rules, "Cleric")
    lst = data["classes"]["Cleric"]["spellcasting"]["spell_list"]["cantrips"]
    draft["feature:Divine Order"] = "Thaumaturge"
    draft["cantrips"] = lst[:4]
    assert rules.validate(RULESET, draft) == []
    draft["feature:Divine Order"] = "Protector"
    assert "wrong_count" in codes(rules.validate(RULESET, draft), "cantrips")


def test_skill_not_offered_by_the_class(rules):
    draft = quick(rules, "Fighter")
    draft["skills"] = ["Arcana", draft["skills"][1]]
    assert "not_allowed" in codes(rules.validate(RULESET, draft), "skills")


def test_too_many_skills(rules):
    draft = quick(rules, "Fighter")
    draft["skills"] = ["Acrobatics", "History", "Insight"]
    assert "wrong_count" in codes(rules.validate(RULESET, draft), "skills")


@pytest.mark.parametrize("inc", [
    {"INT": 2, "STR": 1},                 # INT isn't a Soldier ability
    {"STR": 2, "WIS": 1},
    {"STR": 2, "DEX": 2},                 # not +2/+1
    {"STR": 3},
    {"STR": 2},                           # +1 missing
    {"STR": 1, "DEX": 1},                 # third +1 missing
    {"STR": 2, "DEX": 1, "CON": 1},       # too much
    {"STR": -1, "DEX": 2, "CON": 1},
])
def test_background_increase_outside_its_three_or_pattern(rules, inc):
    draft = quick(rules, "Fighter")       # Soldier: STR, DEX, CON
    draft["increase"] = inc
    assert "bad_increase" in codes(rules.validate(RULESET, draft), "increase")


def test_background_increase_one_one_one_is_allowed(rules):
    draft = quick(rules, "Fighter")
    draft["increase"] = {"STR": 1, "DEX": 1, "CON": 1}
    assert rules.validate(RULESET, draft) == []


@pytest.mark.parametrize("field,value", [
    ("class", "Artificer"), ("species", "Warforged"), ("background", "Noble"),
    ("class_equipment", "D"), ("feature:Fighting Style", "Blind Fighting"),
    ("ability_method", "dice_of_destiny"),
])
def test_unknown_values_are_not_allowed(rules, field, value):
    draft = quick(rules, "Fighter")
    draft[field] = value
    assert "not_allowed" in codes(rules.validate(RULESET, draft), field)


def test_name_is_required(rules):
    draft = quick(rules, "Fighter", name="  ")
    assert "required" in codes(rules.validate(RULESET, draft), "name")


# ── options(): the allowed values per field (S8's chip filter) ──────────────

def test_options_with_an_empty_draft(rules):
    o = rules.options(RULESET, {})
    assert set(o["class"]["values"]) == set(CLASSES) and o["class"]["pick"] == 1
    assert set(o["species"]["values"]) == set(SPECIES)
    assert set(o["background"]["values"]) == set(BACKGROUNDS)
    assert set(o["ability_method"]["values"]) == {"standard", "point_buy", "roll"}


def test_options_follow_the_draft(rules, data):
    o = rules.options(RULESET, quick(rules, "Fighter"))
    assert set(o["skills"]["values"]) == set(data["classes"]["Fighter"]["skills"]["options"])
    assert o["skills"]["pick"] == 2
    assert set(o["feature:Fighting Style"]["values"]) == {
        "Archery", "Defense", "Great Weapon Fighting", "Two-Weapon Fighting"}
    assert o["feature:Fighting Style"]["pick"] == 1
    assert set(o["class_equipment"]["values"]) == {"A", "B", "C"}
    assert set(o["background_equipment"]["values"]) == {"A", "B"}
    assert o["weapon_masteries"]["pick"] == 3
    assert set(o["increase"]["values"]) == {"STR", "DEX", "CON"}
    assert set(o["scores"]["values"]) == set(STANDARD)
    assert "cantrips" not in o and "spells" not in o and "spellbook" not in o
    assert "lineage" not in o, "Human has no lineage"
    assert set(o["size"]["values"]) == {"Small", "Medium"}


def test_options_for_a_caster(rules, data):
    sc = data["classes"]["Wizard"]["spellcasting"]
    o = rules.options(RULESET, quick(rules, "Wizard"))
    assert set(o["cantrips"]["values"]) == set(sc["spell_list"]["cantrips"])
    assert o["cantrips"]["pick"] == 3
    assert o["spells"]["pick"] == 4
    assert set(o["spellbook"]["values"]) == set(sc["spell_list"]["level1"])
    assert o["spellbook"]["pick"] == 6
    assert set(o["lineage"]["values"]) == {"Forest Gnome", "Rock Gnome"}
    assert "size" not in o, "Gnome is Small only"


def test_options_score_values_follow_the_method(rules):
    draft = quick(rules, "Fighter", "point_buy")
    assert set(rules.options(RULESET, draft)["scores"]["values"]) == set(range(8, 16))
    draft = quick(rules, "Fighter", "roll")
    assert sorted(rules.options(RULESET, draft)["scores"]["values"]) == sorted(ROLLED)


def test_options_cantrip_count_follows_divine_order(rules):
    draft = quick(rules, "Cleric")
    draft["feature:Divine Order"] = "Thaumaturge"
    assert rules.options(RULESET, draft)["cantrips"]["pick"] == 4
    draft["feature:Divine Order"] = "Protector"
    assert rules.options(RULESET, draft)["cantrips"]["pick"] == 3


def test_options_species_choices(rules):
    draft = quick(rules, "Druid")            # Elf
    o = rules.options(RULESET, draft)
    assert set(o["lineage"]["values"]) == {"Drow", "High Elf", "Wood Elf"}
    assert set(o["trait:Keen Senses"]["values"]) == {"Insight", "Perception", "Survival"}


@pytest.mark.parametrize("cls", CLASSES)
def test_every_default_value_is_in_options(rules, cls):
    species, bg, *_ = CASES[cls]
    draft = rules.defaults(RULESET, cls, species, bg)
    opts = rules.options(RULESET, draft)
    assert opts, "options() returned nothing"
    for field, spec in opts.items():
        assert set(spec) >= {"values", "pick"}, f"{field}: {spec!r}"
        if field in ("scores", "increase"):
            assert set(draft[field]) <= set(ABILS)
            if field == "scores":
                assert all(v in spec["values"] for v in draft[field].values())
            else:
                assert set(draft[field]) <= set(spec["values"])
            continue
        if field not in draft:
            continue
        v = draft[field]
        vals = v if isinstance(v, list) else [v]
        if spec["pick"] > 1:
            assert isinstance(v, list) and len(v) == spec["pick"], f"{cls} {field}: {v!r}"
        for x in vals:
            assert x in spec["values"], f"{cls} {field}: default {x!r} not in options"
