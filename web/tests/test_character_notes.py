"""S8 decision: optional personality and backstory beside the draft.

The creator has two optional boxes. They are saved in Character.data
["personality"] / ["backstory"] (not inside the rules draft, so
rules.validate() never sees them), shown on the sheet through render_md's
keywords, and the companion may suggest them as chips.

Run from the worktree root:  python -m pytest web/tests/test_character_notes.py
"""
import itertools
import json

import pytest
import sqlalchemy as sa

from conftest import signup

RULESET = "2024"
PASSWORD = "correct horse battery staple"
_n = itertools.count()


@pytest.fixture(scope="module")
def rules():
    from talecast_web.creation import rules as r
    return r


@pytest.fixture
def signed_in(csrf_app, csrf_client):
    resp = signup(csrf_client, f"notes{next(_n)}@example.com", PASSWORD)
    assert resp.status_code in (302, 303)
    html = csrf_client.get("/characters/new").get_data(as_text=True)
    token = html.split('name="csrf-token" content="', 1)[1].split('"', 1)[0]
    return csrf_app, csrf_client, token


def _draft(rules, name="Thorga Flourbeard"):
    d = rules.defaults(RULESET, "Fighter", "Dwarf", "Soldier")
    d["name"] = name
    return d


def _characters(app):
    from talecast_web.models import Character
    with app.extensions["talecast_sessions"]() as s:
        return list(s.scalars(sa.select(Character)))


def _save(client, token, body):
    return client.post("/characters", json=body, headers={"X-CSRFToken": token})


def test_creator_page_has_optional_personality_and_backstory(signed_in, rules):
    _, client, _ = signed_in
    html = client.get("/characters/new").get_data(as_text=True)
    assert f'name="personality" maxlength="{rules.PERSONALITY_MAX}"' in html
    assert f'name="backstory" rows="4" maxlength="{rules.BACKSTORY_MAX}"' in html


def test_save_keeps_notes_beside_the_draft_and_the_sheet_shows_them(signed_in, rules):
    app, client, token = signed_in
    draft = _draft(rules)
    resp = _save(client, token, {"draft": draft, "personality": "  Grumbles, then shares bread. ",
                                 "backstory": "Baked for a mountain hold until a dragon came."})
    assert resp.status_code == 201, resp.get_data(as_text=True)
    [ch] = _characters(app)
    assert ch.data["choices"] == draft, "the notes are not inside the draft"
    assert ch.data["personality"] == "Grumbles, then shares bread."
    assert ch.data["backstory"] == "Baked for a mountain hold until a dragon came."
    sheet = json.dumps(client.get(f"/characters/{ch.id}/sheet.json").get_json())
    assert "Baked for a mountain hold until a dragon came." in sheet
    assert "Grumbles, then shares bread." in sheet


def test_blank_notes_are_left_out(signed_in, rules):
    app, client, token = signed_in
    assert _save(client, token, {"draft": _draft(rules), "personality": "  ",
                                 "backstory": ""}).status_code == 201
    [ch] = _characters(app)
    assert "personality" not in ch.data and "backstory" not in ch.data


@pytest.mark.parametrize("key,value", [
    ("personality", "x" * 201),
    ("backstory", "x" * 1501),
    ("personality", ["not", "text"]),
    ("backstory", 7),
])
def test_bad_notes_are_refused_and_nothing_saved(signed_in, rules, key, value):
    app, client, token = signed_in
    resp = _save(client, token, {"draft": _draft(rules), key: value})
    assert resp.status_code == 400
    assert key in {e["field"] for e in resp.get_json()["errors"]}
    assert _characters(app) == []


def test_companion_may_suggest_personality_and_backstory(rules):
    from talecast_web.companion.chips import filter_chips
    d = _draft(rules)
    chip = lambda f, v: {"field": f, "value": v, "reason": "Fits."}   # noqa: E731
    kept = filter_chips(RULESET, d, [
        chip("personality", "Grumpy outside, kind inside."),
        chip("backstory", "Left the ovens after a dragon raid."),
        chip("personality", ""), chip("backstory", "x" * 1501),
        chip("personality", "x" * 201), chip("backstory", ["a list"]),
    ])
    assert kept == [chip("personality", "Grumpy outside, kind inside."),
                    chip("backstory", "Left the ovens after a dragon raid.")]


def test_companion_prompt_lists_the_allowed_values(rules):
    """Suggestions stay valid: the prompt carries each field's allowed values."""
    from talecast_web.companion.prompts import creator_prompt
    d = _draft(rules)
    opts = rules.options(RULESET, d)
    p = creator_prompt([{"role": "user", "content": "a baker"}],
                       {"ruleset": RULESET, "draft": d, "options": opts, "tone": None})
    for v in opts["species"]["values"] + opts["skills"]["values"]:
        assert v in p
    assert "Player: a baker" in p
