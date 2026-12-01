"""The 12 premade 2024 level-1 characters (plan S7; spec D36, AC19).

premades_2024.json is read once and never written. Every function returns a
deep copy, so a caller can change what it gets without touching the premade
or a later call's result.
"""
import copy
import functools
import json
from pathlib import Path

PREMADES_FILE = Path(__file__).with_name("premades_2024.json")


@functools.lru_cache(maxsize=1)
def _entries():
    entries = json.loads(PREMADES_FILE.read_text(encoding="utf-8"))
    return tuple(entries), {e["key"]: e for e in entries}


def list_premades():
    """One row per premade, in file order, for the premades page."""
    return [{
        "key": e["key"],
        "name": e["draft"]["name"],
        "class": e["draft"]["class"],
        "species": e["draft"]["species"],
        "background": e["draft"]["background"],
        "summary": e["personality"],
    } for e in _entries()[0]]


def entry(key):
    """The whole premade (key, personality, backstory, draft). KeyError if unknown."""
    return copy.deepcopy(_entries()[1][key])


def get(key):
    """The premade's draft. KeyError if unknown."""
    return copy.deepcopy(_entries()[1][key]["draft"])
