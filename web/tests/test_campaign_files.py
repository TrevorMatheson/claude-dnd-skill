"""S9: campaign files — the folder, state.md's Table Settings and flags, SKILL.md.

Contract: the docstring of web/tests/test_campaign_settings.py ("files.py"
section). Plan S9 Done when, covered here:
  - Creating writes a folder whose state.md has `**Ruleset:** 2024`, every
    setting in `## Table Settings`, and `difficulty:` and `story_tone:
    classic`; it round-trips through paths.campaign_ruleset.
  - A CRLF state.md keeps CRLF after a section rewrite.
  - A SKILL.md text test finds the Table Settings rule and the precedence line.
Every test runs against a scratch DND_CAMPAIGN_ROOT (tmp_path), never
~/.claude/dnd.
"""
import datetime as dt
import pathlib
import re

import pytest

from conftest import REPO_ROOT

SKILL_DIR = REPO_ROOT / "skills" / "dnd"
PRECEDENCE = ("**Precedence:** content rating, then ruleset, then the picked options, "
              "then the table's own words.")


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A scratch data root; paths.campaigns_dir() follows DND_CAMPAIGN_ROOT."""
    r = tmp_path / "dnd"
    r.mkdir()
    monkeypatch.setenv("DND_CAMPAIGN_ROOT", str(r))
    return r


@pytest.fixture(scope="module")
def fl():
    from talecast_web.campaigns import files
    return files


@pytest.fixture(scope="module")
def st():
    from talecast_web.campaigns import settings
    return settings


def _settings(st, **over):
    s = st.defaults()
    s.update(dict(tone="serious", focus=["intrigue"], rating="kids", narrator="bm_george",
                  setting="city", mechanics=["milestone", "lingering_injuries"],
                  other="one of us is new, go easy on rules",
                  response={"who": "at_least", "n": 2, "limit": 60}))
    s.update(over)
    return s


def _section(text, heading):
    """The lines of a '## heading' section, heading excluded, up to the next '## '."""
    lines = text.replace("\r\n", "\n").split("\n")
    try:
        start = lines.index(heading)
    except ValueError:
        pytest.fail(f"no {heading!r} line in state.md")
    out = []
    for ln in lines[start + 1:]:
        if ln.startswith("## "):
            break
        out.append(ln)
    return out


# ── folder_name ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,folder", [
    ("The Lost Mine!", "The-Lost-Mine"),
    ("Lost Mine", "Lost-Mine"),
    ("  spaced   out  ", "spaced-out"),
    ("snake_case-ok", "snake_case-ok"),
    ("../../etc/passwd", "etcpasswd"),
    ("a/b\\c", "abc"),
    ("Café Noir", "Caf-Noir"),
    ("--Edge--", "Edge"),
])
def test_folder_name_sanitises(fl, name, folder):
    assert fl.folder_name(name) == folder


def test_folder_name_is_at_most_50_and_in_the_display_alphabet(fl):
    out = fl.folder_name("A very long campaign name " * 5)
    assert len(out) <= 50
    assert re.fullmatch(r"[A-Za-z0-9_-]+", out)


@pytest.mark.parametrize("name", ["", "   ", "!!!", "../..", "—"])
def test_folder_name_with_nothing_usable_is_refused(fl, name):
    with pytest.raises(ValueError):
        fl.folder_name(name)


# ── create_folder ───────────────────────────────────────────────────────────

def _create(fl, st, folder="Lost-Mine", ruleset="2024", **kw):
    args = dict(name="The Lost Mine", ruleset=ruleset, difficulty="hard", length="one-shot",
                settings=_settings(st), today=dt.date(2026, 12, 1))
    args.update(kw)
    return fl.create_folder(folder, **args)


def test_create_writes_the_folder_under_the_data_root(fl, st, root):
    path = _create(fl, st)
    assert pathlib.Path(path).resolve() == (root / "campaigns" / "Lost-Mine").resolve()
    for name in ("state.md", "world.md", "npcs.md", "session-log.md"):
        assert (path / name).is_file(), f"{name} not copied from templates/"
    assert (path / "characters").is_dir()
    assert not (REPO_ROOT / "campaigns").exists()


def test_created_state_md_header_and_table_settings(fl, st, root):
    """Plan S9 Done when: Ruleset 2024, every setting in ## Table Settings,
    difficulty and story_tone: classic."""
    path = _create(fl, st)
    raw = (path / "state.md").read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert text.splitlines()[0] == "# Campaign: The Lost Mine"
    assert "**Ruleset:** 2024" in text
    assert "**Created:** 2026-12-01" in text
    assert "**Session count:** 0" in text
    assert "<name>" not in text.split("## Current Situation")[0], "header placeholder left in"

    expected = st.dm_text(_settings(st), "2024", length="one-shot")
    assert expected in text, "## Table Settings must be dm_text(settings, ruleset, length)"
    assert text.count("## Table Settings") == 1
    assert text.index("## Table Settings") < text.index("## Current Situation")
    assert text.index("**Ruleset:**") < text.index("## Table Settings")

    body = "\n".join(_section(text, "## Table Settings"))
    assert PRECEDENCE in body
    low = body.lower()
    for bit in ("kids", "no crude", "no gore", "serious", "intrigue",
                st.SETTINGS["city"].lower(), st.MECHANICS["milestone"]["label"].lower(),
                st.MECHANICS["lingering_injuries"]["label"].lower(), "bm_george",
                "at least 2", "60 seconds", "one of us is new", "one-shot", "2024"):
        assert bit in low, f"{bit!r} missing from ## Table Settings"


def test_created_state_md_session_flags(fl, st, root):
    path = _create(fl, st)
    flags = _section((path / "state.md").read_text(encoding="utf-8"), "## Session Flags")
    assert "difficulty: hard" in flags, flags
    assert "story_tone: classic" in flags, \
        "site-made campaigns get story_tone: classic so the Table Settings tone governs"
    assert not any(ln.startswith("story_tone: crawler") for ln in flags)


@pytest.mark.parametrize("ruleset", ["2014", "2024"])
def test_created_campaign_round_trips_through_paths(fl, st, root, ruleset):
    _create(fl, st, folder=f"Rt-{ruleset}", ruleset=ruleset)
    from talecast_web import game
    assert game.paths.campaign_ruleset(f"Rt-{ruleset}") == ruleset


def test_create_keeps_non_ascii_as_utf8(fl, st, root):
    path = _create(fl, st, folder="Cafe", name="Café Noir",
                   settings=_settings(st, other="dragón eggs — handle gently"))
    text = (path / "state.md").read_bytes().decode("utf-8")
    assert "# Campaign: Café Noir" in text
    assert "dragón eggs — handle gently" in text


def test_create_refuses_an_existing_folder_and_writes_nothing(fl, st, root):
    existing = root / "campaigns" / "Lost-Mine"
    existing.mkdir(parents=True)
    (existing / "state.md").write_text("# Campaign: old one\nkeep me\n", encoding="utf-8")
    before = (existing / "state.md").read_bytes()
    with pytest.raises(FileExistsError):
        _create(fl, st)
    assert (existing / "state.md").read_bytes() == before
    assert sorted(p.name for p in existing.iterdir()) == ["state.md"]


def test_create_refuses_an_existing_empty_folder(fl, st, root):
    (root / "campaigns" / "Lost-Mine").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        _create(fl, st)


@pytest.mark.parametrize("folder", ["../escape", "a/b", "has space", "", "..", "x" * 51])
def test_create_refuses_an_unsanitised_folder(fl, st, root, folder):
    with pytest.raises(ValueError):
        _create(fl, st, folder=folder)
    assert not (root.parent / "escape").exists()


# ── write_table_settings / set_flag keep line endings ───────────────────────

CRLF_STATE = (
    "# Campaign: Old\r\n"
    "**Created:** 2026-01-01  **Last session:** 2026-11-20  **Session count:** 4  "
    "**Ruleset:** 2014\r\n"
    "\r\n"
    "## Table Settings\r\n"
    "- **Tone:** silly\r\n"
    "- **The table's own words:** stale text\r\n"
    "\r\n"
    "## Current Situation\r\n"
    "- **Location:** Neverwinter — the Yawning Portal\r\n"
    "\r\n"
    "## Session Flags\r\n"
    "difficulty: easy\r\n"
    "story_tone: classic\r\n"
    "\r\n"
    "## DM Notes (hidden from players)\r\n"
    "secret stuff\r\n"
)


def _write(path, text):
    path.write_bytes(text.encode("utf-8"))


def test_crlf_state_keeps_crlf_after_a_section_rewrite(fl, st, tmp_path):
    """Plan S9 Done when, verbatim."""
    state = tmp_path / "state.md"
    _write(state, CRLF_STATE)
    new = st.dm_text(_settings(st), "2014", length="ongoing")
    fl.write_table_settings(state, new)
    raw = state.read_bytes()
    assert b"\r\r\n" not in raw
    assert raw.count(b"\n") == raw.count(b"\r\n"), "every line must still end CRLF"
    text = raw.decode("utf-8")
    assert "stale text" not in text
    assert text.count("## Table Settings") == 1
    assert new.replace("\n", "\r\n") in text
    assert "- **Location:** Neverwinter — the Yawning Portal\r\n" in text
    assert "secret stuff\r\n" in text
    assert text.index("## Table Settings") < text.index("## Current Situation")


def test_lf_state_stays_lf(fl, st, tmp_path):
    state = tmp_path / "state.md"
    _write(state, CRLF_STATE.replace("\r\n", "\n"))
    fl.write_table_settings(state, st.dm_text(_settings(st), "2014"))
    assert b"\r" not in state.read_bytes()


def test_write_table_settings_is_idempotent_and_touches_nothing_else(fl, st, tmp_path):
    state = tmp_path / "state.md"
    _write(state, CRLF_STATE)
    new = st.dm_text(_settings(st), "2014")
    fl.write_table_settings(state, new)
    once = state.read_bytes()
    fl.write_table_settings(state, new)
    assert state.read_bytes() == once
    old_rest = CRLF_STATE.split("## Current Situation", 1)[1]
    assert once.decode("utf-8").split("## Current Situation", 1)[1] == old_rest


def test_write_table_settings_inserts_when_missing(fl, st, tmp_path):
    state = tmp_path / "state.md"
    no_section = re.sub(r"## Table Settings\r\n.*?(?=## Current Situation)", "",
                        CRLF_STATE, flags=re.S)
    assert "## Table Settings" not in no_section
    _write(state, no_section)
    fl.write_table_settings(state, st.dm_text(_settings(st), "2014"))
    text = state.read_bytes().decode("utf-8")
    assert text.count("## Table Settings") == 1
    assert text.index("**Ruleset:**") < text.index("## Table Settings") \
        < text.index("## Current Situation")
    assert b"\r\r\n" not in state.read_bytes()


def test_set_flag_replaces_and_adds_keeping_crlf(fl, tmp_path):
    state = tmp_path / "state.md"
    _write(state, CRLF_STATE)
    fl.set_flag(state, "difficulty", "deadly")
    fl.set_flag(state, "pacing", "adventure")
    raw = state.read_bytes()
    assert b"\r\r\n" not in raw and raw.count(b"\n") == raw.count(b"\r\n")
    flags = _section(raw.decode("utf-8"), "## Session Flags")
    assert "difficulty: deadly" in flags and "difficulty: easy" not in flags
    assert sum(ln.startswith("difficulty:") for ln in flags) == 1
    assert "pacing: adventure" in flags
    assert "story_tone: classic" in flags


# ── party / last_session ────────────────────────────────────────────────────

def test_party_is_members_plus_character_files(fl, tmp_path):
    camp = tmp_path / "Camp"
    (camp / "characters").mkdir(parents=True)
    for n in ("Havoc", "Brin", "mira"):
        (camp / "characters" / f"{n}.md").write_text("# x\n", encoding="utf-8")
    (camp / "characters" / "notes.txt").write_text("not a sheet", encoding="utf-8")
    assert fl.party(camp, ["Mira", "Zed"]) == ["Mira", "Zed", "Brin", "Havoc"]
    assert fl.party(camp) == ["Brin", "Havoc", "mira"]


def test_party_with_no_characters_folder(fl, tmp_path):
    assert fl.party(tmp_path / "Nowhere", ["Solo"]) == ["Solo"]
    assert fl.party(tmp_path / "Nowhere") == []


def test_last_session(fl, tmp_path):
    state = tmp_path / "state.md"
    _write(state, CRLF_STATE)
    assert fl.last_session(state) == "2026-11-20"
    _write(state, "# Campaign: x\n**Created:** 2026-12-01  **Last session:** —  "
                  "**Session count:** 0  **Ruleset:** 2024\n")
    assert fl.last_session(state) is None
    _write(state, "# Campaign: x\nno header\n")
    assert fl.last_session(state) is None
    assert fl.last_session(tmp_path / "missing.md") is None


# ── SKILL.md / SKILL-commands.md text ───────────────────────────────────────

def _skill():
    return (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")


def _skill_section(text, title_re):
    m = re.search(rf"^(#+) [^\n]*{title_re}[^\n]*$", text, re.M)
    assert m, f"no heading matching {title_re!r}"
    level = len(m.group(1))
    rest = text[m.end():]
    end = re.search(rf"^#{{1,{level}}} ", rest, re.M)
    return rest[:end.start()] if end else rest


def test_skill_md_has_the_table_settings_rule():
    """Plan S9 Done when: a SKILL.md text test finds the Table Settings rule."""
    body = _skill_section(_skill(), "Table Settings")
    low = body.lower()
    assert "state.md" in low and "## table settings" in low
    assert "every" in low and "load" in low, "read ## Table Settings at every load"
    assert "obey" in low or "honor" in low or "follow" in low


def test_skill_md_has_the_precedence_line():
    """Content rating, then ruleset, then the picked options, then free text (D33)."""
    body = _skill_section(_skill(), "Table Settings")
    found = False
    for line in body.splitlines():
        low = line.lower()
        m = re.search(r"content rating.*ruleset.*option.*(own words|free text)", low)
        if m:
            found = True
            break
    assert found, "no single line giving rating > ruleset > options > the table's own words"


def test_skill_md_rating_wins_over_story_tone_and_style_notes():
    body = _skill_section(_skill(), "Table Settings")
    low = body.lower()
    assert "story tone" in low, "the Table Settings rule must rank the rating above ## Story Tone"
    assert re.search(r"(rating|kids)[^\n]*(above|over|overrides|beats|wins)[^\n]*story tone"
                     r"|story tone[^\n]*(below|under|yields)[^\n]*(rating|kids)", low), \
        "say in one line that the content rating wins over ## Story Tone"
    assert "dm style notes" in low, "the rating also sits above ## DM Style Notes (plan Risks)"


def test_skill_md_first_load_builds_the_world_from_table_settings():
    body = _skill_section(_skill(), "Table Settings")
    assert "Session count:** 0" in body or "Session count: 0" in body
    low = body.lower()
    assert "world.md" in low
    assert re.search(r"(without|don't|do not|never)[^\n]*ask[^\n]*tone", low), \
        "on first load, build the world without asking the tone questions"


def test_skill_md_story_tone_section_points_at_table_settings():
    body = _skill_section(_skill(), r"Story Tone")
    assert "Table Settings" in body, \
        "## Story Tone should say a campaign's Table Settings rating comes first"


def test_skill_commands_load_and_new_mention_table_settings():
    text = (SKILL_DIR / "SKILL-commands.md").read_text(encoding="utf-8")
    load = _skill_section(text, r"`/dm:dnd load")
    assert "Table Settings" in load, "/dm:dnd load must read ## Table Settings"
    new = _skill_section(text, r"`/dm:dnd new")
    assert "Table Settings" in new, "/dm:dnd new must point at Table Settings for site campaigns"
