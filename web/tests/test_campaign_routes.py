"""S9: the campaign pages — create, list, edit settings, delete, owner rules.

Contract: the docstring of web/tests/test_campaign_settings.py ("routes.py"
section). Plan S9 Done when, covered here:
  - Kids + dark gives 400.
  - Creating writes the record and the folder (state.md checked in
    test_campaign_files.py, and end to end here).
  - Non-owners get 403 on edit, delete and start.
  - The list shows the party (members plus characters/*.md) and the last
    session date (the **Last session:** header, else the record).
Plus: sign-in and CSRF on every POST, folder clash refusal, edits store
settings only (D35), delete keeps the folder and the page says so, and the
settings/check endpoint the page calls as the host types.
Every test runs against a scratch DND_CAMPAIGN_ROOT (tmp_path).
"""
import datetime as dt
import itertools
import re

import pytest
import sqlalchemy as sa

from conftest import csrf_from, dispose_app, signup

PASSWORD = "correct horse battery staple"
_n = itertools.count()


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "dnd"
    r.mkdir()
    monkeypatch.setenv("DND_CAMPAIGN_ROOT", str(r))
    return r


def _email():
    return f"host{next(_n)}@example.com"


def _user(app, client):
    email = _email()
    resp = signup(client, email, PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    from talecast_web.models import User
    with app.extensions["talecast_sessions"]() as s:
        return s.scalar(sa.select(User).where(User.email == email))


@pytest.fixture
def two_hosts(root, make_app):
    """CSRF on, two signed-up users each with a client."""
    app = make_app(WTF_CSRF_ENABLED=True)
    a, b = app.test_client(), app.test_client()
    ua, ub = _user(app, a), _user(app, b)
    yield app, (a, ua), (b, ub)
    dispose_app(app)


@pytest.fixture
def host(two_hosts):
    app, (a, ua), _ = two_hosts
    return app, a, ua


def _form(**over):
    data = {
        "name": "The Lost Mine", "difficulty": "hard", "length": "short", "ruleset": "2024",
        "tone": "serious", "focus": ["combat", "mystery"], "rating": "teen",
        "narrator": "bm_lewis", "setting": "pirates", "setting_custom": "",
        "mechanics": ["milestone", "inspiration", "flanking"],
        "other": "lots of talking animals", "response_who": "at_least",
        "response_n": "3", "response_limit": "120",
    }
    data.update(over)
    return data


def _token(client, path="/campaigns/new"):
    resp = client.get(path)
    assert resp.status_code == 200, f"GET {path} gave {resp.status_code}"
    html = resp.get_data(as_text=True)
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]+)"', html)
    return m.group(1) if m else csrf_from(html)


def _create(client, token=None, **over):
    data = _form(**over)
    data["csrf_token"] = token if token is not None else _token(client)
    return client.post("/campaigns", data=data)


def _campaigns(app):
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        return list(s.scalars(sa.select(Campaign).order_by(Campaign.id)))


def _one(app, cid):
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        return s.get(Campaign, cid)


def _created(app, client, **over):
    resp = _create(client, **over)
    assert resp.status_code in (302, 303), \
        f"create gave {resp.status_code}: {resp.get_data(as_text=True)[:400]}"
    camp = _campaigns(app)[-1]
    assert resp.headers["Location"].endswith(f"/campaigns/{camp.id}")
    return camp


def _folders(root):
    d = root / "campaigns"
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


def _signed_out_refused(resp):
    if resp.status_code in (302, 303):
        assert "/signin" in resp.headers["Location"]
    else:
        assert resp.status_code == 401, resp.status_code


# ── create (AC9) ────────────────────────────────────────────────────────────

def test_create_makes_the_record_and_the_folder(host, root):
    app, client, user = host
    camp = _created(app, client)
    assert camp.owner_id == user.id
    assert camp.name == "The Lost Mine"
    assert camp.folder == "The-Lost-Mine"
    assert (camp.difficulty, camp.length, camp.ruleset) == ("hard", "short", "2024")
    assert camp.imported is False
    from talecast_web.campaigns import settings as st
    expected = {
        "tone": "serious", "focus": ["combat", "mystery"], "rating": "teen",
        "narrator": "bm_lewis", "setting": "pirates", "setting_custom": "",
        "mechanics": ["milestone", "inspiration", "flanking"],
        "other": "lots of talking animals",
        "response": {"who": "at_least", "n": 3, "limit": 120},
    }
    assert camp.settings == expected
    assert camp.applied_settings == expected, "creating writes state.md, so it is applied"
    assert st.validate(camp.settings) == []

    folder = root / "campaigns" / "The-Lost-Mine"
    state = (folder / "state.md").read_text(encoding="utf-8")
    assert "**Ruleset:** 2024" in state
    assert st.dm_text(expected, "2024", length="short") in state
    assert "difficulty: hard" in state and "story_tone: classic" in state
    assert (folder / "characters").is_dir()


@pytest.mark.parametrize("length", ["one-shot", "short", "ongoing"])
@pytest.mark.parametrize("difficulty", ["easy", "standard", "hard", "deadly"])
def test_every_length_and_difficulty_is_accepted(host, root, length, difficulty):
    app, client, _ = host
    camp = _created(app, client, name=f"Run {length} {difficulty}", length=length,
                    difficulty=difficulty)
    assert (camp.length, camp.difficulty) == (length, difficulty)
    state = (root / "campaigns" / camp.folder / "state.md").read_text(encoding="utf-8")
    assert f"difficulty: {difficulty}" in state


def test_kids_and_dark_gives_400_and_creates_nothing(host, root):
    """Plan S9 Done when, verbatim; AC15."""
    app, client, _ = host
    resp = _create(client, rating="kids", tone="dark")
    assert resp.status_code == 400
    assert _campaigns(app) == []
    assert _folders(root) == []


@pytest.mark.parametrize("field,value", [
    ("name", ""), ("name", "   "), ("name", "!!!"),
    ("difficulty", "nightmare"), ("difficulty", ""),
    ("length", "epic"), ("length", "3-5"),
    ("ruleset", "2020"), ("ruleset", ""),
    ("tone", "grim"), ("rating", "pg"), ("narrator", "nobody"),
    ("setting", "space"), ("focus", ["combat", "cooking"]),
    ("mechanics", ["jetpacks"]), ("other", "x" * 1001),
    ("response_who", "some"), ("response_n", "0"), ("response_n", "9"),
    ("response_limit", "29"), ("response_limit", "301"), ("response_limit", "soon"),
])
def test_invalid_fields_give_400_and_create_nothing(host, root, field, value):
    app, client, _ = host
    resp = _create(client, **{field: value})
    assert resp.status_code == 400, f"{field}={value!r} gave {resp.status_code}"
    assert _campaigns(app) == []
    assert _folders(root) == []


def test_limit_off_is_accepted(host, root):
    app, client, _ = host
    camp = _created(app, client, response_limit="off", response_who="everyone")
    assert camp.settings["response"]["limit"] is None


def test_folder_clash_with_a_record_is_refused(host, root):
    app, client, _ = host
    _created(app, client, name="Lost Mine")
    state = root / "campaigns" / "Lost-Mine" / "state.md"
    before = state.read_bytes()
    resp = _create(client, name="Lost  Mine!")   # same folder name
    assert resp.status_code == 400
    assert "already" in resp.get_data(as_text=True).lower()
    assert len(_campaigns(app)) == 1
    assert state.read_bytes() == before


def test_folder_clash_with_another_owners_campaign_is_refused(two_hosts, root):
    app, (a, _), (b, _) = two_hosts
    _created(app, a, name="Shared Name")
    resp = _create(b, name="Shared Name")
    assert resp.status_code == 400
    assert len(_campaigns(app)) == 1


def test_folder_already_on_disk_is_refused_and_untouched(host, root):
    app, client, _ = host
    legacy = root / "campaigns" / "Old-Game"
    (legacy / "characters").mkdir(parents=True)
    (legacy / "state.md").write_text("# Campaign: Old Game\nmy saved game\n", encoding="utf-8")
    before = (legacy / "state.md").read_bytes()
    resp = _create(client, name="Old Game")
    assert resp.status_code == 400
    assert "already" in resp.get_data(as_text=True).lower()
    assert _campaigns(app) == []
    assert (legacy / "state.md").read_bytes() == before


# ── sign-in and CSRF on every POST ─────────────────────────────────────────

def test_signed_out_get_redirects_to_signin(root, client):
    for path in ("/campaigns", "/campaigns/new", "/campaigns/1"):
        resp = client.get(path)
        assert resp.status_code in (302, 303), path
        assert "/signin" in resp.headers["Location"], path


@pytest.mark.parametrize("path", ["/campaigns", "/campaigns/1", "/campaigns/1/delete",
                                  "/campaigns/1/start", "/campaigns/settings/check",
                                  "/campaigns/1/settings/check"])
def test_signed_out_post_is_refused(root, csrf_client, path):
    resp = csrf_client.post(path, data=_form())
    _signed_out_refused(resp)


def test_create_without_csrf_is_400(host, root):
    app, client, _ = host
    data = _form()
    resp = client.post("/campaigns", data=data)
    assert resp.status_code == 400
    assert _campaigns(app) == [] and _folders(root) == []


def test_edit_delete_start_without_csrf_are_400(host, root):
    app, client, _ = host
    camp = _created(app, client)
    for path, data in ((f"/campaigns/{camp.id}", _form(tone="silly")),
                       (f"/campaigns/{camp.id}/delete", {}),
                       (f"/campaigns/{camp.id}/start", {})):
        resp = client.post(path, data=data)
        assert resp.status_code == 400, f"{path} without CSRF gave {resp.status_code}"
    assert _one(app, camp.id) is not None
    assert _one(app, camp.id).settings["tone"] == "serious"


def test_settings_check_without_csrf_is_400(host, root):
    app, client, _ = host
    resp = client.post("/campaigns/settings/check",
                       json={"settings": {"rating": "kids", "other": "gore"}, "ruleset": "2024"})
    assert resp.status_code == 400


# ── owner rules (D8) ────────────────────────────────────────────────────────

def test_non_owner_gets_403_on_edit_delete_and_start(two_hosts, root):
    """Plan S9 Done when, verbatim."""
    app, (a, _), (b, _) = two_hosts
    camp = _created(app, a)
    token = _token(b)
    assert b.get(f"/campaigns/{camp.id}").status_code == 403
    resp = b.post(f"/campaigns/{camp.id}", data=dict(_form(tone="silly"), csrf_token=token))
    assert resp.status_code == 403
    resp = b.post(f"/campaigns/{camp.id}/delete", data={"csrf_token": token})
    assert resp.status_code == 403
    resp = b.post(f"/campaigns/{camp.id}/start", data={"csrf_token": token})
    assert resp.status_code == 403
    resp = b.post(f"/campaigns/{camp.id}/settings/check", json={"settings": {}},
                  headers={"X-CSRFToken": token})
    assert resp.status_code == 403
    still = _one(app, camp.id)
    assert still is not None and still.settings["tone"] == "serious"
    assert (root / "campaigns" / camp.folder / "state.md").is_file()


def test_owner_start_is_not_refused(host, root):
    app, client, _ = host
    camp = _created(app, client)
    resp = client.post(f"/campaigns/{camp.id}/start",
                       data={"csrf_token": _token(client, f"/campaigns/{camp.id}")})
    assert resp.status_code not in (400, 403, 404, 405), resp.status_code


def test_unknown_campaign_is_404(host, root):
    app, client, _ = host
    assert client.get("/campaigns/9999").status_code == 404
    resp = client.post("/campaigns/9999/delete", data={"csrf_token": _token(client)})
    assert resp.status_code == 404


def test_list_shows_only_my_campaigns(two_hosts, root):
    app, (a, _), (b, _) = two_hosts
    mine = _created(app, a, name="Alpha Quest")
    theirs = _created(app, b, name="Beta Quest")
    html = a.get("/campaigns").get_data(as_text=True)
    assert "Alpha Quest" in html and f"/campaigns/{mine.id}" in html
    assert "Beta Quest" not in html and f"/campaigns/{theirs.id}\"" not in html


# ── edits store settings only (D35) ─────────────────────────────────────────

def test_edit_stores_settings_only(host, root):
    app, client, _ = host
    camp = _created(app, client)
    state = root / "campaigns" / camp.folder / "state.md"
    before = state.read_bytes()
    applied = camp.applied_settings
    token = _token(client, f"/campaigns/{camp.id}")
    # The rating stays Teen here: since S18 a rating change applies at once (D35),
    # which test_rating_now.py covers. Every other setting waits for Resume.
    resp = client.post(f"/campaigns/{camp.id}",
                       data=dict(_form(tone="silly", other="talking frogs",
                                       response_limit="off"), csrf_token=token))
    assert resp.status_code in (302, 303), resp.status_code
    after = _one(app, camp.id)
    assert after.settings["tone"] == "silly"
    assert after.settings["other"] == "talking frogs"
    assert after.settings["response"]["limit"] is None
    assert after.applied_settings == applied, "applied at session start (S14), not on save"
    assert state.read_bytes() == before, "an edit must not write state.md (D35)"


def test_edit_kids_and_dark_gives_400_and_changes_nothing(host, root):
    app, client, _ = host
    camp = _created(app, client)
    token = _token(client, f"/campaigns/{camp.id}")
    resp = client.post(f"/campaigns/{camp.id}",
                       data=dict(_form(rating="kids", tone="dark"), csrf_token=token))
    assert resp.status_code == 400
    assert _one(app, camp.id).settings["tone"] == "serious"


def test_edit_page_is_filled_from_the_record(host, root):
    app, client, _ = host
    camp = _created(app, client, other="lots of talking animals")
    html = client.get(f"/campaigns/{camp.id}").get_data(as_text=True)
    assert "lots of talking animals" in html
    assert re.search(r'<option[^>]*value="serious"[^>]*selected|'
                     r'<option[^>]*selected[^>]*value="serious"|'
                     r'<input[^>]*value="serious"[^>]*checked|'
                     r'<input[^>]*checked[^>]*value="serious"', html), "tone not pre-selected"


# ── delete keeps the folder ─────────────────────────────────────────────────

def test_edit_page_says_the_folder_stays(host, root):
    app, client, _ = host
    camp = _created(app, client)
    html = client.get(f"/campaigns/{camp.id}").get_data(as_text=True)
    assert "stays on disk" in html
    assert camp.folder in html
    assert f'action="/campaigns/{camp.id}/delete"' in html


def test_delete_removes_the_record_and_keeps_the_folder(host, root):
    app, client, _ = host
    camp = _created(app, client)
    folder = root / "campaigns" / camp.folder
    snapshot = {p.relative_to(folder).as_posix(): p.read_bytes()
                for p in folder.rglob("*") if p.is_file()}
    resp = client.post(f"/campaigns/{camp.id}/delete",
                       data={"csrf_token": _token(client, f"/campaigns/{camp.id}")})
    assert resp.status_code in (302, 303)
    assert resp.headers["Location"].endswith("/campaigns")
    assert _one(app, camp.id) is None
    assert folder.is_dir()
    assert {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()} == snapshot
    assert (folder / "characters").is_dir()


# ── the list: party and last session (D10) ──────────────────────────────────

def test_list_shows_party_from_members_and_character_files(host, root):
    """Plan S9 Done when: the party is members plus characters/*.md."""
    app, client, user = host
    camp = _created(app, client, name="Party Time")
    chars = root / "campaigns" / camp.folder / "characters"
    for n in ("Havoc", "Brin"):
        (chars / f"{n}.md").write_text(f"# {n}\n", encoding="utf-8")
    from talecast_web.models import Character, Membership
    with app.extensions["talecast_sessions"]() as s:
        ch = Character(owner_user_id=user.id, name="Mira Quickfoot", data={})
        s.add(ch)
        s.commit()
        s.add(Membership(campaign_id=camp.id, character_id=ch.id, md_name="Mira"))
        s.commit()
    html = client.get("/campaigns").get_data(as_text=True)
    for name in ("Havoc", "Brin", "Mira"):
        assert name in html, f"{name} missing from the party on /campaigns"


def test_list_last_session_from_the_state_header(host, root):
    app, client, _ = host
    camp = _created(app, client, name="Header Date")
    state = root / "campaigns" / camp.folder / "state.md"
    text = state.read_text(encoding="utf-8")
    assert "**Last session:** —" in text
    state.write_text(text.replace("**Last session:** —", "**Last session:** 2026-11-20"),
                     encoding="utf-8")
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        c = s.get(Campaign, camp.id)
        c.last_session_at = dt.datetime(2025, 1, 2, tzinfo=dt.timezone.utc)
        s.commit()
    html = client.get("/campaigns").get_data(as_text=True)
    assert "2026-11-20" in html, "the header wins over the record"
    assert "2025-01-02" not in html


def test_list_last_session_falls_back_to_the_record(host, root):
    app, client, _ = host
    camp = _created(app, client, name="Record Date")
    from talecast_web.models import Campaign
    with app.extensions["talecast_sessions"]() as s:
        c = s.get(Campaign, camp.id)
        c.last_session_at = dt.datetime(2026, 10, 5, 20, 30, tzinfo=dt.timezone.utc)
        s.commit()
    html = client.get("/campaigns").get_data(as_text=True)
    assert "2026-10-05" in html


def test_list_survives_a_missing_folder(host, root):
    app, client, _ = host
    camp = _created(app, client, name="Gone Folder")
    import shutil
    shutil.rmtree(root / "campaigns" / camp.folder)
    resp = client.get("/campaigns")
    assert resp.status_code == 200
    assert "Gone Folder" in resp.get_data(as_text=True)


def test_list_links_to_new(host, root):
    app, client, _ = host
    html = client.get("/campaigns").get_data(as_text=True)
    assert 'href="/campaigns/new"' in html


# ── the new-campaign form ───────────────────────────────────────────────────

def _has_choice(html, name, value):
    return re.search(
        rf'name="{re.escape(name)}"[^>]*value="{re.escape(value)}"'
        rf'|value="{re.escape(value)}"[^>]*name="{re.escape(name)}"', html) or \
        re.search(rf'<select[^>]*name="{re.escape(name)}"[^>]*>(?:(?!</select>).)*'
                  rf'<option[^>]*value="{re.escape(value)}"', html, re.S)


def test_new_form_offers_every_allowed_value(host, root):
    app, client, _ = host
    html = client.get("/campaigns/new").get_data(as_text=True)
    from talecast_web import game  # noqa: F401
    import tts
    from talecast_web.campaigns import settings as st
    checks = [("difficulty", v) for v in ("easy", "standard", "hard", "deadly")]
    checks += [("length", v) for v in ("one-shot", "short", "ongoing")]
    checks += [("ruleset", v) for v in ("2014", "2024")]
    checks += [("tone", v) for v in st.TONES]
    checks += [("focus", v) for v in st.FOCUSES]
    checks += [("rating", v) for v in st.RATINGS]
    checks += [("setting", v) for v in st.SETTINGS]
    checks += [("mechanics", v) for v in st.MECHANICS]
    checks += [("response_who", v) for v in ("everyone", "at_least")]
    checks += [("narrator", v) for v in tts.KOKORO_VOICES]
    missing = [(n, v) for n, v in checks if not _has_choice(html, n, v)]
    assert not missing, f"choices missing from /campaigns/new: {missing}"
    for name in ("name", "setting_custom", "other", "response_n", "response_limit"):
        assert f'name="{name}"' in html, name
    for info in st.MECHANICS.values():
        assert info["explain"] in html, "each mechanic shows its one-line explanation"
    assert "/static/site/settings.js" in html


def test_new_form_preselects_the_defaults(host, root):
    app, client, _ = host
    html = client.get("/campaigns/new").get_data(as_text=True)

    def picked(name, value):
        return re.search(
            rf'<option[^>]*value="{value}"[^>]*selected|<option[^>]*selected[^>]*value="{value}"'
            rf'|<input[^>]*name="{name}"[^>]*value="{value}"[^>]*checked'
            rf'|<input[^>]*checked[^>]*name="{name}"[^>]*value="{value}"'
            rf'|<input[^>]*value="{value}"[^>]*name="{name}"[^>]*checked', html)

    assert picked("rating", "teen"), "Teen is the default rating (D30)"
    assert picked("mechanics", "milestone") and picked("mechanics", "inspiration"), \
        "milestone and inspiration ticked by default (D32)"
    assert not picked("mechanics", "flanking")
    assert picked("narrator", "bm_lewis"), "bm_lewis is the default narrator (D31)"
    assert picked("response_who", "everyone"), "everyone is the default (D34)"
    assert re.search(r'name="response_limit"[^>]*value="90"|value="90"[^>]*name="response_limit"'
                     r'|<option[^>]*value="90"[^>]*selected', html), "90 s default (D34)"


def test_settings_js_exists_and_calls_the_check_endpoint():
    from conftest import WEB_DIR
    js = WEB_DIR / "static" / "site" / "settings.js"
    assert js.is_file(), "web/static/site/settings.js is missing"
    text = js.read_text(encoding="utf-8")
    assert "settings/check" in text
    assert "X-CSRFToken" in text


# ── settings/check: warnings as the host types (D33, AC15) ─────────────────

def _check(client, payload, path="/campaigns/settings/check"):
    return client.post(path, json=payload, headers={"X-CSRFToken": _token(client)})


def test_check_warns_on_a_kids_clash(host, root):
    app, client, _ = host
    resp = _check(client, {"settings": {"rating": "kids", "other": "lots of gory fights"},
                           "ruleset": "2024"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert any("gore" in w.lower() for w in body["warnings"]), body
    assert body["errors"] == []


def test_check_clean_text_has_no_warnings(host, root):
    app, client, _ = host
    body = _check(client, {"settings": {"rating": "kids", "other": "talking animals"},
                           "ruleset": "2024"}).get_json()
    assert body == {"warnings": [], "errors": []}


def test_check_reports_kids_dark_as_an_error(host, root):
    app, client, _ = host
    body = _check(client, {"settings": {"rating": "kids", "tone": "dark"},
                           "ruleset": "2024"}).get_json()
    assert any(e["field"] == "tone" and e["code"] == "kids_dark" for e in body["errors"])


def test_check_ruleset_clash(host, root):
    app, client, _ = host
    body = _check(client, {"settings": {"other": "weapon mastery for all"},
                           "ruleset": "2014"}).get_json()
    assert any("2024" in w for w in body["warnings"])


def test_check_for_a_campaign_uses_its_ruleset(host, root):
    app, client, _ = host
    camp = _created(app, client, ruleset="2014")
    resp = _check(client, {"settings": {"other": "weapon mastery for all"}},
                  path=f"/campaigns/{camp.id}/settings/check")
    assert resp.status_code == 200
    assert any("2024" in w for w in resp.get_json()["warnings"])


def test_check_bad_body_is_400(host, root):
    app, client, _ = host
    token = _token(client)
    for payload in (None, [], {"settings": "nope"}, {"settings": {}, "ruleset": "1999"}):
        resp = client.post("/campaigns/settings/check", json=payload,
                           headers={"X-CSRFToken": token})
        assert resp.status_code == 400, payload


def test_check_writes_nothing(host, root):
    app, client, _ = host
    camp = _created(app, client)
    state = root / "campaigns" / camp.folder / "state.md"
    before = state.read_bytes()
    _check(client, {"settings": {"tone": "silly", "rating": "kids"}},
           path=f"/campaigns/{camp.id}/settings/check")
    assert state.read_bytes() == before
    assert _one(app, camp.id).settings["tone"] == "serious"
