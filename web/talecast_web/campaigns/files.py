"""Campaign folders on disk (plan S9; spec D13).

The record lives in the database; the world lives in files the local DM
reads. This module makes a new campaign's folder from skills/dnd/templates/
and edits state.md's `## Table Settings` section and `## Session Flags` lines.

Every edit keeps the file's own line endings (CRLF stays CRLF, never
"\\r\\r\\n") and writes UTF-8, the way the game's _write_narrator_voice does:
read losslessly (utf8io), edit in "\\n" form, write back with the file's eol.
"""
import datetime as dt
import hashlib
import pathlib
import re
import shutil

from .. import game
from .settings import dm_text, one_line

TEMPLATE_FILES = ("state.md", "world.md", "npcs.md", "session-log.md")
MAX_FOLDER = 50
TABLE_HEADING = "## Table Settings"
FLAGS_HEADING = "## Session Flags"


def folder_name(name) -> str:
    """The folder for a campaign name, in [A-Za-z0-9_-], at most 50 characters."""
    if not isinstance(name, str):
        raise ValueError("A campaign name must be text.")
    s = re.sub(r"\s+", "-", name)
    s = re.sub(r"[^A-Za-z0-9_-]", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-_")
    s = s[:MAX_FOLDER].strip("-_")
    if not s:
        raise ValueError("Use at least one letter or number in the name.")
    return s


def _check_folder(folder):
    try:
        ok = isinstance(folder, str) and folder_name(folder) == folder
    except ValueError:
        ok = False
    if not ok:
        raise ValueError(f"Not a usable campaign folder name: {folder!r}")


# ── reading and writing with the file's own line ending ────────────────────

def _read(path):
    """(text in "\\n" form, the file's eol)."""
    path = pathlib.Path(path)
    raw = path.read_bytes()
    eol = game.utf8io.detect_newline(raw)
    text = game.utf8io.read_text(path).replace("\r\n", "\n")
    return text, eol


def _write(path, text, eol):
    game.utf8io.write_text(path, text, newline=eol)


def _section_span(text, heading):
    """(start, end) of a '## heading' section: from the heading line to the next
    '## ' heading (or the end). None when there is no such heading."""
    m = re.search(rf"^{re.escape(heading)}[ \t]*$", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^## ", text[m.end():], re.M)
    end = m.end() + nxt.start() if nxt else len(text)
    return m.start(), end


def _table_settings_in(text, section):
    section = section.replace("\r\n", "\n").replace("\r", "\n")
    if not section.endswith("\n"):
        section += "\n"
    span = _section_span(text, TABLE_HEADING)
    if span:
        start, end = span
        tail = text[end:]
        return text[:start] + section + ("\n" if tail else "") + tail
    m = re.search(r"^## Current Situation[ \t]*$", text, re.M)
    if m:
        return text[:m.start()] + section + "\n" + text[m.start():]
    if text and not text.endswith("\n"):
        text += "\n"
    return text + ("\n" if text else "") + section


def _flag_in(text, key, value):
    line = f"{key}: {one_line(str(value))}"
    span = _section_span(text, FLAGS_HEADING)
    if span is None:
        if text and not text.endswith("\n"):
            text += "\n"
        return text + f"\n{FLAGS_HEADING}\n{line}\n"
    start, end = span
    body = text[start:end]
    pat = re.compile(rf"^{re.escape(key)}:[^\n]*$", re.M)
    if pat.search(body):
        body = pat.sub(lambda _m: line, body, count=1)
    else:
        kept = body.rstrip("\n")
        trailing = body[len(kept):]
        body = kept + "\n" + line + (trailing if trailing else "\n")
    return text[:start] + body + text[end:]


def write_table_settings(state_path, text) -> None:
    """Replace (or insert) state.md's `## Table Settings` section with text."""
    body, eol = _read(state_path)
    new = _table_settings_in(body, text)
    if new != body:
        _write(state_path, new, eol)


def set_flag(state_path, key, value) -> None:
    """Set "key: value" under `## Session Flags`."""
    body, eol = _read(state_path)
    new = _flag_in(body, key, value)
    if new != body:
        _write(state_path, new, eol)


RATING_LINE = re.compile(r"^- \*\*Content rating:\*\*[^\n]*$", re.M)


def _rating_line_in(text, line):
    line = one_line(line)
    span = _section_span(text, TABLE_HEADING)
    if span is None:
        return _table_settings_in(text, f"{TABLE_HEADING}\n{line}\n")
    start, end = span
    body = text[start:end]
    if RATING_LINE.search(body):
        body = RATING_LINE.sub(lambda _m: line, body, count=1)
    else:   # right under the heading
        nl = body.find("\n")
        body = body + "\n" + line + "\n" if nl < 0 else body[:nl + 1] + line + "\n" + body[nl + 1:]
    return text[:start] + body + text[end:]


def write_rating_line(state_path, line) -> None:
    """Rewrite only the `- **Content rating:** ...` line of `## Table Settings`
    (S18, D35: the rating applies at once). Every other byte stays."""
    body, eol = _read(state_path)
    new = _rating_line_in(body, line)
    if new != body:
        _write(state_path, new, eol)


# ── a member's campaign copy (S18, D37) ─────────────────────────────────────

def sheet_stamp(path):
    """(mtime, hash) of a file as it is now: st_mtime_ns and the sha256 hex of its bytes."""
    path = pathlib.Path(path)
    raw = path.read_bytes()
    return str(path.stat().st_mtime_ns), hashlib.sha256(raw).hexdigest()


def write_sheet(path, text) -> None:
    """Write text to a character file with the file's own line ending,
    whatever the browser posted (CRLF or LF)."""
    path = pathlib.Path(path)
    eol = game.utf8io.detect_newline(path.read_bytes())
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    _write(path, text, eol)


# ── creating a campaign folder ──────────────────────────────────────────────

def _fill_state(text, *, name, ruleset, today):
    title = one_line(name) or "Untitled"
    text = re.sub(r"^# Campaign:.*$", lambda _m: f"# Campaign: {title}", text, count=1, flags=re.M)
    text = text.replace("**Created:** <date>", f"**Created:** {today.isoformat()}", 1)
    text = re.sub(r"\*\*Ruleset:\*\*[ \t]*\S+", lambda _m: f"**Ruleset:** {ruleset}", text, count=1)
    return text


def create_folder(folder, *, name, ruleset, difficulty, length, settings, today=None) -> pathlib.Path:
    """Make <campaigns>/<folder> from the templates, with the Table Settings
    written into state.md. FileExistsError (and nothing written) if it exists."""
    _check_folder(folder)
    base = game.campaigns_dir()
    target = base / folder
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    base.mkdir(parents=True, exist_ok=True)
    target.mkdir()   # raises FileExistsError if it appeared meanwhile
    try:
        templates = game.templates_dir()
        for fname in TEMPLATE_FILES:
            text = game.utf8io.read_text(templates / fname).replace("\r\n", "\n")
            if fname == "state.md":
                text = _fill_state(text, name=name, ruleset=ruleset,
                                   today=today or dt.date.today())
                text = _table_settings_in(text, dm_text(settings, ruleset, length))
                text = _flag_in(text, "difficulty", difficulty)
                text = _flag_in(text, "story_tone", "classic")
            _write(target / fname, text, "\n")
        (target / "characters").mkdir()
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target


# ── reading for the list page ───────────────────────────────────────────────

def party(campaign_path, member_names=()) -> list:
    """Members' names, then characters/*.md stems; each name once (any case)."""
    seen, out = set(), []

    def add(n):
        if isinstance(n, str) and n.strip() and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)

    for n in member_names or ():
        add(n)
    chars = pathlib.Path(campaign_path) / "characters"
    try:
        stems = sorted((p.stem for p in chars.glob("*.md") if p.is_file()), key=str.lower)
    except OSError:
        stems = []
    for n in stems:
        add(n)
    return out


_LAST = re.compile(r"\*\*Last session:\*\*[ \t]*([^*\r\n]*)")


def last_session(state_path):
    """The `**Last session:**` header value, or None when it's unset or unreadable."""
    try:
        text = game.utf8io.read_text(pathlib.Path(state_path))
    except (OSError, ValueError):
        return None
    m = _LAST.search(text)
    if not m:
        return None
    value = m.group(1).strip()
    return None if value in ("", "—", "-", "–") else value
