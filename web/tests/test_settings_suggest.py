"""S11: "Suggest ideas" for campaign settings (AC17, D32 suggest, D43 keys).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S11. Builds on S9's
settings schema (contract: the docstring of test_campaign_settings.py) and
S8/S8b's companion (backend_for, FakeCompanion, ApiCompanion).

PROPOSED INTERFACE (the builder follows it)
===========================================

--- POST /companion/settings (companion/routes.py) ----------------------------

Same guard as /companion/creator: signed out -> 401 (backend not called),
then CSRF via the X-CSRFToken header (400 without it).

    body  {"settings": {...partial settings dict, missing keys = defaults()},
           "ruleset": "2014" | "2024"}
    400   body not an object, "settings" not an object, or ruleset not in
          settings.RULESETS. The backend is not called.
    200   {"text": str, "chips": [{"field", "value", "reason"}, ...]}
          chips = filter_settings_chips(merged settings, reply.chips)
    200   {"unavailable": reason} when the backend raises
          CompanionUnavailable (MYDM_COMPANION=none gives
          companion.SETTINGS_MESSAGE).
    The backend is backend_for(app, current_user): an account with its own
    API key gets ApiCompanion on that key.
    It calls backend.reply(messages, context) once with
        messages = [{"role": "user", "content": <non-empty ask>}]
        context  = {"kind": "settings", "ruleset": <ruleset>,
                    "settings": <defaults() merged with the body's settings>}
    It never writes a campaign or a file.

--- companion/chips.py --------------------------------------------------------

    SETTINGS_CHIP_FIELDS = ("setting", "focus", "mechanics", "tone")
    filter_settings_chips(settings, chips) -> list
        Keeps a chip only when:
          - it is a dict with a non-blank str "reason";
          - "field" is one of SETTINGS_CHIP_FIELDS;
          - "value" is a str naming ONE allowed value for that field:
              setting:   a key of campaigns.settings.SETTINGS except "custom"
                         (a SETTINGS label is accepted too)
              focus:     one of FOCUSES
              mechanics: a key of MECHANICS (its label is accepted too)
              tone:      one of TONES; "dark" is dropped when
                         settings["rating"] == "kids" (D30, AC15)
        Values match case-insensitively and come back as the canonical key.
        The reason comes back stripped. Never raises on junk.

--- companion/prompts.py ------------------------------------------------------

    settings_system_prompt(ruleset) -> str
    settings_prompt(messages, context) -> str
        The user prompt lists the allowed values: every SETTINGS key but
        "custom", every FOCUSES, MECHANICS key and TONES value ("dark" left
        out under Kids), plus the current settings.
    ApiCompanion.reply uses these two (not the creator prompts) when
    context["kind"] == "settings".

--- web/static/site/settings.js (node test) ----------------------------------

    A top-level function, closed by "}" at column 0:

    function applySettingsChip(settings, chip) {
      ...
    }
        Pure: returns a NEW settings object, never mutates its argument.
          setting -> replaces settings.setting
          tone    -> replaces settings.tone; "dark" while rating is "kids"
                     returns null
          focus   -> appends the value to settings.focus (unchanged copy if
                     already there)
          mechanics -> appends to settings.mechanics (same rule)
        Any other field -> null. Every other key is left as it was.
    The page calls it when a chip is tapped and fills the form from it.

Run from the worktree root:
    python -m pytest web/tests/test_settings_suggest.py -q
"""
import itertools
import json
import pathlib
import re
import shutil
import subprocess
import tempfile

import pytest

from conftest import WEB_DIR, signup

PASSWORD = "correct horse battery staple"
NODE = shutil.which("node")
SETTINGS_JS = WEB_DIR / "static" / "site" / "settings.js"

_n = itertools.count()


# ── helpers ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def schema():
    from talecast_web.campaigns import settings as s
    return s


def _chip(field, value, reason="Fits your table."):
    return {"field": field, "value": value, "reason": reason}


def _reply(text, chips):
    from talecast_web.companion.base import Reply
    return Reply(text=text, chips=chips)


def _install_fake(app, **kw):
    from talecast_web.companion.fake import FakeCompanion
    fake = FakeCompanion(**kw)
    app.extensions["talecast_companion"] = fake
    return fake


def _meta_csrf(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]*)"', html)
    assert m and m.group(1), "no <meta name=\"csrf-token\"> with a token on the page"
    return m.group(1)


def _token(client):
    resp = client.get("/characters/new")
    assert resp.status_code == 200, f"GET /characters/new gave {resp.status_code}"
    return _meta_csrf(resp.get_data(as_text=True))


def _suggest(client, payload, token=None):
    headers = {"X-CSRFToken": token if token is not None else _token(client)}
    return client.post("/companion/settings", json=payload, headers=headers)


@pytest.fixture
def signed_in(csrf_app, csrf_client):
    resp = signup(csrf_client, f"suggest{next(_n)}@example.com", PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    return csrf_app, csrf_client


GOOD_CHIPS = [
    _chip("setting", "pirates", "You said you love the sea."),
    _chip("mechanics", "lingering_injuries", "Fights leave a mark."),
    _chip("focus", "exploration", "Lots of islands to find."),
    _chip("tone", "serious", "Stakes feel real."),
]


# ── filter_settings_chips (unit) ────────────────────────────────────────────

def test_filter_keeps_valid_chips_with_reasons(schema):
    from talecast_web.companion.chips import filter_settings_chips
    out = filter_settings_chips(schema.defaults(), GOOD_CHIPS)
    assert out == [dict(c, reason=c["reason"].strip()) for c in GOOD_CHIPS]


@pytest.mark.parametrize("chip", [
    _chip("rating", "adult"),              # not a suggestible field
    _chip("narrator", "bf_emma"),          # not a suggestible field
    _chip("other", "no spiders"),          # free text isn't suggested
    _chip("setting", "space opera"),       # not a SETTINGS key
    _chip("setting", "custom"),            # custom needs the host's own text
    _chip("focus", "baking"),              # not in FOCUSES
    _chip("mechanics", "free_feats"),      # not a MECHANICS key
    _chip("tone", "grimdark"),             # not in TONES
    _chip("tone", ["serious"]),            # not a string
    _chip("focus", ["combat", "mystery"]), # one value per chip
    _chip("setting", "pirates", ""),       # no reason
    _chip("setting", "pirates", "   "),    # blank reason
    {"field": "setting", "value": "pirates"},   # reason missing
    "setting: pirates",                    # not a dict
    None,
])
def test_filter_drops_invalid_field_or_value(schema, chip):
    from talecast_web.companion.chips import filter_settings_chips
    assert filter_settings_chips(schema.defaults(), [chip]) == []


def test_filter_never_raises_on_junk(schema):
    from talecast_web.companion.chips import filter_settings_chips
    for junk in (None, "chips", 3, {"field": "tone"}):
        assert filter_settings_chips(schema.defaults(), junk) == []


def test_filter_drops_dark_under_kids_only(schema):
    from talecast_web.companion.chips import filter_settings_chips
    kids = dict(schema.defaults(), rating="kids")
    teen = dict(schema.defaults(), rating="teen")
    dark = [_chip("tone", "dark", "Grim fits.")]
    assert filter_settings_chips(kids, dark) == []
    assert filter_settings_chips(kids, [_chip("tone", "DARK", "x")]) == []
    assert filter_settings_chips(teen, dark) == dark


def test_filter_canonical_spelling(schema):
    from talecast_web.companion.chips import filter_settings_chips
    label = schema.SETTINGS["pirates"]
    mech_label = schema.MECHANICS["flanking"]["label"]
    out = filter_settings_chips(schema.defaults(), [
        _chip("setting", "PIRATES"), _chip("setting", label),
        _chip("mechanics", mech_label), _chip("focus", "Mystery"),
        _chip("tone", " Silly "),
    ])
    assert [(c["field"], c["value"]) for c in out] == [
        ("setting", "pirates"), ("setting", "pirates"), ("mechanics", "flanking"),
        ("focus", "mystery"), ("tone", "silly")]


# ── prompts ──────────────────────────────────────────────────────────────────

def test_settings_prompt_lists_the_allowed_values(schema):
    from talecast_web.companion import prompts
    ctx = {"kind": "settings", "ruleset": "2024", "settings": schema.defaults()}
    text = prompts.settings_prompt([{"role": "user", "content": "Ideas?"}], ctx)
    for key in schema.SETTINGS:
        if key != "custom":
            assert key in text, f"setting {key!r} is not offered"
    for key in schema.MECHANICS:
        assert key in text, f"mechanic {key!r} is not offered"
    for v in schema.FOCUSES:
        assert v in text
    for v in schema.TONES:
        assert v in text
    system = prompts.settings_system_prompt("2024")
    assert "json" in system.lower() and "reason" in system.lower()


def test_settings_prompt_leaves_dark_out_under_kids(schema):
    from talecast_web.companion import prompts
    ctx = {"kind": "settings", "ruleset": "2024",
           "settings": dict(schema.defaults(), rating="kids", tone="silly")}
    text = prompts.settings_prompt([{"role": "user", "content": "Ideas?"}], ctx)
    allowed = [ln for ln in text.splitlines() if ln.lower().startswith("tone")]
    assert allowed, "no tone line in the allowed values"
    assert not any(re.search(r"\bdark\b", ln) for ln in allowed), \
        "Kids: 'dark' must not be offered as a tone"


# ── POST /companion/settings ────────────────────────────────────────────────

def test_fake_chips_come_back_with_reasons(signed_in, schema):
    app, client = signed_in
    fake = _install_fake(app, reply=_reply("Try a sea campaign.", GOOD_CHIPS))
    resp = _suggest(client, {"settings": {"rating": "teen"}, "ruleset": "2024"})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["text"] == "Try a sea campaign."
    assert body["chips"] == GOOD_CHIPS
    assert all(c["reason"] for c in body["chips"])
    assert len(fake.calls) == 1
    messages, context = fake.calls[0]
    assert context["kind"] == "settings"
    assert context["ruleset"] == "2024"
    assert context["settings"]["rating"] == "teen"
    assert context["settings"]["narrator"] == "bm_lewis", "missing keys are defaults()"
    assert messages and messages[-1]["role"] == "user" and messages[-1]["content"].strip()


def test_route_drops_invalid_chips(signed_in):
    app, client = signed_in
    _install_fake(app, reply=_reply("Ideas.", [
        _chip("setting", "pirates"), _chip("setting", "space opera"),
        _chip("weather", "rainy"), _chip("mechanics", "flanking")]))
    body = _suggest(client, {"settings": {}, "ruleset": "2014"}).get_json()
    assert [(c["field"], c["value"]) for c in body["chips"]] == [
        ("setting", "pirates"), ("mechanics", "flanking")]


def test_route_drops_dark_under_kids(signed_in):
    app, client = signed_in
    _install_fake(app, reply=_reply("Ideas.", [
        _chip("tone", "dark"), _chip("tone", "silly")]))
    body = _suggest(client, {"settings": {"rating": "kids"}, "ruleset": "2024"}).get_json()
    assert [(c["field"], c["value"]) for c in body["chips"]] == [("tone", "silly")]
    body = _suggest(client, {"settings": {"rating": "adult"}, "ruleset": "2024"}).get_json()
    assert ("tone", "dark") in [(c["field"], c["value"]) for c in body["chips"]]


def test_none_backend_gives_the_settings_message(signed_in):
    app, client = signed_in
    from talecast_web.companion import SETTINGS_MESSAGE, make_backend
    app.extensions["talecast_companion"] = make_backend("none")
    resp = _suggest(client, {"settings": {}, "ruleset": "2024"})
    assert resp.status_code == 200
    assert resp.get_json() == {"unavailable": SETTINGS_MESSAGE}


def test_unavailable_is_a_200_with_the_reason(signed_in):
    app, client = signed_in
    _install_fake(app, unavailable="The helper is resting.")
    resp = _suggest(client, {"settings": {}, "ruleset": "2024"})
    assert resp.status_code == 200
    assert resp.get_json() == {"unavailable": "The helper is resting."}


def test_route_uses_the_accounts_own_key(signed_in, schema):
    """backend_for: an account with a key gets ApiCompanion on that key, with
    the settings prompts, and its chips are filtered the same way."""
    from types import SimpleNamespace
    from conftest import form_token
    from talecast_web.companion import prompts
    app, client = signed_in
    server = _install_fake(app)
    app.extensions["talecast_key_check"] = lambda key: None
    key = "sk-ant-api03-" + "k" * 80 + "S11"
    resp = client.post("/account/api-key",
                       data={"csrf_token": form_token(client, "/account"), "api_key": key})
    assert resp.status_code in (302, 303), f"saving the key gave {resp.status_code}"

    answer = json.dumps({"text": "From your key.", "chips": [
        _chip("setting", "horror", "Creepy."), _chip("setting", "moon base", "No.")]})
    calls, keys = [], []

    def create(**kw):
        calls.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=answer)],
                               stop_reason="end_turn", stop_details=None,
                               model="claude-opus-5-5")

    client_obj = SimpleNamespace(messages=SimpleNamespace(create=create),
                                 beta=SimpleNamespace(messages=SimpleNamespace(create=create)),
                                 models=SimpleNamespace(list=lambda **kw: None))

    def factory(api_key):
        keys.append(api_key)
        return client_obj

    app.extensions["talecast_anthropic_client"] = factory
    resp = _suggest(client, {"settings": {"rating": "teen"}, "ruleset": "2014"})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body.get("text") == "From your key.", body
    assert body["chips"] == [_chip("setting", "horror", "Creepy.")]
    assert keys == [key], "the account's own key wasn't used"
    assert server.calls == [], "the server backend was used despite the account's key"
    assert len(calls) == 1
    assert calls[0]["system"] == prompts.settings_system_prompt("2014"), \
        "the API backend sent the creator prompt, not the settings prompt"


@pytest.mark.parametrize("payload", [
    [], "settings", {"ruleset": "2024"}, {"settings": [], "ruleset": "2024"},
    {"settings": "kids", "ruleset": "2024"}, {"settings": {}, "ruleset": "2019"},
    {"settings": {}},
])
def test_bad_body_is_400_and_backend_not_called(signed_in, payload):
    app, client = signed_in
    fake = _install_fake(app)
    resp = _suggest(client, payload)
    assert resp.status_code == 400, f"{payload!r} gave {resp.status_code}"
    assert fake.calls == []


def test_signed_out_is_401_and_backend_not_called(make_app):
    app = make_app()
    fake = _install_fake(app)
    resp = app.test_client().post("/companion/settings",
                                  json={"settings": {}, "ruleset": "2024"})
    assert resp.status_code == 401
    assert fake.calls == []


def test_needs_csrf(signed_in):
    app, client = signed_in
    fake = _install_fake(app)
    resp = client.post("/companion/settings", json={"settings": {}, "ruleset": "2024"})
    assert resp.status_code == 400
    assert fake.calls == []


def test_suggest_writes_no_campaign(signed_in, sandbox):
    app, client = signed_in
    _install_fake(app, reply=_reply("Ideas.", GOOD_CHIPS))
    camp_dir = sandbox["data_root"] / "campaigns"
    before = sorted(p.name for p in camp_dir.iterdir()) if camp_dir.exists() else []
    assert _suggest(client, {"settings": {}, "ruleset": "2024"}).status_code == 200
    after = sorted(p.name for p in camp_dir.iterdir()) if camp_dir.exists() else []
    assert before == after


# ── settings.js applySettingsChip (node) ────────────────────────────────────

def test_settings_js_has_suggest_and_apply():
    assert SETTINGS_JS.is_file(), "web/static/site/settings.js is missing (S9)"
    js = SETTINGS_JS.read_text(encoding="utf-8")
    assert "/companion/settings" in js, "settings.js doesn't call /companion/settings"
    assert "applySettingsChip" in js
    assert "X-CSRFToken" in js


_APPLY = re.compile(r"^function applySettingsChip\(settings, chip\) \{.*?^\}", re.S | re.M)

_HARNESS = """
SLICE
const cases = CASES;
const out = cases.map(([s, chip]) => {
  const before = JSON.stringify(s);
  const r = applySettingsChip(s, chip);
  return { result: r, mutated: JSON.stringify(s) !== before, same: r === s };
});
console.log(JSON.stringify(out));
"""


def _run_apply(cases):
    assert SETTINGS_JS.is_file(), "web/static/site/settings.js is missing (S9)"
    src = SETTINGS_JS.read_text(encoding="utf-8")
    m = _APPLY.search(src)
    assert m, ("settings.js has no top-level `function applySettingsChip(settings, chip) {` "
               "closed by a `}` at column 0")
    js = _HARNESS.replace("SLICE", m.group(0)).replace("CASES", json.dumps(cases))
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "apply.js"
        p.write_text(js, encoding="utf-8")
        res = subprocess.run([NODE, str(p)], capture_output=True, text=True,
                             encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def _diff(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_apply_settings_chip_changes_exactly_one_field(schema):
    s = schema.defaults()
    s["focus"] = ["combat"]
    s["mechanics"] = ["milestone", "inspiration"]
    cases = [
        [s, _chip("setting", "pirates")],
        [s, _chip("tone", "serious")],
        [s, _chip("focus", "mystery")],
        [s, _chip("mechanics", "flanking")],
        [s, _chip("focus", "combat")],          # already there
        [s, _chip("mechanics", "milestone")],   # already there
    ]
    out = _run_apply(cases)
    for o in out:
        assert not o["mutated"], "applySettingsChip must not mutate the settings it is given"
        assert not o["same"], "applySettingsChip returns a new object"

    r = out[0]["result"]
    assert _diff(s, r) == ["setting"] and r["setting"] == "pirates"
    r = out[1]["result"]
    assert _diff(s, r) == ["tone"] and r["tone"] == "serious"
    r = out[2]["result"]
    assert _diff(s, r) == ["focus"] and r["focus"] == ["combat", "mystery"]
    r = out[3]["result"]
    assert _diff(s, r) == ["mechanics"]
    assert r["mechanics"] == ["milestone", "inspiration", "flanking"]
    assert _diff(s, out[4]["result"]) == []
    assert _diff(s, out[5]["result"]) == []
    # the nested response rule is carried over untouched
    assert out[0]["result"]["response"] == s["response"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_apply_settings_chip_refuses_other_fields_and_dark_under_kids(schema):
    s = schema.defaults()
    kids = dict(s, rating="kids", tone="silly")
    cases = [
        [s, _chip("rating", "adult")],
        [s, _chip("narrator", "bf_emma")],
        [s, _chip("other", "no spiders")],
        [s, _chip("response", {"who": "everyone"})],
        [kids, _chip("tone", "dark")],
    ]
    out = _run_apply(cases)
    for (_, chip), o in zip(cases, out):
        assert o["result"] is None, f"{chip} should give null, got {o['result']}"
        assert not o["mutated"]
