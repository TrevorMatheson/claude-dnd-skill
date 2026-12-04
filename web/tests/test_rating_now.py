"""S18 (first half): a content-rating change applies at once.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S18. Covers AC15 ("A rating
change reaches the DM at once, and other changes reach it at the next
session start") and D35 (rating). The fixtures and the fake game client are
S14's (test_rooms.py).

CONTRACT these tests assume (names are the plan's; the builder follows it)
==========================================================================

    POST /campaigns/<cid>   the existing settings save (S9), owner only, same
         form fields (tone, rating, focus, ...; csrf_token). When the saved
         rating differs from applied_settings["rating"]:
           - settings gets the whole form, as before;
           - applied_settings gets the new rating ONLY (every other applied
             value, e.g. tone, stays until the next Resume);
           - state.md's `## Table Settings` has only its
             "- **Content rating:** ..." line rewritten, to the line
             settings.dm_text writes for the new rating
             ("- **Content rating:** Kids — <RATING_RULES['kids']>"); every
             other byte of state.md stays, line endings included (CRLF stays
             CRLF, never "\\r\\r\\n");
           - when a session is active (Campaign.room_code is set), the game
             client's note(text) is called once with
             "Content rating is now Kids: no crude jokes, no gore, dark tone not allowed"
             and the page after the redirect says
             "the DM will see this before its next turn" (plan, "At once"
             means "with the DM's next input");
           - with no active session (never resumed, or ended), there is no
             note, but state.md and applied_settings still change.
         When the game can't be reached for the note (GameError), the save
         still succeeds and state.md still has the new rating.
         Saving without a rating change sends no note.
"""
import re

import pytest

from conftest import dispose_app  # noqa: F401  (the fixtures below need conftest)
from test_rooms import (FakeGame, _campaign, _end, _form, _one, _resumed, _save_settings,  # noqa: F401
                        _state, _text, _token, root, table)

KIDS_NOTE = "Content rating is now Kids: no crude jokes, no gore, dark tone not allowed"
RATING_LINE = re.compile(r"^- \*\*Content rating:\*\*.*$", re.M)


def _rating_line(text):
    found = RATING_LINE.findall(text.replace("\r\n", "\n"))
    assert len(found) == 1, f"expected one Content rating line, found {found}"
    return found[0]


def _kids_line():
    from talecast_web.campaigns import settings as st
    return f"- **Content rating:** Kids — {st.RATING_RULES['kids']}"


def _only_rating_line_changed(before, after):
    b, a = before.split("\n"), after.split("\n")
    assert len(b) == len(a), "a rating change must not add or remove state.md lines"
    diff = [(x, y) for x, y in zip(b, a) if x != y]
    assert len(diff) == 1, f"only the rating line may change; changed: {diff}"
    assert RATING_LINE.match(diff[0][1]), f"the changed line isn't the rating line: {diff[0]}"


# ── during a session ────────────────────────────────────────────────────────

def test_teen_to_kids_mid_session_reaches_state_md_at_once(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen", tone="serious")
    _resumed(app, host, camp)
    before = _state(root, camp)
    assert "Teen" in _rating_line(before)

    _save_settings(host, camp, rating="kids", tone="serious")

    after = _state(root, camp)
    assert _rating_line(after) == _kids_line(), "state.md must show Kids immediately"
    _only_rating_line_changed(before, after)


def test_teen_to_kids_sends_the_note_to_the_game(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen")
    _resumed(app, host, camp)
    _save_settings(host, camp, rating="kids")
    assert fake.ops("note") == [{"text": KIDS_NOTE}], \
        f"the game should get exactly the rating note, got {fake.ops('note')}"


def test_rating_is_in_settings_and_applied_settings(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host, rating="teen")
    _resumed(app, host, camp)
    _save_settings(host, camp, rating="kids")
    after = _one(app, camp.id)
    assert after.settings["rating"] == "kids"
    assert after.applied_settings["rating"] == "kids", \
        "the rating applies at once, so applied_settings holds it"


def test_tone_changed_with_the_rating_waits_for_resume(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen", tone="serious")
    _resumed(app, host, camp)
    before = _state(root, camp)
    assert "**Tone:** serious" in before

    _save_settings(host, camp, rating="kids", tone="lighthearted")

    after = _state(root, camp)
    assert _rating_line(after) == _kids_line()
    assert "**Tone:** serious" in after, "the tone must not reach state.md mid-session"
    assert "**Tone:** lighthearted" not in after
    _only_rating_line_changed(before, after)
    rec = _one(app, camp.id)
    assert rec.settings["tone"] == "lighthearted"
    assert rec.applied_settings["tone"] == "serious", "applied tone waits for Resume"

    assert _end(host, camp).status_code in (302, 303)
    _resumed(app, host, camp)
    resumed = _state(root, camp)
    assert "**Tone:** lighthearted" in resumed, "Resume applies the tone"
    assert _rating_line(resumed) == _kids_line()


def test_mid_session_rating_change_tells_the_host_when_it_lands(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host, rating="teen")
    _resumed(app, host, camp)
    token = _token(host, f"/campaigns/{camp.id}")
    resp = host.post(f"/campaigns/{camp.id}", data=dict(_form(rating="kids"), csrf_token=token),
                     follow_redirects=True)
    assert resp.status_code == 200, resp.status_code
    assert "the DM will see this before its next turn" in _text(resp)


def test_rating_rewrite_keeps_crlf(table, root):
    app, host = table["app"], table["host"]
    camp = _campaign(app, host, rating="teen")
    _resumed(app, host, camp)
    path = root / "campaigns" / camp.folder / "state.md"
    raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    path.write_bytes(raw)
    _save_settings(host, camp, rating="kids")
    out = path.read_bytes()
    assert b"\r\r\n" not in out
    assert out.count(b"\n") == out.count(b"\r\n"), "every line must keep its CRLF"
    _only_rating_line_changed(raw.decode("utf-8").replace("\r\n", "\n"),
                              out.decode("utf-8").replace("\r\n", "\n"))
    assert _rating_line(out.decode("utf-8")) == _kids_line()


def test_no_note_when_the_rating_is_unchanged(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen", tone="serious")
    _resumed(app, host, camp)
    before = _state(root, camp)
    _save_settings(host, camp, rating="teen", tone="lighthearted")
    assert fake.ops("note") == []
    assert _state(root, camp) == before


def test_game_unreachable_for_the_note_still_applies_the_rating(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen")
    _resumed(app, host, camp)
    from talecast_web import game

    def down(text):
        fake.calls.append(("note", {"text": text}))
        raise game.GameError("the game isn't reachable", unreachable=True)

    fake.note = down
    token = _token(host, f"/campaigns/{camp.id}")
    resp = host.post(f"/campaigns/{camp.id}", data=dict(_form(rating="kids"), csrf_token=token))
    assert resp.status_code in (302, 303), resp.status_code
    assert _rating_line(_state(root, camp)) == _kids_line()
    assert _one(app, camp.id).applied_settings["rating"] == "kids"


# ── with no session ─────────────────────────────────────────────────────────

def test_no_session_no_note_but_state_md_updates(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen")
    assert _one(app, camp.id).room_code is None
    before = _state(root, camp)
    _save_settings(host, camp, rating="kids")
    assert fake.ops("note") == [], "no session: nothing to tell the game"
    after = _state(root, camp)
    assert _rating_line(after) == _kids_line()
    _only_rating_line_changed(before, after)
    assert _one(app, camp.id).applied_settings["rating"] == "kids"


def test_ended_session_no_note_but_state_md_updates(table, root):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating="teen")
    _resumed(app, host, camp)
    assert _end(host, camp).status_code in (302, 303)
    _save_settings(host, camp, rating="kids")
    assert fake.ops("note") == []
    assert _rating_line(_state(root, camp)) == _kids_line()


@pytest.mark.parametrize("old,new,label", [("kids", "teen", "Teen"), ("teen", "adult", "Adult")])
def test_other_rating_changes_also_apply_at_once(table, root, old, new, label):
    app, host, fake = table["app"], table["host"], table["game"]
    camp = _campaign(app, host, rating=old, tone="serious")
    _resumed(app, host, camp)
    _save_settings(host, camp, rating=new, tone="serious")
    assert _rating_line(_state(root, camp)).startswith(f"- **Content rating:** {label} — ")
    notes = fake.ops("note")
    assert len(notes) == 1 and notes[0]["text"].startswith(f"Content rating is now {label}"), notes
