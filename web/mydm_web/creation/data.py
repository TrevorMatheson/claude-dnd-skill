"""Creation data loader (plan S4).

The data files live beside the game's SRD data in skills/dnd/data/:
creation_2024.json comes from SRD 5.2.1 (CC-BY-4.0). creation_2014.json
(SRD 5.1) arrives in S22.
"""
import json

from .. import game

FILES = {"2024": "creation_2024.json"}

_cache = {}


def load(ruleset="2024"):
    """The parsed creation data for a ruleset; the same dict on every call.

    Callers must treat the result as read-only.
    """
    if ruleset not in FILES:
        raise ValueError(f"unknown ruleset {ruleset!r}; expected one of {sorted(FILES)}")
    data = _cache.get(ruleset)
    if data is None:
        path = game.DATA_DIR / FILES[ruleset]
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _cache[ruleset] = data
    return data
