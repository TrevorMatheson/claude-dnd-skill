"""The 2024 level-1 rules engine (plan S5; spec D15, D16).

A *draft* is the player's choices as plain JSON. Every function here reads
the rules from the creation data file (creation/data.py), so the code only
knows how the pieces fit together, not what the classes and species are.

    options(ruleset, draft)   the allowed values per field, for this draft
    validate(ruleset, draft)  every problem with the draft, [] when valid
    build(ruleset, draft)     the finished level-1 character (InvalidDraft
                              when validate() finds anything)
    defaults(ruleset, cls, species, background)   a complete quick-build draft
    roll_4d6()                six 4d6-drop-lowest scores, rolled here with
                              `secrets` so the browser never rolls

The draft keys, the options() shape, the error codes and the character shape
are spelled out in web/tests/test_rules_2024.py.
"""
import copy
import re
import secrets

from . import data as creation_data

ABILS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
ABIL_NAMES = {"STR": "Strength", "DEX": "Dexterity", "CON": "Constitution",
              "INT": "Intelligence", "WIS": "Wisdom", "CHA": "Charisma"}
SKILLS = {
    "Acrobatics": "DEX", "Animal Handling": "WIS", "Arcana": "INT", "Athletics": "STR",
    "Deception": "CHA", "History": "INT", "Insight": "WIS", "Intimidation": "CHA",
    "Investigation": "INT", "Medicine": "WIS", "Nature": "INT", "Perception": "WIS",
    "Performance": "CHA", "Persuasion": "CHA", "Religion": "INT",
    "Sleight of Hand": "DEX", "Stealth": "DEX", "Survival": "WIS",
}
METHODS = ("standard", "point_buy", "roll")
STANDARD_ARRAY = (15, 14, 13, 12, 10, 8)
POINT_BUY_COST = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9}
POINT_BUY_BUDGET = 27
SCORE_CAP = 20
LEVEL = 1
PROFICIENCY_BONUS = 2
NAME_MAX = 60
# Optional notes saved beside the draft (Character.data), not inside it (plan S8).
PERSONALITY_MAX = 200
BACKSTORY_MAX = 1500
# The name becomes a markdown heading and a file name (<Name>.md).
_BAD_NAME = re.compile(r'[\x00-\x1f\x7f-\x9f/\\:*?"<>|#\[\]`]')
# The fields that hold dicts or free text rather than picks from a list.
_SPECIAL = ("name", "scores", "increase", "rolled")


class InvalidDraft(ValueError):
    """build() was given a draft that validate() refuses."""

    def __init__(self, errors):
        super().__init__("; ".join(e["message"] for e in errors) or "invalid draft")
        self.errors = errors


# ── reading a draft ─────────────────────────────────────────────────────────

class _View:
    """A draft plus the data rows its class, species and background name.

    Never raises on a malformed draft: anything of the wrong shape reads as
    "not chosen".
    """

    def __init__(self, data, draft):
        self.d = data
        self.raw = draft if isinstance(draft, dict) else {}
        self.cls_name = self._key("class", data["classes"])
        self.species_name = self._key("species", data["species"])
        self.bg_name = self._key("background", data["backgrounds"])
        self.cls = data["classes"].get(self.cls_name)
        self.species = data["species"].get(self.species_name)
        self.bg = data["backgrounds"].get(self.bg_name)
        self.lineage = None
        if self.species and self.species.get("lineage"):
            for opt in self.species["lineage"]["options"]:
                if opt["name"] == self.one("lineage"):
                    self.lineage = opt

    def _key(self, field, table):
        v = self.raw.get(field)
        return v if isinstance(v, str) and v in table else None

    def one(self, field):
        v = self.raw.get(field)
        return v if isinstance(v, str) else None

    def picks(self, field):
        v = self.raw.get(field)
        if isinstance(v, str):
            return [v]
        if isinstance(v, list):
            return [x for x in v if isinstance(x, str)]
        return []

    def method(self):
        m = self.one("ability_method")
        return m if m in METHODS else None


def _spec(values, pick):
    return {"values": list(values), "pick": pick}


def _repeatable(feat):
    return "Repeatable" in feat.get("text", "")


def _sc(v):
    return v.cls.get("spellcasting") if v.cls else None


def _feature_effects(v):
    """The effects of the class feature options the draft picked."""
    out = []
    for f in (v.cls or {}).get("features", []):
        effects = f.get("effects") or {}
        for p in v.picks("feature:" + f["name"]):
            if p in effects:
                out.append(effects[p])
    return out


def _cantrip_count(v):
    sc = _sc(v)
    if not sc:
        return 0
    return sc["cantrips"] + sum(e.get("cantrips", 0) for e in _feature_effects(v))


# ── the fields a draft must fill ────────────────────────────────────────────

def _fields(v):
    """{field: spec} for every choice this draft needs, in dependency order
    (a field's values only depend on fields listed before it)."""
    d = v.d
    f = {
        "class": _spec(d["classes"], 1),
        "species": _spec(d["species"], 1),
        "background": _spec(d["backgrounds"], 1),
        "ability_method": _spec(METHODS, 1),
    }
    f.update(_ability_fields(v))
    f.update(_class_fields(v))
    f.update(_species_fields(v))
    f.update(_background_fields(v))
    f["languages"] = _spec(d["languages"]["standard"], d["languages"]["choose"])
    f.update(_spell_fields(v))
    f.update(_feat_fields_all(v))
    f.update(_dependent_feature_fields(v, f))
    return f


def _ability_fields(v):
    out = {}
    method = v.method()
    if method == "standard":
        out["scores"] = _spec(STANDARD_ARRAY, 6)
    elif method == "point_buy":
        out["scores"] = _spec(sorted(POINT_BUY_COST), 6)
    elif method == "roll":
        rolled = v.raw.get("rolled")
        out["scores"] = _spec(rolled if _roll_ok(rolled) else [], 6)
    if v.bg:
        out["increase"] = _spec(v.bg["abilities"], 3)
    return out


def _class_fields(v):
    cls, out = v.cls, {}
    if not cls:
        return out
    out["skills"] = _spec(cls["skills"]["options"], cls["skills"]["count"])
    tc = cls["proficiencies"].get("tool_choice")
    if tc:
        out["tools"] = _spec(tc["options"], tc["count"])
    if cls.get("weapon_mastery"):
        out["weapon_masteries"] = _spec(_mastery_weapons(v), cls["weapon_mastery"])
    out["class_equipment"] = _spec([o["id"] for o in cls["equipment"]["options"]], 1)
    for feat in cls["features"]:
        ch = feat.get("choice")
        if ch and "options" in ch:
            out["feature:" + feat["name"]] = _spec(ch["options"], ch["count"])
    return out


def _species_fields(v):
    sp, out = v.species, {}
    if not sp:
        return out
    lin = sp.get("lineage")
    if lin:
        out["lineage"] = _spec([o["name"] for o in lin["options"]], 1)
        if lin.get("ability_choice"):
            out["trait:" + lin["name"]] = _spec(lin["ability_choice"], 1)
    if len(sp["size"]) > 1:
        out["size"] = _spec(sp["size"], 1)
    for trait in sp["traits"]:
        ch = trait.get("choice")
        if not ch:
            continue
        if "options" in ch:
            out["trait:" + trait["name"]] = _spec(ch["options"], ch["count"])
        elif ch.get("from") == "origin_feats":
            out["trait:" + trait["name"]] = _spec(_versatile_feats(v), ch["count"])
    return out


def _versatile_feats(v):
    """Origin feats a species trait can grant: not the background's feat
    again unless that feat is repeatable."""
    bg_feat = v.bg["feat"]["name"] if v.bg else None
    return [n for n, feat in v.d["origin_feats"].items() if n != bg_feat or _repeatable(feat)]


def _background_fields(v):
    bg, out = v.bg, {}
    if not bg:
        return out
    tc = bg.get("tool_choice")
    if tc:
        out["background_tool"] = _spec(tc["options"], tc["count"])
    out["background_equipment"] = _spec([o["id"] for o in bg["equipment"]["options"]], 1)
    return out


def _spell_fields(v):
    sc, out = _sc(v), {}
    if not sc:
        return out
    lists = sc["spell_list"]
    n = _cantrip_count(v)
    if n:
        out["cantrips"] = _spec(lists["cantrips"], n)
    if sc.get("spellbook"):
        out["spellbook"] = _spec(lists["level1"], sc["spellbook"])
        book = [s for s in v.picks("spellbook") if s in lists["level1"]]
        out["spells"] = _spec(dict.fromkeys(book), sc["prepared"])
    else:
        out["spells"] = _spec(lists["level1"], sc["prepared"])
    return out


def _versatile_feat(v):
    if not v.species:
        return None
    for trait in v.species["traits"]:
        ch = trait.get("choice") or {}
        if ch.get("from") == "origin_feats":
            name = v.one("trait:" + trait["name"])
            if name in _versatile_feats(v):
                return name
    return None


def _feat_fields_all(v):
    out = {}
    bg_list = None
    if v.bg:
        bg_feat = v.bg["feat"]
        bg_list = bg_feat.get("spell_list")
        out.update(_feat_fields(v, bg_feat["name"], "feat:", fixed_list=bg_list))
    vf = _versatile_feat(v)
    if vf:
        same = v.bg and v.bg["feat"]["name"] == vf
        out.update(_feat_fields(v, vf, "versatile:", exclude_list=bg_list if same else None))
    return out


def _feat_fields(v, feat_name, prefix, fixed_list=None, exclude_list=None):
    """The choices an origin feat needs. A list the background fixes (Acolyte:
    Cleric) is not a choice."""
    out = {}
    spell_list = fixed_list
    for ch in v.d["origin_feats"][feat_name]["choices"]:
        field = prefix + ch["id"]
        source = ch.get("from", "")
        if ch["id"] == "spell_list":
            if fixed_list:
                continue
            values = [x for x in ch["options"] if x != exclude_list]
            out[field] = _spec(values, ch["count"])
            picked = v.one(field)
            spell_list = picked if picked in values else None
        elif source.startswith("spell_list."):
            caster = v.d["classes"].get(spell_list) if spell_list else None
            if not caster:
                continue           # the list isn't chosen yet; that error is reported
            key = source.split(".", 1)[1]
            out[field] = _spec(caster["spellcasting"]["spell_list"][key], ch["count"])
        elif "options" in ch:
            out[field] = _spec(ch["options"], ch["count"])
    return out


def _dependent_feature_fields(v, fields):
    """Class feature choices whose values come from the rest of the draft:
    Expertise (skills already proficient) and Thieves' Cant (a language not
    already picked)."""
    out = {}
    for feat in (v.cls or {}).get("features", []):
        ch = feat.get("choice")
        if not ch or "options" in ch:
            continue
        if ch.get("from") == "skill proficiencies":
            values = [s for s in SKILLS if s in _skill_profs(v, fields)]
        elif ch.get("from") == "languages":
            taken = set(v.picks("languages"))
            values = [x for x in v.d["languages"]["standard"] if x not in taken]
        else:
            continue
        out["feature:" + feat["name"]] = _spec(values, ch["count"])
    return out


def _valid_picks(v, fields, field):
    spec = fields.get(field)
    if not spec:
        return []
    return [p for p in v.picks(field) if p in spec["values"]]


def _skill_profs(v, fields):
    """Skills the draft is proficient in: background, class picks, species
    traits and origin feats (only picks that are allowed count)."""
    out = set(v.bg["skills"]) if v.bg else set()
    for field in fields:
        if field == "skills" or field.startswith(("trait:", "feat:", "versatile:")):
            out.update(p for p in _valid_picks(v, fields, field) if p in SKILLS)
    return out


# ── weapons ─────────────────────────────────────────────────────────────────

_WEAPON_PROF = re.compile(r"^(Simple|Martial) weapons(?: that have the (.+?) propert(?:y|ies))?$")


def _weapon_proficient(item, profs):
    """Whether a weapon item is covered by proficiency lines like "Simple
    weapons" or "Martial weapons that have the Finesse or Light property"."""
    props = {p.split(" (")[0] for p in item.get("properties", [])}
    for line in profs:
        m = _WEAPON_PROF.match(line)
        if not m or not item.get("category", "").startswith(m.group(1)):
            continue
        need = set(re.split(r"\s+or\s+|,\s*", m.group(2))) if m.group(2) else None
        if need is None or need & props:
            return True
    return False


def _weapon_profs(v):
    profs = list(v.cls["proficiencies"]["weapons"]) if v.cls else []
    for e in _feature_effects(v):
        profs += e.get("weapons", [])
    return profs


def _armor_profs(v):
    profs = list(v.cls["proficiencies"]["armor"]) if v.cls else []
    for e in _feature_effects(v):
        profs += e.get("armor", [])
    return list(dict.fromkeys(profs))


def _mastery_weapons(v):
    """Weapons the class may pick masteries for: the data's weapons it is
    proficient with, melee only when its Weapon Mastery text says so."""
    profs = _weapon_profs(v)
    melee_only = any(f["name"] == "Weapon Mastery" and "Melee weapons" in f["text"]
                     for f in v.cls["features"])
    out = []
    for name, item in v.d["items"].items():
        if item.get("type") != "weapon" or not _weapon_proficient(item, profs):
            continue
        if melee_only and "Melee" not in item["category"]:
            continue
        out.append(name)
    return out


# ── options and validation ──────────────────────────────────────────────────

def options(ruleset, draft):
    """{field: {"values": [...], "pick": n}} for every field this draft has."""
    v = _View(creation_data.load(ruleset), draft)
    return copy.deepcopy(_fields(v))


def _err(errors, field, code, message):
    errors.append({"field": field, "code": code, "message": message})


def validate(ruleset, draft):
    """Every problem with the draft as {field, code, message}; [] when valid."""
    v = _View(creation_data.load(ruleset), draft)
    errors = []
    _check_name(v, errors)
    fields = _fields(v)
    for field, spec in fields.items():
        if field not in _SPECIAL:
            _check_choice(errors, field, spec, v.raw.get(field))
    _check_scores(v, errors)
    _check_increase(v, errors)
    _check_cap(v, errors)
    return errors


def _check_name(v, errors):
    name = v.raw.get("name")
    if not isinstance(name, str) or not name.strip():
        _err(errors, "name", "required", "Give your character a name.")
    elif len(name.strip()) > NAME_MAX:
        _err(errors, "name", "not_allowed", f"Keep the name to {NAME_MAX} characters.")
    elif _BAD_NAME.search(name):
        _err(errors, "name", "not_allowed",
             "The name can't contain any of / \\ : * ? \" < > | # [ ] `.")


def _check_choice(errors, field, spec, value):
    label = field.split(":", 1)[-1].replace("_", " ")
    pick, allowed = spec["pick"], spec["values"]
    if value is None or value == "" or value == []:
        _err(errors, field, "required", f"Choose {label}.")
        return
    if pick == 1:
        if not isinstance(value, str):
            _err(errors, field, "wrong_count", f"Choose one {label}.")
        elif value not in allowed:
            _err(errors, field, "not_allowed", f"{value} isn't an option for {label}.")
        return
    if not isinstance(value, list) or len(value) != pick or len(set(map(repr, value))) != pick:
        _err(errors, field, "wrong_count", f"Choose {pick} different {label}.")
        if not isinstance(value, list):
            return
    bad = [x for x in value if x not in allowed]
    if bad:
        shown = ", ".join(str(x) for x in bad)
        _err(errors, field, "not_allowed", f"{shown}: not an option for {label}.")


def _scores_ok(scores):
    return (isinstance(scores, dict) and set(scores) == set(ABILS)
            and all(type(scores[a]) is int for a in ABILS))


def _roll_ok(rolled):
    return (isinstance(rolled, list) and len(rolled) == 6
            and all(type(x) is int and 3 <= x <= 18 for x in rolled))


def _check_scores(v, errors):
    scores = v.raw.get("scores")
    if scores is None:
        _err(errors, "scores", "required", "Set your six ability scores.")
        return
    if not _scores_ok(scores):
        _err(errors, "scores", "not_allowed",
             "Ability scores need a whole number for each of " + ", ".join(ABILS) + ".")
        return
    values = [scores[a] for a in ABILS]
    method = v.method()
    if method == "standard":
        if sorted(values, reverse=True) != list(STANDARD_ARRAY):
            _err(errors, "scores", "not_in_array",
                 "Use each standard array score (15, 14, 13, 12, 10, 8) once.")
    elif method == "point_buy":
        out = [a for a in ABILS if scores[a] not in POINT_BUY_COST]
        if out:
            _err(errors, "scores", "point_buy_range",
                 f"Point buy scores run from 8 to 15 ({', '.join(out)}).")
        else:
            cost = sum(POINT_BUY_COST[x] for x in values)
            if cost > POINT_BUY_BUDGET:
                _err(errors, "scores", "point_buy_over",
                     f"Those scores cost {cost} points; you have {POINT_BUY_BUDGET}.")
    elif method == "roll":
        rolled = v.raw.get("rolled")
        if rolled is None:
            _err(errors, "rolled", "no_roll", "Roll your scores first.")
        elif not _roll_ok(rolled):
            _err(errors, "rolled", "bad_roll", "That isn't a roll of six 4d6 scores (3 to 18).")
        elif sorted(values) != sorted(rolled):
            _err(errors, "scores", "not_rolled", "Use each of the scores you rolled once.")


def _increase_ok(inc):
    return isinstance(inc, dict) and all(k in ABILS and type(x) is int for k, x in inc.items())


def _check_increase(v, errors):
    if not v.bg:
        return
    inc = v.raw.get("increase")
    if inc is None or inc == {}:
        _err(errors, "increase", "required", "Choose your background's ability increase.")
        return
    allowed = v.bg["abilities"]
    if (not _increase_ok(inc) or not set(inc) <= set(allowed)
            or sorted(inc.values()) not in ([1, 2], [1, 1, 1])):
        _err(errors, "increase", "bad_increase",
             f"Add +2 and +1, or +1 to all three, among {', '.join(allowed)}.")


def _final_scores(v):
    scores = v.raw.get("scores")
    inc = v.raw.get("increase")
    inc = inc if _increase_ok(inc) else {}
    return {a: scores[a] + inc.get(a, 0) for a in ABILS}


def _check_cap(v, errors):
    if not _scores_ok(v.raw.get("scores")):
        return
    over = [a for a, x in _final_scores(v).items() if x > SCORE_CAP]
    if over:
        _err(errors, "scores", "over_20",
             f"No score can go above {SCORE_CAP} ({', '.join(over)}).")


# ── 4d6 ─────────────────────────────────────────────────────────────────────

def roll_4d6():
    """Six scores, each the highest three of four d6 (from `secrets`)."""
    out = []
    for _ in range(6):
        dice = [secrets.randbelow(6) + 1 for _ in range(4)]
        out.append(sum(dice) - min(dice))
    return out


# ── quick build ─────────────────────────────────────────────────────────────

def _priority(cls):
    """Abilities from most to least important for a class."""
    return list(dict.fromkeys(list(cls["primary"]) + ["CON", "DEX", "WIS", "CHA", "INT", "STR"]))


def defaults(ruleset, cls, species, background):
    """A complete draft for quick build (name left empty).

    Standard array by the class's priorities, +2/+1 to the background's two
    abilities the class wants most, equipment package A, the first option for
    single class feature choices, and sensible picks for the rest.
    """
    d = creation_data.load(ruleset)
    for value, table, label in ((cls, "classes", "class"), (species, "species", "species"),
                                (background, "backgrounds", "background")):
        if not isinstance(value, str) or value not in d[table]:
            raise ValueError(f"unknown {label} {value!r}")
    prio = _priority(d["classes"][cls])
    bg_abils = sorted(d["backgrounds"][background]["abilities"], key=prio.index)
    draft = {
        "name": "", "class": cls, "species": species, "background": background,
        "ability_method": "standard",
        "scores": dict(zip(prio, STANDARD_ARRAY)),
        "increase": {bg_abils[0]: 2, bg_abils[1]: 1},
    }
    if "A" in [o["id"] for o in d["classes"][cls]["equipment"]["options"]]:
        draft["class_equipment"] = "A"
    draft["background_equipment"] = "A"
    # One field at a time, in order: a field's values can depend on the
    # picks before it (the Wizard's prepared spells on its spellbook).
    while True:
        v = _View(d, draft)
        fields = _fields(v)
        field = next((f for f in fields if f not in draft and f not in _SPECIAL), None)
        if field is None:
            return draft
        draft[field] = _default_pick(v, fields, field)


def _default_pick(v, fields, field):
    spec = fields[field]
    values, pick = list(spec["values"]), spec["pick"]
    if field.startswith("feature:") and pick == 1:
        return values[0] if values else None
    ranked = _rank(v, fields, field, values)
    if pick == 1:
        return ranked[0] if ranked else None
    return ranked[:pick]


def _rank(v, fields, field, values):
    """Values in the order quick build prefers them."""
    text = _choice_text(v, field)
    if "recommended" in text:              # "Skilled is recommended."
        return sorted(values, key=lambda x: x not in text)
    final = _final_scores(v)
    if set(values) <= set(ABILS):
        sc = _sc(v)
        best = sc["ability"] if sc and sc["ability"] in values else None
        return sorted(values, key=lambda a: (a != best, -final[a]))
    if set(values) <= set(SKILLS):
        have = _skill_profs(v, {f: s for f, s in fields.items() if f != field})
        return sorted(values, key=lambda s: (s in have, -final[SKILLS[s]]))
    if field == "size":
        return sorted(values, key=lambda s: s != "Medium")
    if field == "weapon_masteries":
        pack = [it["item"] for o in v.cls["equipment"]["options"] if o["id"] == "A"
                for it in o["items"]]
        return sorted(values, key=lambda w: w not in pack)
    if field in ("cantrips", "spells", "spellbook") or field.endswith((":cantrips", ":spell")):
        known = set(_known_spells(v))
        if field == "spells" and v.picks("spellbook"):
            values = [s for s in v.picks("spellbook") if s in values]
        return sorted(values, key=lambda s: s in known)
    return values


def _choice_text(v, field):
    """The text of the class feature or species trait a field chooses for."""
    kind, _, name = field.partition(":")
    rows = {"feature": (v.cls or {}).get("features", []),
            "trait": (v.species or {}).get("traits", [])}.get(kind, [])
    return next((r["text"] for r in rows if r["name"] == name), "")


def _known_spells(v):
    """Spells the draft already has, so quick build doesn't pick them twice."""
    out = v.picks("cantrips") + v.picks("spells") + v.picks("spellbook")
    for f in (v.cls or {}).get("features", []):
        out += f.get("always_prepared", [])
    for prefix in ("feat:", "versatile:"):
        out += v.picks(prefix + "cantrips") + v.picks(prefix + "spell")
    if v.lineage:
        out += v.lineage.get("cantrips", []) + v.lineage.get("always_prepared", [])
    for trait in (v.species or {}).get("traits", []):
        out += trait.get("cantrips", [])
    return out


# ── building the character ──────────────────────────────────────────────────

def _mod(score):
    return (score - 10) // 2


def build(ruleset, draft):
    """The level-1 character for a valid draft. The draft is not changed."""
    errors = validate(ruleset, draft)
    if errors:
        raise InvalidDraft(errors)
    d = creation_data.load(ruleset)
    v = _View(d, copy.deepcopy(draft))
    fields = _fields(v)
    final = _final_scores(v)
    mods = {a: _mod(x) for a, x in final.items()}
    cls, sp = v.cls, v.species

    inventory, currency = _equipment(v)
    armor = _armor_class(v, mods, final, inventory)
    speed = (v.lineage or {}).get("speed") or sp["speed"]
    if armor["speed_penalty"]:
        speed -= 10
    hp = cls["hit_die"] + mods["CON"] + sum(t.get("hp_per_level", 0) for t in sp["traits"]) * LEVEL
    hp = max(1, hp)
    alert = any(d["origin_feats"][f].get("initiative_bonus") == "proficiency"
                for f in _feats(v))

    character = {
        "name": v.raw["name"].strip(),
        "class": v.cls_name,
        "species": v.species_name,
        "lineage": v.lineage["name"] if v.lineage else None,
        "background": v.bg_name,
        "level": LEVEL,
        "size": v.one("size") if "size" in fields else sp["size"][0],
        "speed": speed,
        "proficiency_bonus": PROFICIENCY_BONUS,
        "ability_method": v.method(),
        "increase": dict(v.raw["increase"]),
        "abilities": {a: {"score": final[a], "mod": mods[a]} for a in ABILS},
        "hp": {"max": hp, "current": hp},
        "ac": armor["ac"],
        "ac_note": armor["note"],
        "initiative": mods["DEX"] + (PROFICIENCY_BONUS if alert else 0),
        "hit_dice": f"1d{cls['hit_die']}",
        "saves": {a: {"bonus": mods[a] + (PROFICIENCY_BONUS if a in cls["saves"] else 0),
                      "proficient": a in cls["saves"]} for a in ABILS},
        "skills": _skills(v, fields, mods),
        "attacks": _attacks(v, mods, inventory),
        "spellcasting": _spellcasting(v, mods),
        "innate_spells": _innate_spells(v, mods),
        "features": _features(v),
        "proficiencies": {"armor": _armor_profs(v), "weapons": _weapon_profs(v),
                          "tools": _tools(v)},
        "languages": _languages(v),
        "weapon_masteries": list(v.picks("weapon_masteries")) if "weapon_masteries" in fields else [],
        "inventory": inventory,
        "currency": currency,
    }
    return character


def _feats(v):
    """Origin feats the character has (background first, then Versatile)."""
    out = [v.bg["feat"]["name"]]
    vf = _versatile_feat(v)
    if vf:
        out.append(vf)
    return out


def _skills(v, fields, mods):
    profs = _skill_profs(v, fields)
    expert = set()
    for f in v.cls["features"]:
        ch = f.get("choice") or {}
        if ch.get("from") == "skill proficiencies":
            expert.update(v.picks("feature:" + f["name"]))
    out = {}
    for name, abil in SKILLS.items():
        prof, exp = name in profs, name in expert
        bonus = mods[abil] + PROFICIENCY_BONUS * (2 if exp else 1 if prof else 0)
        out[name] = {"ability": abil, "bonus": bonus, "proficient": prof, "expertise": exp}
    return out


def _equipment(v):
    """(inventory, currency) from the class and background equipment picks."""
    items, kinds, gp = {}, {}, 0
    chosen = [(v.cls["equipment"], v.one("class_equipment")),
              (v.bg["equipment"], v.one("background_equipment"))]
    for table, pick in chosen:
        opt = next(o for o in table["options"] if o["id"] == pick)
        gp += opt.get("gp", 0)
        for it in opt["items"]:
            name = _item_name(v, it)
            items[name] = items.get(name, 0) + it["qty"]
            kinds[name] = it["item"]
    inventory = [{"name": n, "qty": q, "item": kinds[n], "kind": _kind(v.d["items"].get(kinds[n], {}))}
                 for n, q in items.items()]
    return inventory, {"gp": gp, "sp": 0, "cp": 0}


def _kind(info):
    t = info.get("type")
    if t == "weapon":
        return "weapon"
    if t in ("armor", "shield"):
        return "armor"
    return "gear"


def _item_name(v, it):
    """An equipment line's name, with the kind the player chose for a
    "Gaming Set" or "Musical Instrument", or the book's subject."""
    base = it["item"]
    variants = v.d["items"].get(base, {}).get("variants")
    if variants:
        picks = v.picks("tools") + v.picks("background_tool")
        chosen = next((p for p in picks if p in variants), None)
        if chosen:
            return chosen if " or " in base else f"{base} ({chosen})"
    if it.get("note") and not variants:
        return f"{base} ({it['note']})"
    return base


def _armor_class(v, mods, final, inventory):
    """The best AC from the armour and shield carried (if trained), or an
    Unarmored Defense feature, plus Defense when wearing armour."""
    items = v.d["items"]
    profs = _armor_profs(v)
    carried = [items[i["item"]] | {"name": i["item"]} for i in inventory if i["item"] in items]
    shield = next((x for x in carried if x.get("type") == "shield" and "Shields" in profs), None)
    style = v.one("feature:Fighting Style")
    defense = style and "Armor Class" in (v.d["fighting_styles"].get(style) or "")
    best = {"ac": 10 + mods["DEX"] + (shield["ac_bonus"] if shield else 0),
            "note": "no armour" + (", Shield" if shield else ""), "speed_penalty": False}
    options = []
    for f in v.cls["features"]:
        rule = f.get("ac")
        if rule:
            use_shield = shield if rule.get("shield") else None
            ac = rule["base"] + sum(mods[a] for a in rule["add"]) + (use_shield["ac_bonus"] if use_shield else 0)
            options.append({"ac": ac, "note": f["name"] + (", Shield" if use_shield else ""),
                            "speed_penalty": False})
    for a in carried:
        if a.get("type") != "armor" or f"{a['category']} armor" not in profs:
            continue
        dex = mods["DEX"]
        if a.get("dex_max") == 0:
            dex = 0                       # heavy armour ignores DEX, even a penalty
        elif a.get("dex_max") is not None:
            dex = min(dex, a["dex_max"])
        ac = a["ac"] + dex + (shield["ac_bonus"] if shield else 0) + (1 if defense else 0)
        note = a["name"] + (", Shield" if shield else "") + (f", {style}" if defense else "")
        slow = bool(a.get("strength")) and final["STR"] < a["strength"]
        options.append({"ac": ac, "note": note + ("; Speed -10 ft (Strength)" if slow else ""),
                        "speed_penalty": slow})
    for o in options:
        if o["ac"] > best["ac"]:
            best = o
    return best


def _attacks(v, mods, inventory):
    items = v.d["items"]
    profs = _weapon_profs(v)
    masteries = set(v.picks("weapon_masteries"))
    style = v.one("feature:Fighting Style")
    archery = style and "Ranged weapons" in (v.d["fighting_styles"].get(style) or "")
    martial_arts = next((f for f in v.cls["features"] if f["name"] == "Martial Arts"), None)
    out, seen = [], set()
    if martial_arts:
        m = max(mods["STR"], mods["DEX"])
        out.append({"name": "Unarmed Strike", "bonus": m + PROFICIENCY_BONUS,
                    "damage": _dmg(martial_arts["die"], m), "type": "Bludgeoning",
                    "notes": "Martial Arts"})
        seen.add("Unarmed Strike")
    for entry in inventory:
        info = items.get(entry["item"], {})
        name = entry["item"] if info.get("type") == "weapon" else info.get("weapon")
        if not name or name in seen or name not in items:
            continue
        seen.add(name)
        w = items[name]
        ranged = "Ranged" in w["category"]
        props = w.get("properties", [])
        abil = "DEX" if ranged else "STR"
        mod = mods[abil]
        if any(p.startswith("Finesse") for p in props):
            mod = max(mods["STR"], mods["DEX"])
        die = w["damage"]
        monk = martial_arts and not ranged and (
            w["category"].startswith("Simple") or any(p == "Light" for p in props))
        if monk:
            mod = max(mods["STR"], mods["DEX"])
            die = max(die, martial_arts["die"], key=_die_avg)
        prof = _weapon_proficient(w, profs)
        bonus = mod + (PROFICIENCY_BONUS if prof else 0) + (2 if archery and ranged else 0)
        notes = ", ".join(props)
        if name in masteries and w.get("mastery"):
            notes = (notes + "; " if notes else "") + f"Mastery: {w['mastery']}"
        if not prof:
            notes = (notes + "; " if notes else "") + "not proficient"
        out.append({"name": name, "bonus": bonus, "damage": _dmg(die, mod),
                    "type": w["damage_type"], "notes": notes})
    return out


def _die_avg(die):
    n, s = die.split("d")
    return int(n or 1) * (int(s) + 1) / 2


def _dmg(die, mod):
    return die if mod == 0 else f"{die}{mod:+d}"


def _spellcasting(v, mods):
    sc = _sc(v)
    if not sc:
        return None
    mod = mods[sc["ability"]]
    out = {
        "ability": sc["ability"],
        "dc": 8 + PROFICIENCY_BONUS + mod,
        "attack": PROFICIENCY_BONUS + mod,
        "slots": [{"level": sc.get("slot_level", 1), "total": sc["slots"]}],
        "cantrips": list(v.picks("cantrips")) if _cantrip_count(v) else [],
        "prepared": list(v.picks("spells")),
        "always_prepared": [s for f in v.cls["features"] for s in f.get("always_prepared", [])],
    }
    if sc.get("spellbook"):
        out["spellbook"] = list(v.picks("spellbook"))
    if sc.get("pact_magic"):
        out["pact_magic"] = True
    return out


def _innate_spells(v, mods):
    """Spells from species and origin feats, each group with its own ability.
    These never count as class spellcasting."""
    out = []

    def group(source, ability, cantrips, spells):
        if not (cantrips or spells):
            return
        m = mods[ability]
        out.append({"source": source, "ability": ability, "dc": 8 + PROFICIENCY_BONUS + m,
                    "attack": PROFICIENCY_BONUS + m, "cantrips": list(cantrips),
                    "spells": list(spells)})

    lin = (v.species or {}).get("lineage")
    if lin and lin.get("ability_choice"):
        ability = v.one("trait:" + lin["name"])
        cantrips = [c for t in v.species["traits"] for c in t.get("cantrips", [])]
        cantrips += v.lineage.get("cantrips", [])
        group(f"{lin['name']} ({v.lineage['name']})", ability, cantrips,
              v.lineage.get("always_prepared", []))
    for prefix, feat in (("feat:", v.bg["feat"]["name"]), ("versatile:", _versatile_feat(v))):
        if not feat:
            continue
        ability = v.one(prefix + "ability")
        if ability in ABILS:
            fixed = v.bg["feat"].get("spell_list") if prefix == "feat:" else None
            source = fixed or v.one(prefix + "spell_list")
            group(f"{feat} ({source})", ability, v.picks(prefix + "cantrips"), v.picks(prefix + "spell"))
    return out


def _features(v):
    d = v.d
    out = []

    def add(source, name, text):
        out.append({"source": source, "name": name, "text": text})

    for f in v.cls["features"]:
        picks = v.picks("feature:" + f["name"]) if f.get("choice") else []
        name = f"{f['name']} ({', '.join(picks)})" if picks else f["name"]
        text = f["text"]
        for p in picks:
            extra = d["fighting_styles"].get(p) or d["invocations"].get(p)
            if extra:
                text += f" {p}: {extra}"
        add(v.cls_name, name, text)
    for t in v.species["traits"]:
        lin = v.species.get("lineage")
        name, text = t["name"], t["text"]
        if lin and lin["name"] == t["name"] and v.lineage:
            name = f"{t['name']} ({v.lineage['name']})"
            text += " " + v.lineage["text"]
        elif t.get("choice"):
            picks = v.picks("trait:" + t["name"])
            if picks:
                name = f"{t['name']} ({', '.join(picks)})"
        add(v.species_name, name, text)
    if v.lineage and not any(t["name"] == v.species["lineage"]["name"] for t in v.species["traits"]):
        add(v.species_name, f"{v.species['lineage']['name']} ({v.lineage['name']})", v.lineage["text"])
    feat = v.bg["feat"]["name"]
    add(v.bg_name, _feat_label(v, feat, "feat:"), d["origin_feats"][feat]["text"])
    vf = _versatile_feat(v)
    if vf:
        add(v.species_name, _feat_label(v, vf, "versatile:"), d["origin_feats"][vf]["text"])
    return out


def _feat_label(v, feat, prefix):
    picks = []
    for ch in v.d["origin_feats"][feat]["choices"]:
        picks += v.picks(prefix + ch["id"])
    fixed = v.bg["feat"].get("spell_list") if prefix == "feat:" else None
    if fixed:
        picks.insert(0, fixed)
    return f"{feat} ({', '.join(picks)})" if picks else feat


def _tools(v):
    out = list(v.cls["proficiencies"].get("tools", []))
    out += v.picks("tools")
    tc = v.bg.get("tool_choice")
    if tc:
        out += [f"{tc['from']} ({p})" for p in v.picks("background_tool")]
    else:
        out.append(v.bg["tool"])
    return list(dict.fromkeys(out))


def _languages(v):
    out = list(v.d["languages"]["known"]) + v.picks("languages")
    for f in v.cls["features"]:
        out += f.get("languages", [])
        ch = f.get("choice") or {}
        if ch.get("from") == "languages":
            out += v.picks("feature:" + f["name"])
    return list(dict.fromkeys(out))


# ── details and grants (plan S8a; spec D44) ─────────────────────────────────

DETAIL_KINDS = ("class", "species", "lineage", "background", "feat",
                "fighting_style", "invocation", "spell", "item")
SPELL_FIELDS = ("level", "school", "casting_time", "range", "components",
                "duration", "concentration", "ritual", "text")


def _equipment_options(table):
    return [{"id": o["id"], "items": copy.deepcopy(o["items"]), "gp": o.get("gp", 0)}
            for o in (table or {}).get("options", [])]


def _feature_row(f):
    row = {"name": f["name"], "text": f["text"]}
    ch = f.get("choice") or {}
    if ch.get("options"):
        row["choice"] = {"count": ch["count"], "options": list(ch["options"])}
    return row


def _class_details(row):
    sc = row.get("spellcasting")
    spellcasting = None
    if sc:
        spellcasting = {k: copy.deepcopy(sc[k]) for k in
                        ("ability", "cantrips", "prepared", "slots", "spellbook",
                         "slot_level", "pact_magic") if k in sc}
        spellcasting.setdefault("slot_level", 1)
    prof = row["proficiencies"]
    return {
        "hit_die": row["hit_die"], "primary": list(row["primary"]),
        "saves": list(row["saves"]),
        "skills": {"count": row["skills"]["count"], "options": list(row["skills"]["options"])},
        "proficiencies": {"armor": list(prof["armor"]), "weapons": list(prof["weapons"]),
                          "tools": list(prof["tools"]),
                          "tool_choice": copy.deepcopy(prof.get("tool_choice"))},
        "weapon_mastery": row.get("weapon_mastery"),
        "features": [_feature_row(f) for f in row["features"]],
        "spellcasting": spellcasting,
        "equipment": {"options": _equipment_options(row["equipment"])},
    }


def _species_details(row):
    lin = row.get("lineage")
    return {
        "size": list(row["size"]), "speed": row["speed"],
        "creature_type": row["creature_type"],
        "traits": [{"name": t["name"], "text": t["text"]} for t in row["traits"]],
        "lineage": {"name": lin["name"],
                    "options": [{"name": o["name"], "text": o["text"]} for o in lin["options"]]}
        if lin else None,
    }


def _background_details(d, row):
    feat = row["feat"]["name"]
    out = {
        "abilities": list(row["abilities"]),
        "ability_increase": row.get("ability_increase"),
        "feat": {"name": feat, "text": d["origin_feats"][feat]["text"]},
        "skills": list(row["skills"]), "tool": row["tool"],
        "equipment": {"options": _equipment_options(row["equipment"])},
    }
    if row["feat"].get("spell_list"):
        out["feat"]["spell_list"] = row["feat"]["spell_list"]
    return out


def _weapon_text(d, item):
    """A weapon's text from its stats plus the glossary entries (in the data)
    for each of its properties and its mastery."""
    lines = [f"{item['category']} weapon. Damage: {item['damage']} {item['damage_type']}."]
    props = item.get("properties") or []
    lines.append("Properties: " + (", ".join(props) if props else "none") + ".")
    if item.get("mastery"):
        lines.append(f"Mastery: {item['mastery']}.")
    if item.get("cost"):
        lines.append(f"Cost: {item['cost']}.")
    glossary = d.get("weapon_properties") or {}
    ranged = False
    for p in props:
        base = p.split(" (")[0]
        if base in glossary:
            lines.append(f"{base}: {glossary[base]}")
        ranged = ranged or "(Range " in p
    if ranged and glossary.get("Range"):
        lines.append(f"Range: {glossary['Range']}")
    m = (d.get("mastery_properties") or {}).get(item.get("mastery"))
    if m:
        lines.append(f"Mastery, {item['mastery']}: {m}")
    return "\n".join(lines)


def _armor_text(d, item):
    """Armor or shield text from its stats and the armor rules in the data."""
    notes = d.get("armor_rules") or {}
    if item.get("type") == "shield":
        lines = [f"Shield. Armor Class +{item['ac_bonus']}."]
        if item.get("cost"):
            lines.append(f"Cost: {item['cost']}.")
        if notes.get("Shield"):
            lines.append(notes["Shield"])
        return "\n".join(lines)
    cat = item["category"]
    if item.get("dex_max") == 0:
        ac = f"{item['ac']}"
    elif item.get("dex_max") is not None:
        ac = f"{item['ac']} + Dexterity modifier (max {item['dex_max']})"
    else:
        ac = f"{item['ac']} + Dexterity modifier"
    lines = [f"{cat} armor. Armor Class: {ac}."]
    if item.get("strength"):
        lines.append(f"Strength {item['strength']}. {notes.get('strength', '')}".strip())
    if item.get("stealth_disadvantage"):
        lines.append(f"Stealth: Disadvantage. {notes.get('stealth', '')}".strip())
    if item.get("cost"):
        lines.append(f"Cost: {item['cost']}.")
    if notes.get(cat):
        lines.append(notes[cat])
    if notes.get("training"):
        lines.append(notes["training"])
    return "\n".join(lines)


def _item_text(d, item):
    """An item's text: its own when the data has one, else built from its stats."""
    if item.get("text"):
        return item["text"]
    if item.get("type") == "weapon":
        return _weapon_text(d, item)
    if item.get("type") in ("armor", "shield"):
        return _armor_text(d, item)
    return ""


def _item_details(d, item):
    out = {"cost": item.get("cost"), "type": item.get("type"), "text": _item_text(d, item)}
    for k in ("category", "ac", "ac_bonus", "strength", "stealth_disadvantage"):
        if item.get(k) is not None:
            out[k] = item[k]
    if item.get("type") == "weapon":
        out.update({"properties": list(item.get("properties") or []),
                    "mastery": item.get("mastery"), "damage": item.get("damage"),
                    "damage_type": item.get("damage_type")})
    if item.get("variants"):
        out["variants"] = list(item["variants"])
    return out


def _lineages(d):
    return {o["name"]: (sp_name, o) for sp_name, sp in d["species"].items()
            if sp.get("lineage") for o in sp["lineage"]["options"]}


def details(ruleset, kind, key):
    """Everything an option gives at level 1, word for word from the data.

    ValueError for an unknown ruleset, kind or key. The shape per kind is in
    web/tests/test_creator_details.py.
    """
    d = creation_data.load(ruleset)
    if kind not in DETAIL_KINDS or not isinstance(key, str):
        raise ValueError(f"unknown detail kind {kind!r}")
    tables = {"class": d["classes"], "species": d["species"], "background": d["backgrounds"],
              "feat": d["origin_feats"], "fighting_style": d["fighting_styles"],
              "invocation": d["invocations"], "spell": d["spells"], "item": d["items"],
              "lineage": _lineages(d)}
    table = tables[kind]
    if key not in table:
        raise ValueError(f"unknown {kind} {key!r}")
    row = table[key]
    out = {"kind": kind, "key": key, "name": key}
    if kind == "class":
        out.update(_class_details(row))
    elif kind == "species":
        out.update(_species_details(row))
    elif kind == "lineage":
        sp_name, opt = row
        out.update({"species": sp_name, "text": opt["text"]})
    elif kind == "background":
        out.update(_background_details(d, row))
    elif kind == "feat":
        out["text"] = row["text"]
    elif kind in ("fighting_style", "invocation"):
        out["text"] = row
    elif kind == "spell":
        out.update({k: row[k] for k in SPELL_FIELDS})
        out["classes"] = list(row.get("classes") or [])
    else:
        out.update(_item_details(d, row))
    return out


def item_text(ruleset, item_key):
    """The text details() gives an item ("" for an unknown one)."""
    d = creation_data.load(ruleset)
    return _item_text(d, d["items"].get(item_key) or {})


def _grant(out, source, kind, name, text=""):
    out.append({"source": source, "kind": kind, "name": name, "text": text})


def _spell_text(d, name):
    return (d["spells"].get(name) or {}).get("text", "")


def _equipment_grants(v, out, source, table, pick):
    d = v.d
    opt = next((o for o in (table or {}).get("options", []) if o["id"] == pick), None)
    if not opt:
        return
    for it in opt["items"]:
        name = _item_name(v, it)
        if it["qty"] > 1:
            name = f"{name} ×{it['qty']}"
        _grant(out, source, "item", name, _item_text(d, d["items"].get(it["item"], {})))
    if opt.get("gp"):
        _grant(out, source, "item", f"{opt['gp']} GP")


def _feat_grants(v, fields, out, source, feat, prefix):
    d = v.d
    picks = []
    for ch in d["origin_feats"][feat]["choices"]:
        picks += _valid_picks(v, fields, prefix + ch["id"])
    fixed = v.bg["feat"].get("spell_list") if (prefix == "feat:" and v.bg) else None
    if fixed:
        picks.insert(0, fixed)
    name = f"{feat} ({', '.join(picks)})" if picks else feat
    _grant(out, source, "feat", name, d["origin_feats"][feat]["text"])
    for ch in d["origin_feats"][feat]["choices"]:
        field = prefix + ch["id"]
        for p in _valid_picks(v, fields, field):
            if ch["id"] in ("cantrips", "spell"):
                _grant(out, source, "spell", p, _spell_text(d, p))
            elif p in SKILLS:
                _grant(out, source, "skill", p)


def _class_grants(v, fields, out):
    d, cls = v.d, v.cls
    for a in cls["saves"]:
        _grant(out, "class", "save", ABIL_NAMES[a])
    for s in _valid_picks(v, fields, "skills"):
        _grant(out, "class", "skill", s)
    for a in _armor_profs(v):
        _grant(out, "class", "armor", a)
    for w in _weapon_profs(v):
        _grant(out, "class", "weapon", w)
    for t in list(cls["proficiencies"].get("tools", [])) + _valid_picks(v, fields, "tools"):
        _grant(out, "class", "tool", t)
    masteries = _valid_picks(v, fields, "weapon_masteries")
    for f in cls["features"]:
        picks = _valid_picks(v, fields, "feature:" + f["name"]) if f.get("choice") else []
        if f["name"] == "Weapon Mastery" and masteries:
            picks = masteries
        name = f"{f['name']} ({', '.join(picks)})" if picks else f["name"]
        text = f["text"]
        for p in picks:
            extra = d["fighting_styles"].get(p) or d["invocations"].get(p)
            if extra:
                text += f" {p}: {extra}"
        _grant(out, "class", "feature", name, text)
        for lang in f.get("languages", []):
            _grant(out, "class", "language", lang)
        if (f.get("choice") or {}).get("from") == "languages":
            for lang in picks:
                _grant(out, "class", "language", lang)
    seen = set()
    spells = [s for f in cls["features"] for s in f.get("always_prepared", [])]
    for field in ("cantrips", "spells", "spellbook"):
        spells += _valid_picks(v, fields, field)
    for s in spells:
        if s not in seen:
            seen.add(s)
            _grant(out, "class", "spell", s, _spell_text(d, s))
    _equipment_grants(v, out, "class", cls["equipment"], v.one("class_equipment"))


def _species_grants(v, fields, out):
    d, sp = v.d, v.species
    lin = sp.get("lineage")
    for t in sp["traits"]:
        name, text = t["name"], t["text"]
        if lin and lin["name"] == t["name"] and v.lineage:
            name = f"{t['name']} ({v.lineage['name']})"
            text += " " + v.lineage["text"]
        elif t.get("choice"):
            picks = _valid_picks(v, fields, "trait:" + t["name"])
            if picks:
                name = f"{t['name']} ({', '.join(picks)})"
            for p in picks:
                if p in SKILLS:
                    _grant(out, "species", "skill", p)
        _grant(out, "species", "trait", name, text)
        for c in t.get("cantrips", []):
            _grant(out, "species", "spell", c, _spell_text(d, c))
    if v.lineage:
        if not any(t["name"] == lin["name"] for t in sp["traits"]):
            _grant(out, "species", "trait", f"{lin['name']} ({v.lineage['name']})", v.lineage["text"])
        for c in v.lineage.get("cantrips", []) + v.lineage.get("always_prepared", []):
            _grant(out, "species", "spell", c, _spell_text(d, c))
    vf = _versatile_feat(v)
    if vf:
        _feat_grants(v, fields, out, "species", vf, "versatile:")


def _background_grants(v, fields, out):
    bg = v.bg
    for s in bg["skills"]:
        _grant(out, "background", "skill", s)
    tc = bg.get("tool_choice")
    picks = _valid_picks(v, fields, "background_tool") if tc else []
    if picks:
        for p in picks:
            _grant(out, "background", "tool", f"{tc['from']} ({p})")
    else:
        _grant(out, "background", "tool", bg["tool"])
    _feat_grants(v, fields, out, "background", bg["feat"]["name"], "feat:")
    for lang in list(v.d["languages"]["known"]) + _valid_picks(v, fields, "languages"):
        _grant(out, "background", "language", lang)
    _equipment_grants(v, out, "background", bg["equipment"], v.one("background_equipment"))


def grants(ruleset, draft):
    """Everything the choices so far give, each tagged with its source.

    [{source: class|species|background, kind, name, text}]. Never raises on a
    partial or malformed draft; an empty draft gives []. Languages (Common and
    the two picked) are listed with the background, as part of the origin.
    """
    if not isinstance(draft, dict):
        return []
    d = creation_data.load(ruleset)
    try:
        v = _View(d, draft)
        fields = _fields(v)
        out = []
        if v.cls:
            _class_grants(v, fields, out)
        if v.species:
            _species_grants(v, fields, out)
        if v.bg:
            _background_grants(v, fields, out)
        return out
    except (KeyError, TypeError, AttributeError, IndexError, ValueError):
        return []
