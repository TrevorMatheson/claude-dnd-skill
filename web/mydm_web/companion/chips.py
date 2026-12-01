"""Keep only chips the creator can apply (spec D19, AC6).

A chip names one field and one value. The field is "name", "personality",
"backstory", or a one-value field of rules.options() for the draft sent (not
"scores" or "increase", which hold dicts). The value must be one of that
field's allowed values; it comes back in the canonical spelling.
"""
from ..creation import rules

TEXT_FIELDS = {"name": rules.NAME_MAX, "personality": rules.PERSONALITY_MAX,
               "backstory": rules.BACKSTORY_MAX}
NOT_CHIPS = {"scores", "increase"}


def _scalar(v):
    return isinstance(v, (str, int, float)) and not isinstance(v, bool)


def filter_chips(ruleset, draft, chips):
    if not isinstance(chips, list):
        return []
    opts = rules.options(ruleset, draft)
    kept = []
    for chip in chips:
        if not isinstance(chip, dict):
            continue
        field, value, reason = chip.get("field"), chip.get("value"), chip.get("reason")
        if not isinstance(field, str) or not isinstance(reason, str) or not reason.strip():
            continue
        if field in TEXT_FIELDS:
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > TEXT_FIELDS[field]:
                continue
            kept.append({"field": field, "value": value.strip(), "reason": reason.strip()})
            continue
        if field in NOT_CHIPS or field not in opts or not _scalar(value):
            continue
        want = str(value).strip().casefold()
        hit = next((v for v in opts[field]["values"] if str(v).casefold() == want), None)
        if hit is None:
            continue
        kept.append({"field": field, "value": hit, "reason": reason.strip()})
    return kept
