"""The one-time import of campaigns that existed before the site (plan S12;
spec D14 and its 2026-11-30 and 2026-12-01 changes, AC10).

Every folder under the campaigns dir that holds a state.md, has a valid
campaign folder name ([A-Za-z0-9_-], so the `.backup-...` copies are left
out) and has no record yet gets a Campaign record: imported=True, empty
settings ("not set from the site"), and the ruleset its state.md already
records (2014 for a legacy file without the header).

run_once() runs only while there is no ImportRun row: the first loopback
sign-in or sign-up (auth.py) gives the import to that account. assign() is
the CLI's `import-campaigns --owner EMAIL`: it imports anything missing and
hands every imported record to that owner.

This module only reads the data root. It never writes, renames or touches a
file (paths.find_campaign is not used, because it can copy a legacy folder).
"""
import re
import threading

import sqlalchemy as sa

from .. import game
from ..models import Campaign, ImportRun
from . import files
from . import settings as st

_lock = threading.Lock()   # two sign-ins at once must not both import

_TITLE = re.compile(r"^#\s+Campaign:\s*(.*?)\s*$", re.IGNORECASE)
_FLAGS = re.compile(r"^##\s+Session Flags\s*$", re.IGNORECASE)
_DIFFICULTY = re.compile(r"^\s*difficulty\s*:\s*([A-Za-z]+)\s*$", re.IGNORECASE)
IMPORT_LENGTH = "ongoing"


def _valid_folder(name: str) -> bool:
    try:
        return files.folder_name(name) == name
    except ValueError:
        return False


def candidates() -> list:
    """Folder names under the campaigns dir holding a state.md, sorted.

    Skips folders whose name isn't a valid campaign folder name, such as the
    `<name>.backup-YYYYMMDD-HHMMSS` copies (D14, refined 2026-12-01)."""
    root = game.campaigns_dir()
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    out = []
    for p in entries:
        try:
            if p.is_dir() and (p / "state.md").is_file() and _valid_folder(p.name):
                out.append(p.name)
        except OSError:
            continue
    return sorted(out)


def _read_state(folder: str) -> str:
    try:
        return game.utf8io.read_text(game.campaigns_dir() / folder / "state.md")
    except (OSError, ValueError):
        return ""


def _name(text: str, folder: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("# "):
            m = _TITLE.match(line)
            name = m.group(1).strip() if m else ""
            return name[:120] or folder
        if line.startswith("#"):
            break   # the first heading isn't the campaign title
    return folder


def _ruleset(text: str) -> str:
    """The same answer as paths.campaign_ruleset(folder), read from the text
    already in hand (that helper can copy a legacy folder when one is missing)."""
    paths = game.paths
    m = paths._RULESET_PAT.search(text)
    val = m.group(1).strip() if m else ""
    return val if val in paths.VALID_RULESETS else paths.DEFAULT_RULESET


def _difficulty(text: str) -> str:
    in_flags = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_flags = bool(_FLAGS.match(line.strip()))
            continue
        if in_flags:
            m = _DIFFICULTY.match(line)
            if m and m.group(1).lower() in st.DIFFICULTIES:
                return m.group(1).lower()
    return "standard"


def _record(folder: str, owner_id: int) -> Campaign:
    text = _read_state(folder)
    return Campaign(owner_id=owner_id, name=_name(text, folder), folder=folder,
                    difficulty=_difficulty(text), length=IMPORT_LENGTH,
                    ruleset=_ruleset(text), settings={}, applied_settings=None,
                    imported=True)


def _import_missing(session, owner_id) -> list:
    """Add a record for every candidate without one; returns their folders."""
    taken = {f.lower() for f in session.scalars(sa.select(Campaign.folder))}
    done = []
    for folder in candidates():
        if folder.lower() in taken:
            continue
        session.add(_record(folder, owner_id))
        taken.add(folder.lower())
        done.append(folder)
    return done


def _has_run(session) -> bool:
    return session.scalar(sa.select(sa.func.count()).select_from(ImportRun)) > 0


def run_once(app, owner_id) -> list:
    """Import for owner_id unless an import already ran; returns the folders imported."""
    with _lock, app.extensions["talecast_sessions"]() as s:
        if _has_run(s):
            return []
        done = _import_missing(s, owner_id)
        s.add(ImportRun(owner_id=owner_id, count=len(done)))
        s.commit()
        return done


def assign(app, owner_id) -> int:
    """Import anything missing, then give every imported record to owner_id.

    Records made on the site (imported=False) stay with their owners. Returns
    how many imported records owner_id now has."""
    with _lock, app.extensions["talecast_sessions"]() as s:
        done = _import_missing(s, owner_id)
        s.flush()
        s.execute(sa.update(Campaign).where(Campaign.imported.is_(True))
                  .values(owner_id=owner_id))
        if not _has_run(s):
            s.add(ImportRun(owner_id=owner_id, count=len(done)))
        s.commit()
        return s.scalar(sa.select(sa.func.count()).select_from(Campaign).where(
            Campaign.imported.is_(True), Campaign.owner_id == owner_id))
