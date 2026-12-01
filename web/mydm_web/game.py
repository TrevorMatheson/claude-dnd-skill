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

for _p in (SCRIPTS_DIR, DISPLAY_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import paths  # noqa: E402  (skills/dnd/scripts/paths.py)


def data_root() -> pathlib.Path:
    """The user's data root (~/.claude/dnd, or DND_CAMPAIGN_ROOT)."""
    return paths._root()


def runtime_dir() -> pathlib.Path:
    """The game's runtime folder (<data root>/.runtime, or DND_RUNTIME_DIR)."""
    return paths.runtime_dir()


def sheet_parse(text: str) -> dict:
    """A character .md read the way the game and the phone read it
    (skills/dnd/display/sheet.py parse())."""
    import sheet  # skills/dnd/display/sheet.py
    return sheet.parse(text)
