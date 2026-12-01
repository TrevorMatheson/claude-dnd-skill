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
