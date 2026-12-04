"""A built character as the campaign's .md copy (plan S5; spec D12).

render_md(character) writes skills/dnd/templates/character-sheet.md's
sections, so the Claude DM, the phone sheet and sheet.parse() read it like any
other character file. Every `## ` heading is one sheet.parse() understands; the
template's "Character Pillar" and "Campaign History" belong to play, not to a
fresh level-1 sheet, so they are left out.

Only a class caster's sheet carries "Spell save DC" in the Spell Slots
section. Species and origin-feat spells are listed under Known Spells with
their own ability, DC and attack.
"""
from .rules import ABIL_NAMES, ABILS

_GROUPS = (("weapon", "Weapons"), ("armor", "Armour"), ("gear", "Adventuring Gear"))
_ORDINAL = {1: "1st", 2: "2nd", 3: "3rd"}


def _signed(n):
    return f"{n:+d}"


def _row(cells):
    return "| " + " | ".join(str(c) for c in cells) + " |"


def render_md(c, personality=None, backstory=None):
    """The character sheet markdown for a rules.build() character.

    A picked premade (S7) passes its personality and backstory; they go under
    "Backstory & Notes", which sheet.parse() reads as notes.
    """
    parts = [
        f"# {c['name']}\n",
        _identity(c),
        _abilities(c),
        _combat(c),
        _saves(c),
        _skills(c),
        _attacks(c),
    ]
    if c["spellcasting"]:
        parts.append(_slots(c["spellcasting"]))
    if c["spellcasting"] or c.get("innate_spells"):
        parts.append(_spells(c))
    parts += [_features(c), _inventory(c), _notes(personality, backstory)]
    return "\n".join(parts)


def _notes(personality, backstory):
    lines = ["## Backstory & Notes"]
    for label, text in (("Personality", personality), ("Backstory", backstory)):
        text = " ".join((text or "").split())
        if text:
            lines.append(f"- **{label}:** {text}")
    return "\n".join(lines + [""])


def _identity(c):
    race = c["species"] + (f" ({c['lineage']})" if c.get("lineage") else "")
    return "\n".join([
        "## Identity",
        f"- **Race:** {race} | **Class:** {c['class']} | **Level:** {c['level']}"
        f" | **Background:** {c['background']}",
        f"- **Size:** {c['size']} | **XP:** 0 / 300",
        "",
    ])


def _abilities(c):
    ab = c["abilities"]
    method = {"standard": "standard array", "point_buy": "point buy",
              "roll": "4d6 drop lowest"}.get(c.get("ability_method"), "")
    inc = ", ".join(f"{a} {_signed(n)}" for a, n in (c.get("increase") or {}).items())
    note = f"*Base scores via {method}. Background increase: {inc}.*" if method else ""
    return "\n".join([
        "## Ability Scores",
        _row(ABILS),
        _row(["-----"] * 6),
        _row(f"{ab[a]['score']} ({_signed(ab[a]['mod'])})" for a in ABILS),
        "",
        note,
        "",
    ])


def _combat(c):
    ac = f"{c['ac']} ({c['ac_note']})" if c.get("ac_note") else str(c["ac"])
    hp = c["hp"]
    return "\n".join([
        "## Combat Stats",
        f"- **HP:** {hp['current']} / {hp['max']} | **Temp HP:** 0",
        f"- **AC:** {ac} | **Initiative:** {_signed(c['initiative'])} | **Speed:** {c['speed']} ft.",
        f"- **Hit Dice:** {c['hit_dice']} (remaining: {c['level']})",
        "- **Death Saves:** Successes: 0 | Failures: 0",
        "",
    ])


def _saves(c):
    s = c["saves"]
    return "\n".join([
        "## Saving Throws",
        _row(ABILS),
        _row(["-----"] * 6),
        _row(_signed(s[a]["bonus"]) + ("*" if s[a]["proficient"] else "") for a in ABILS),
        "",
        f"*\\* = proficient (proficiency bonus {_signed(c['proficiency_bonus'])})*",
        "",
    ])


def _skills(c):
    lines = ["## Skills", "| Skill | Ability | Bonus | Proficient |",
             "|-------|---------|-------|-----------|"]
    for name, sk in c["skills"].items():
        mark = "✓ (expertise)" if sk.get("expertise") else "✓" if sk["proficient"] else "—"
        lines.append(_row([name, sk["ability"], _signed(sk["bonus"]), mark]))
    return "\n".join(lines + [""])


def _attacks(c):
    lines = ["## Attacks", "| Name | Attack Bonus | Damage | Type | Notes |",
             "|------|-------------|--------|------|-------|"]
    for a in c["attacks"]:
        lines.append(_row([a["name"], _signed(a["bonus"]), a["damage"], a["type"], a["notes"]]))
    return "\n".join(lines + [""])


def _casting_line(ability, dc, attack):
    return (f"**Spellcasting ability:** {ABIL_NAMES[ability]} | **Spell save DC:** {dc}"
            f" | **Spell attack:** {_signed(attack)}")


def _slots(sc):
    lines = ["## Spell Slots", "| Level | Total | Used |", "|-------|-------|------|"]
    for s in sc["slots"]:
        label = _ORDINAL.get(s["level"], f"{s['level']}th")
        if sc.get("pact_magic"):
            label += " (Pact Magic)"
        lines.append(_row([label, s["total"], 0]))
    return "\n".join(lines + ["", _casting_line(sc["ability"], sc["dc"], sc["attack"]), ""])


def _spells(c):
    lines = ["## Known Spells / Cantrips"]
    sc = c["spellcasting"]
    if sc:
        if sc["cantrips"]:
            lines.append(f"- **Cantrips:** {', '.join(sc['cantrips'])}")
        lines.append(f"- **1st level, prepared:** {', '.join(sc['prepared'])}")
        if sc.get("always_prepared"):
            lines.append(f"- **1st level, always prepared:** {', '.join(sc['always_prepared'])}")
        if sc.get("spellbook"):
            lines.append(f"- **Spellbook:** {', '.join(sc['spellbook'])}")
    for g in c.get("innate_spells") or []:
        if g["cantrips"]:
            lines.append(f"- **{g['source']} cantrips:** {', '.join(g['cantrips'])}")
        if g["spells"]:
            lines.append(f"- **{g['source']} 1st level, once per Long Rest without a slot:** "
                         + ", ".join(g["spells"]))
        lines.append("")
        lines.append(f"{g['source']} spells use " + _casting_line(g["ability"], g["dc"], g["attack"]) + ".")
        lines.append("")
    return "\n".join(lines + [""])


def _features(c):
    titles = {c["class"]: c["class"], c["species"]: f"{c['species']} Traits",
              c["background"]: f"{c['background']} Background"}
    groups = {}
    for f in c["features"]:
        groups.setdefault(f["source"], []).append(f)
    lines = ["## Features & Traits", ""]
    for source, feats in groups.items():
        lines.append(f"### {titles.get(source, source)}")
        lines += [f"- **{f['name']}:** {f['text']}" for f in feats]
        lines.append("")
    prof = c.get("proficiencies") or {}
    lines.append("### Proficiencies & Languages")
    for label, values in (("Armor", prof.get("armor")), ("Weapons", prof.get("weapons")),
                          ("Tools", prof.get("tools")), ("Languages", c.get("languages")),
                          ("Weapon Mastery", c.get("weapon_masteries"))):
        if values:
            lines.append(f"- **{label}:** {', '.join(values)}")
    return "\n".join(lines + [""])


def _inventory(c):
    lines = ["## Equipment & Inventory"]
    for kind, label in _GROUPS:
        lines.append(f"**{label}:**")
        for it in c["inventory"]:
            if it.get("kind", "gear") == kind:
                lines.append(f"- {it['name']}" + (f" ×{it['qty']}" if it["qty"] > 1 else ""))
        lines.append("")
    cur = c.get("currency") or {}
    coins = " ".join(f"{cur.get(k, 0)}{k}" for k in ("gp", "sp", "cp"))
    extra = " ".join(f"{v}{k}" for k, v in cur.items() if k not in ("gp", "sp", "cp") and v)
    lines.append(f"**Currency:** {coins}" + (f" {extra}" if extra else ""))
    return "\n".join(lines + [""])
