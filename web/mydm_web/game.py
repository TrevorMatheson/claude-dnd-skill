"""The one place the site reaches into the repo's game code.

Everything else in mydm_web imports game helpers from here, so the rest of the
site never needs to know where the game code lives.
"""
import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / "skills" / "dnd"
DISPLAY_DIR = SKILL_DIR / "display"
SCRIPTS_DIR = SKILL_DIR / "scripts"
DATA_DIR = SKILL_DIR / "data"
DISPLAY_STATIC = DISPLAY_DIR / "static"

# scripts/ has a calendar.py (the campaign calendar) that shadows the standard
# library's once scripts/ is on sys.path, and http.cookiejar (which the
# anthropic SDK imports) needs the real one. Load the real one first so it is
# the one cached in sys.modules (as dnd-display-app.py does).
import calendar as _stdlib_calendar  # noqa: E402,F401

for _p in (SCRIPTS_DIR, DISPLAY_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import paths  # noqa: E402  (skills/dnd/scripts/paths.py)
import utf8io  # noqa: E402  (skills/dnd/scripts/utf8io.py: lossless reads, kept line endings)


def data_root() -> pathlib.Path:
    """The user's data root (~/.claude/dnd, or DND_CAMPAIGN_ROOT)."""
    return paths._root()


def campaigns_dir() -> pathlib.Path:
    """Where campaign folders live (<data root>/campaigns; follows DND_CAMPAIGN_ROOT)."""
    return paths.campaigns_dir()


def templates_dir() -> pathlib.Path:
    """The campaign file templates (skills/dnd/templates/)."""
    return SKILL_DIR / "templates"


def kokoro_voices() -> dict:
    """The local Kokoro voices, {id: name} (skills/dnd/display/tts.py)."""
    import tts
    return dict(tts.KOKORO_VOICES)


def default_narrator() -> str:
    import tts
    return tts.DEFAULT_NARRATOR


def runtime_dir() -> pathlib.Path:
    """The game's runtime folder (<data root>/.runtime, or DND_RUNTIME_DIR)."""
    return paths.runtime_dir()


def sheet_parse(text: str) -> dict:
    """A character .md read the way the game and the phone read it
    (skills/dnd/display/sheet.py parse())."""
    import sheet  # skills/dnd/display/sheet.py
    return sheet.parse(text)
