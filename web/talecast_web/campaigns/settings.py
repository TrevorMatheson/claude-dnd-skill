"""Campaign settings: the schema, defaults, validation, clash warnings and the
DM's text (plan S9; spec D28-D35).

The settings dict is stored as JSON on the campaign record (Campaign.settings
and, once written to state.md, Campaign.applied_settings). Its shape and the
exact rules are in the docstring of web/tests/test_campaign_settings.py.

What wins when settings clash (D33): content rating, then ruleset, then the
picked options, then the table's own words. validate() refuses the one hard
clash (Kids + dark tone); clashes() only warns about the free text.
"""
import re

from .. import game

TONES = ("silly", "lighthearted", "serious", "dark")                       # D28
FOCUSES = ("combat", "mystery", "exploration", "intrigue", "romance")      # D29
RATINGS = ("kids", "teen", "adult")                                        # D30
LENGTHS = ("one-shot", "short", "ongoing")                                 # D10
DIFFICULTIES = ("easy", "standard", "hard", "deadly")                      # D10
RULESETS = ("2014", "2024")

SETTINGS = {                                                               # D32
    "classic": "Classic high fantasy",
    "dark": "Dark / grim",
    "pirates": "Pirates & seas",
    "frontier": "Frontier",
    "city": "City intrigue",
    "horror": "Horror",
    "mythic": "Mythic / ancient",
    "custom": "Write your own",
}

MECHANICS = {                                                              # D32
    "milestone": {
        "label": "Milestone leveling",
        "explain": "Everyone levels up together at big story moments instead of counting XP."},
    "inspiration": {
        "label": "Inspiration for good roleplay",
        "explain": "The DM hands out Inspiration for great character moments; spend it to roll with advantage."},
    "gritty_rests": {
        "label": "Gritty rests",
        "explain": "A short rest takes a night and a long rest takes a week, so every fight wears you down."},
    "lingering_injuries": {
        "label": "Lingering injuries",
        "explain": "Dropping to 0 HP or a brutal hit can leave a lasting wound, like a limp or a lost eye."},
    "flanking": {
        "label": "Flanking gives advantage",
        "explain": "Attack an enemy while an ally stands on its opposite side and you roll with advantage."},
    "encumbrance": {
        "label": "Track encumbrance",
        "explain": "What you carry counts: too much gear slows you down."},
    "crit_flavour": {
        "label": "Critical hit flavour",
        "explain": "Every critical hit gets a short, vivid description of what it does."},
    "rule_of_cool": {
        "label": "Rule of cool",
        "explain": "The DM says yes more often when a daring idea would be awesome, even if the rules are fuzzy."},
}

RATING_LABELS = {"kids": "Kids", "teen": "Teen", "adult": "Adult"}
RATING_RULES = {
    "kids": ("family friendly: no crude jokes or swearing, no gore or blood, no dark tone; "
             "danger is exciting, never cruel. This rating comes first, above Story Tone "
             "and DM Style Notes."),
    "teen": ("PG-13: mild swearing and crude humour sparingly, vivid violence that doesn't "
             "linger, nothing sexual on screen."),
    "adult": ("crude humour and harsher violence are allowed, but never explicit: nothing "
              "sexual on screen and no sexual violence."),
}
LENGTH_TEXT = {
    "one-shot": "one-shot (finish the story in one session)",
    "short": "short (3-5 sessions)",
    "ongoing": "ongoing (no planned end)",
}

PRECEDENCE_LINE = ("**Precedence:** content rating, then ruleset, then "
                   "the picked options, then the table's own words.")

MAX_OTHER = 1000
MAX_CUSTOM = 200
MIN_N, MAX_N = 1, 8
MIN_LIMIT, MAX_LIMIT = 30, 300
KEYS = ("tone", "focus", "rating", "narrator", "setting", "setting_custom", "mechanics",
        "other", "response")


def voices() -> dict:
    return game.kokoro_voices()


def defaults() -> dict:
    """A fresh settings dict with the spec's defaults (D30, D31, D32, D34)."""
    return {
        "tone": "lighthearted",
        "focus": [],
        "rating": "teen",
        "narrator": "bm_lewis",
        "setting": "classic",
        "setting_custom": "",
        "mechanics": ["milestone", "inspiration"],
        "other": "",
        "response": {"who": "everyone", "n": 2, "limit": 90},
    }


# ── validation ──────────────────────────────────────────────────────────────

def _err(field, code, message):
    return {"field": field, "code": code, "message": message}


def _is_int(x):
    return type(x) is int   # not bool, not "3"


def _pick_list(value, allowed):
    return isinstance(value, list) and all(isinstance(v, str) and v in allowed for v in value)


def validate(settings) -> list:
    """Errors as [{"field", "code", "message"}]; [] when valid. Never raises."""
    if not isinstance(settings, dict):
        return [_err("settings", "not_an_object", "The settings didn't arrive. Try again.")]
    errors = []
    for key in KEYS:
        if key not in settings:
            errors.append(_err(key, "missing", f"Choose a value for {key.replace('_', ' ')}."))
    s = settings

    if "tone" in s and s["tone"] not in TONES:
        errors.append(_err("tone", "not_allowed", "Pick a tone: silly, lighthearted, serious or dark."))
    if "focus" in s and not _pick_list(s["focus"], FOCUSES):
        errors.append(_err("focus", "not_allowed", "Story focus can only use the listed choices."))
    if "rating" in s and s["rating"] not in RATINGS:
        errors.append(_err("rating", "not_allowed", "Pick a content rating: Kids, Teen or Adult."))
    if "narrator" in s and (not isinstance(s["narrator"], str) or s["narrator"] not in voices()):
        errors.append(_err("narrator", "not_allowed", "Pick a narrator voice from the list."))
    if "setting" in s and s["setting"] not in SETTINGS:
        errors.append(_err("setting", "not_allowed", "Pick a setting from the list, or write your own."))
    if "setting_custom" in s:
        custom = s["setting_custom"]
        if not isinstance(custom, str):
            errors.append(_err("setting_custom", "not_text", "Your own setting must be text."))
        elif len(custom) > MAX_CUSTOM:
            errors.append(_err("setting_custom", "too_long",
                               f"Keep your own setting to {MAX_CUSTOM} characters."))
        elif s.get("setting") == "custom" and not custom.strip():
            errors.append(_err("setting_custom", "required",
                               "Describe your own setting, or pick one from the list."))
    if "mechanics" in s and not _pick_list(s["mechanics"], MECHANICS):
        errors.append(_err("mechanics", "not_allowed", "Optional mechanics can only use the listed choices."))
    if "other" in s:
        if not isinstance(s["other"], str):
            errors.append(_err("other", "not_text", "Anything else must be text."))
        elif len(s["other"]) > MAX_OTHER:
            errors.append(_err("other", "too_long", f"Keep it to {MAX_OTHER} characters."))
    if "response" in s:
        errors.extend(_validate_response(s["response"]))

    if s.get("rating") == "kids" and s.get("tone") == "dark":
        errors.append(_err("tone", "kids_dark",
                           "The Kids rating can't use the dark tone. Pick another tone, or another rating."))
    return errors


def _validate_response(r):
    if not isinstance(r, dict) or set(r) != {"who", "n", "limit"}:
        return [_err("response", "not_allowed", "Set who acts first and the time limit.")]
    errors = []
    if r["who"] not in ("everyone", "at_least"):
        errors.append(_err("response", "who", "Choose everyone, or at least some players."))
    if not _is_int(r["n"]) or not MIN_N <= r["n"] <= MAX_N:
        errors.append(_err("response", "n", f"The number of players must be {MIN_N} to {MAX_N}."))
    limit = r["limit"]
    if limit is not None and (not _is_int(limit) or not MIN_LIMIT <= limit <= MAX_LIMIT):
        errors.append(_err("response", "limit",
                           f"The time limit is off, or {MIN_LIMIT} to {MAX_LIMIT} seconds."))
    return errors


# ── the form ────────────────────────────────────────────────────────────────

def _number(raw, default):
    if raw is None:
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return raw   # validate() reports it


def parse_form(form) -> dict:
    """request.form -> a settings dict. Not validated."""
    limit_raw = form.get("response_limit")
    if limit_raw is not None and str(limit_raw).strip().lower() == "off":
        limit = None
    else:
        limit = _number(limit_raw, 90)
    return {
        "tone": form.get("tone"),
        "focus": form.getlist("focus"),
        "rating": form.get("rating"),
        "narrator": form.get("narrator"),
        "setting": form.get("setting"),
        "setting_custom": form.get("setting_custom", ""),
        "mechanics": form.getlist("mechanics"),
        "other": form.get("other", ""),
        "response": {
            "who": form.get("response_who"),
            "n": _number(form.get("response_n"), 2),
            "limit": limit,
        },
    }


# ── clash warnings (D33) ────────────────────────────────────────────────────

def _words(*alts):
    return re.compile(r"\b(?:" + "|".join(alts) + r")\b", re.IGNORECASE)


KIDS_LISTS = (
    (_words("gore", "gory", "blood", "bloody", "bloodshed"),
     "The Kids rating means no gore: “{w}” won't be described. Fights stay exciting, not bloody."),
    (_words("torture", "torturing", "tortured"),
     "The Kids rating rules out torture: “{w}” won't happen on screen."),
    (_words("crude", "swear", "swears", "swearing", "curse words", "cussing"),
     "The Kids rating means no crude jokes or swearing: “{w}” will be left out."),
    (_words("sexy", "sex", "sexual", "explicit"),
     "The Kids rating keeps things family friendly: “{w}” will be left out."),
)
ADULT_LIST = (_words("explicit", "sex", "sexual", "sexy"),
              "The Adult rating allows crude humour, but the DM is never explicit: “{w}” won't be played out.")
ONLY_2024 = (_words(r"weapon\s+mastery", r"weapon\s+masteries", r"origin\s+feats?",
                    r"heroic\s+inspiration"),
             "“{w}” is a 2024 rule, and this campaign uses the 2014 rules. The ruleset wins.")
ONLY_2014 = (_words(r"subraces?", r"half-elf", r"half-elves", r"half-orcs?"),
             "“{w}” is from the 2014 rules, and this campaign uses the 2024 rules. The ruleset wins.")


def _text_of(settings):
    parts = []
    for key in ("other", "setting_custom"):
        v = settings.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v)
    return "\n".join(parts)


def clashes(settings, ruleset) -> list:
    """Warnings when the table's own words ask for what a higher setting forbids."""
    s = defaults()
    if isinstance(settings, dict):
        s.update(settings)
    text = _text_of(s)
    if not text:
        return []
    checks = []
    if s.get("rating") == "kids":
        checks.extend(KIDS_LISTS)
    elif s.get("rating") == "adult":
        checks.append(ADULT_LIST)
    if ruleset == "2014":
        checks.append(ONLY_2024)
    elif ruleset == "2024":
        checks.append(ONLY_2014)
    out = []
    for pattern, message in checks:
        m = pattern.search(text)
        if m:
            out.append(message.format(w=re.sub(r"\s+", " ", m.group(0))))
    return out


# ── the DM's text: state.md → ## Table Settings ─────────────────────────────

def one_line(text) -> str:
    """Free text on one line: no newlines, so it can never open a new section."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _response_text(r):
    r = r if isinstance(r, dict) else {}
    if r.get("who") == "at_least":
        who = f"carry on once at least {r.get('n')} players have acted"
    else:
        who = "wait for everyone to act"
    limit = r.get("limit")
    if limit is None:
        when = "no time limit"
    else:
        when = f"{limit} seconds time limit (once one player has acted, carry on when it runs out)"
    return f"{who}; {when}. In combat the current player's turn ends it, as always."


def dm_text(settings, ruleset, length=None) -> str:
    """The whole `## Table Settings` section, "\\n" line endings, ending in "\\n"."""
    s = defaults()
    s.update(settings or {})
    rating = s.get("rating")
    focus = [f for f in (s.get("focus") or []) if f in FOCUSES]
    if s.get("setting") == "custom":
        setting = one_line(s.get("setting_custom")) or SETTINGS["classic"]
    else:
        setting = SETTINGS.get(s.get("setting"), SETTINGS["classic"])
    mech = [MECHANICS[k] for k in MECHANICS if k in (s.get("mechanics") or [])]
    mech_text = "; ".join(f"{m['label']} — {m['explain'].rstrip('.')}" for m in mech) or "none"
    other = one_line(s.get("other")) or "none"

    lines = [
        "## Table Settings",
        "*Set on the Talecast site. Read at every load and obey every turn.*",
        PRECEDENCE_LINE,
        rating_line(rating),
        f"- **Ruleset:** {ruleset}",
    ]
    if length:
        lines.append(f"- **Length:** {LENGTH_TEXT.get(length, length)}")
    lines += [
        f"- **Tone:** {s.get('tone')}",
        f"- **Story focus:** {', '.join(focus) if focus else 'any'}",
        f"- **Setting:** {setting}",
        f"- **Optional mechanics:** {mech_text}",
        f"- **Narrator voice:** {s.get('narrator')}",
        f"- **Response rule (outside combat):** {_response_text(s.get('response'))}",
        f"- **The table's own words:** {other}",
    ]
    return "\n".join(lines) + "\n"


def rating_line(rating) -> str:
    """The `- **Content rating:**` line of `## Table Settings` for a rating."""
    return (f"- **Content rating:** {RATING_LABELS.get(rating, 'Teen')} — "
            f"{RATING_RULES.get(rating, RATING_RULES['teen'])}")


RATING_NOTES = {   # what the DM is told mid-session when the rating changes (S18)
    "kids": "Content rating is now Kids: no crude jokes, no gore, dark tone not allowed",
    "teen": "Content rating is now Teen: PG-13, mild swearing and crude humour sparingly, "
            "violence that doesn't linger, nothing sexual on screen",
    "adult": "Content rating is now Adult: crude humour and harsher violence allowed, "
             "never explicit",
}


def rating_note(rating) -> str:
    return RATING_NOTES.get(rating, RATING_NOTES["teen"])
