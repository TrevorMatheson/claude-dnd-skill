"""What the companion is told (spec D19, D20).

The system prompt sets the voice and the answer format. The user prompt
(creator_prompt) carries the character so far, the values each field
allows, and the conversation, so every suggestion can be a valid one.
"""
from ..creation import rules

_SKIP = {"scores", "increase", "ability_method"}   # not suggested by the companion
MAX_MESSAGES = 12
MAX_CONTENT = 1500

_SYSTEM = """You are a friendly table-mate helping a player build a level-1 D&D character for the {ruleset} rules. You are not the narrator and not the Dungeon Master: you don't run the game or tell the story. You are a friend at the table helping them make a character they will enjoy playing.

How to help:
- Use plain, beginner-friendly words. If you use a game term, explain it in a few words.
- Ask one or two questions at a time, never a long list.
- Keep "text" short: two to four sentences.
- Offer up to five suggestion chips that fit what the player said. Each chip sets one field to one value and has a one-line reason.
- Only suggest fields and values from the ALLOWED VALUES you are given, spelled exactly as written. For a field where several are picked, one chip suggests one item.
- You may also suggest a "name" (up to {name_max} characters), a "personality" (one line, up to {personality_max} characters) and a "backstory" (a few sentences, up to {backstory_max} characters).
- Never say you changed the character. The player taps a chip to use it.{tone}

Answer ONLY with one JSON object and nothing else:
{{"text": "<what you say to the player>", "chips": [{{"field": "<field name>", "value": "<one allowed value>", "reason": "<one short line>"}}]}}
Use "chips": [] when you have nothing to suggest."""


def creator_system_prompt(ruleset, tone=None):
    tone_line = ""
    if tone:
        tone_line = (f"\n- This campaign's tone is: {tone}. Match it in your names, "
                     "personality and backstory ideas.")
    return _SYSTEM.format(ruleset=ruleset, tone=tone_line, name_max=rules.NAME_MAX,
                          personality_max=rules.PERSONALITY_MAX,
                          backstory_max=rules.BACKSTORY_MAX)


def _text(v):
    if isinstance(v, list):
        return ", ".join(str(x) for x in v) or "(none)"
    return "(none)" if v in (None, "") else str(v)


def creator_prompt(messages, context):
    """The conversation plus everything the companion needs to stay valid."""
    draft = context.get("draft") or {}
    options = context.get("options") or {}
    lines = [f"THE CHARACTER SO FAR (D&D {context.get('ruleset')} rules):",
             f"name: {_text(draft.get('name'))}"]
    for k in ("class", "species", "background"):
        lines.append(f"{k}: {_text(draft.get(k))}")
    scores = draft.get("scores")
    if isinstance(scores, dict):
        lines.append("ability scores: " + ", ".join(f"{a} {v}" for a, v in scores.items()))
    for k in options:
        if k not in _SKIP and k not in ("class", "species", "background"):
            lines.append(f"{k}: {_text(draft.get(k))}")
    for k in ("personality", "backstory"):
        if context.get(k):
            lines.append(f"{k}: {context[k]}")

    lines += ["", "ALLOWED VALUES (field: values; \"pick N\" means N are chosen):",
              "name, personality, backstory: free text"]
    for k, spec in options.items():
        if k in _SKIP:
            continue
        pick = f" (pick {spec['pick']})" if spec.get("pick", 1) > 1 else ""
        lines.append(f"{k}{pick}: " + ", ".join(str(v) for v in spec["values"]))

    lines += ["", "CONVERSATION:"]
    for m in messages[-MAX_MESSAGES:]:
        who = "Player" if m.get("role") == "user" else "You"
        lines.append(f"{who}: {str(m.get('content', ''))[:MAX_CONTENT]}")
    lines += ["", "Reply to the player's last message with the JSON object only."]
    return "\n".join(lines)


# ── "Suggest ideas" for a campaign's settings (plan S11; D32, AC17) ─────────

_SETTINGS_SYSTEM = """You are a friendly table-mate helping the host of a D&D game ({ruleset} rules) shape their campaign before it starts. You are not the Dungeon Master and you don't tell the story: you suggest a few settings that would make this table's game fun.

How to help:
- Read the campaign's current settings and the host's own words, then suggest what fits them.
- Use plain, beginner-friendly words. Explain any game term in a few words.
- Keep "text" short: two to four sentences.
- Offer three to six suggestion chips. Each chip sets one field to one value and has a one-line reason that says why it suits this table.
- Only suggest the fields "setting", "focus", "mechanics" and "tone", with values from the ALLOWED VALUES you are given, spelled exactly as the key before the dash. One chip suggests one value.
- The content rating comes first: never suggest anything it rules out.
- Don't suggest what is already picked.
- Never say you changed the settings. The host taps a chip to use it.

Answer ONLY with one JSON object and nothing else:
{{"text": "<what you say to the host>", "chips": [{{"field": "<setting|focus|mechanics|tone>", "value": "<one allowed value>", "reason": "<one short line>"}}]}}
Use "chips": [] when you have nothing to suggest."""

SETTINGS_ASK = ("Suggest a few settings that would suit our table: a setting, a story focus, "
                "optional mechanics and a tone.")


def settings_system_prompt(ruleset):
    return _SETTINGS_SYSTEM.format(ruleset=ruleset)


def settings_prompt(messages, context):
    """The campaign's settings so far, the allowed values, and the ask."""
    from ..campaigns import settings as st
    s = context.get("settings") or {}
    kids = s.get("rating") == "kids"
    setting = s.get("setting")
    if setting == "custom":
        setting_text = f"their own: {s.get('setting_custom') or '(not written yet)'}"
    else:
        setting_text = st.SETTINGS.get(setting, _text(setting))
    lines = [f"THE CAMPAIGN SO FAR (D&D {context.get('ruleset')} rules):",
             f"- content rating: {st.RATING_LABELS.get(s.get('rating'), _text(s.get('rating')))}"
             + (" (family friendly: no dark tone, no gore, no crude jokes)" if kids else ""),
             f"- current tone: {_text(s.get('tone'))}",
             f"- current story focus: {_text(s.get('focus'))}",
             f"- current setting: {setting_text}",
             f"- current optional mechanics: {_text(s.get('mechanics'))}",
             f"- the host's own words: {_text(s.get('other'))[:MAX_CONTENT]}",
             "",
             "ALLOWED VALUES (field: value - what it means):",
             "setting: " + "; ".join(f"{k} - {label}" for k, label in st.SETTINGS.items()
                                     if k != "custom"),
             "focus: " + ", ".join(st.FOCUSES),
             "mechanics: " + "; ".join(f"{k} - {m['label']}: {m['explain']}"
                                       for k, m in st.MECHANICS.items()),
             "tone: " + ", ".join(t for t in st.TONES if not (kids and t == "dark")),
             "", "THE HOST ASKS:"]
    for m in messages[-MAX_MESSAGES:]:
        if m.get("role") == "user":
            lines.append(str(m.get("content", ""))[:MAX_CONTENT])
    lines += ["", "Reply with the JSON object only."]
    return "\n".join(lines)


def prompts_for(messages, context):
    """(system, user) prompts for a reply: the settings ones when
    context["kind"] == "settings", else the creator's."""
    if context.get("kind") == "settings":
        return settings_system_prompt(context.get("ruleset")), settings_prompt(messages, context)
    return (creator_system_prompt(context.get("ruleset"), context.get("tone")),
            creator_prompt(messages, context))
