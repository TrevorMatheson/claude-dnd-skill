"""S8: the AI companion panel beside the creator.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S8. Covers AC6 (chips with
reasons, a tap fills only that field, no reply changes the character, every
chip valid for the ruleset), AC7 (claude missing or signed out: the panel says
why, the creator still works), D19, D20 (table-mate, campaign tone), D21 (one
swap-out interface, "thinking…", unavailable reasons).

CONTRACT these tests assume (the builder follows it)
====================================================

Package talecast_web.companion

  base.py
    @dataclass Reply(text: str, chips: list[dict])
        chips: [{"field": str, "value": scalar, "reason": str}, ...]
    class Companion:  reply(messages, context) -> Reply      (abstract)
    class CompanionUnavailable(Exception): .reason (str), also str(exc)

    messages: [{"role": "user" | "assistant", "content": str}, ...]
    context:  {"ruleset": "2024", "draft": <draft>, "options":
               rules.options(ruleset, draft), "tone": str | None}

  fake.py
    FakeCompanion(reply: Reply | None = None, unavailable: str | None = None)
        reply() returns `reply` as given (unfiltered) or raises
        CompanionUnavailable(unavailable). Every call is appended to
        .calls as (messages, context).

  cli.py
    CliCompanion(timeout=60, max_concurrent=3)
        Runs [shutil.which("claude"), "-p", ..., "--system-prompt", <system>,
        <prompt>] with subprocess.run(..., capture_output=True, text=True,
        encoding="utf-8", timeout=60) — called as the module attributes
        `subprocess.run` and `shutil.which`, so tests can patch them.
        The prompt holds the conversation (the latest user message text
        appears in it). stdout is the model's answer: a JSON object
        {"text": str, "chips": [...]}, possibly inside a ```json fence.
        Chips are returned raw; filtering is chips.py's job.
        Errors -> CompanionUnavailable(reason):
          which() is None or FileNotFoundError -> "claude isn't installed…"
          non-zero exit       -> the last non-empty stderr line (or, with no
                                 stderr, a reason naming the exit code)
          TimeoutExpired      -> "…took too long…"
          stdout not the JSON object above -> a short friendly reason (no
                                 traceback, no exception class name)
          a 4th call while 3 are running -> "…busy…" without starting a
                                 process; a slot is freed when a call ends,
                                 however it ends.

  chips.py
    filter_chips(ruleset, draft, chips) -> list[dict]
        Keeps a chip only when:
          - it is a dict with a non-empty string "reason";
          - its field is "name" (value: non-empty string, at most 60 chars),
            or a field of rules.options(ruleset, draft) other than "scores"
            and "increase" (those hold dicts, not one value);
          - its value is a single scalar, and is one of that field's allowed
            values, matched case-insensitively and returned in the canonical
            spelling ("dwarf" -> "Dwarf"). For a multi-pick field (pick > 1)
            the value is ONE allowed item; a list value is dropped.
        Order is kept. Each kept chip is exactly {"field", "value", "reason"}.

  prompts.py
    creator_system_prompt(ruleset, tone=None) -> str
        A friendly table-mate (not the narrator / not the DM), asks one or two
        questions at a time, answers ONLY with a JSON object with "text" and
        "chips" (each chip: field, value, reason), may suggest a name. Names
        the ruleset. When `tone` is given, the prompt contains it verbatim.

  app.extensions["talecast_companion"]: the backend picked by MYDM_COMPANION
  ("fake" -> FakeCompanion, "cli" -> CliCompanion). Tests swap it.

Route (blueprint with the same sign-in-then-CSRF guard as /characters):

  POST /companion/creator   JSON {"messages": [...], "draft": {...},
                                  "campaign_id": int (optional; S9)}
    signed out       -> 401 (or 302 to /signin); the backend is not called
    no CSRF header   -> 400
    messages not a non-empty list of {role, content}, or draft not a dict
                     -> 400 {"errors": [...]}
    reply            -> 200 {"text": str, "chips": filter_chips(...)}
                        (exactly those two keys; never a "draft" key)
    unavailable      -> 200 {"unavailable": reason}  (exactly that key)
    The ruleset outside a campaign is "2024"; context["tone"] is None.

Front end:
  /characters/new has an element with id="companion" (the panel) holding a
  <textarea> or <input> for the player's message, and loads
  static/site/companion.js. companion.js posts to /companion/creator, shows
  "thinking…" while waiting, and shows the "unavailable" reason.

  creator.js defines, at top level (column 0, outside the IIFE, using no
  helpers from inside it), a pure function

      function applyChip(draft, options, chip) {
      ...
      }

  It returns a NEW draft (the input is not mutated) that differs from the
  input in exactly chip.field, or null when the chip is not allowed (field
  not "name" and not in options, field "scores"/"increase", or value not in
  options[field].values). pick == 1: the field is set to the value. pick > 1:
  the chip ADDS one item — already present: the draft is returned unchanged
  (a copy); list shorter than pick: appended; list full: the oldest (first)
  item is dropped and the value appended. "name": set to the string.
  The panel applies a tapped chip with applyChip and then runs the same
  redraw / options refresh the form's own controls use.

Run from the worktree root:  python -m pytest web/tests/test_companion.py
"""
import copy
import itertools
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading

import pytest

from conftest import WEB_DIR, dispose_app, signup

RULESET = "2024"
PASSWORD = "correct horse battery staple"
NODE = shutil.which("node")
CREATOR_JS = WEB_DIR / "static" / "site" / "creator.js"
COMPANION_JS = WEB_DIR / "static" / "site" / "companion.js"

_n = itertools.count()


# ── helpers ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def rules():
    from talecast_web.creation import rules as r
    return r


def _draft(rules, cls="Fighter", species="Human", background="Soldier", name="Brannoc"):
    d = rules.defaults(RULESET, cls, species, background)
    d["name"] = name
    return d


def _meta_csrf(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]*)"', html)
    assert m and m.group(1), "no <meta name=\"csrf-token\"> with a token on the page"
    return m.group(1)


def _token(client):
    resp = client.get("/characters/new")
    assert resp.status_code == 200, f"GET /characters/new gave {resp.status_code}"
    return _meta_csrf(resp.get_data(as_text=True))


def _ask(client, payload, token=None):
    headers = {"X-CSRFToken": token if token is not None else _token(client)}
    return client.post("/companion/creator", json=payload, headers=headers)


def _msgs(text="A grumpy dwarf who used to be a baker."):
    return [{"role": "user", "content": text}]


def _chip(field, value, reason="Fits the idea."):
    return {"field": field, "value": value, "reason": reason}


@pytest.fixture
def signed_in(csrf_app, csrf_client):
    email = f"companion{next(_n)}@example.com"
    resp = signup(csrf_client, email, PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    return csrf_app, csrf_client


def _install_fake(app, **kw):
    from talecast_web.companion.fake import FakeCompanion
    fake = FakeCompanion(**kw)
    app.extensions["talecast_companion"] = fake
    return fake


def _reply(text, chips):
    from talecast_web.companion.base import Reply
    return Reply(text=text, chips=chips)


# ── base / fake / app wiring ─────────────────────────────────────────────────

def test_base_interface():
    from talecast_web.companion import base
    r = base.Reply(text="Hi", chips=[_chip("species", "Dwarf")])
    assert r.text == "Hi" and r.chips[0]["value"] == "Dwarf"
    assert callable(getattr(base.Companion, "reply", None))
    exc = base.CompanionUnavailable("busy, try again")
    assert isinstance(exc, Exception)
    assert exc.reason == "busy, try again"
    assert "busy" in str(exc)


def test_fake_backend_is_a_companion_and_records_calls():
    from talecast_web.companion.base import Companion, CompanionUnavailable
    from talecast_web.companion.fake import FakeCompanion
    fake = FakeCompanion(reply=_reply("Hello", []))
    assert isinstance(fake, Companion)
    ctx = {"ruleset": RULESET, "draft": {}, "options": {}, "tone": None}
    assert fake.reply(_msgs(), ctx).text == "Hello"
    assert fake.calls == [(_msgs(), ctx)]
    down = FakeCompanion(unavailable="claude isn't installed on this computer")
    with pytest.raises(CompanionUnavailable) as ei:
        down.reply(_msgs(), ctx)
    assert "isn't installed" in ei.value.reason


def test_config_picks_the_backend(make_app):
    from talecast_web.companion.cli import CliCompanion
    from talecast_web.companion.fake import FakeCompanion
    fake_app = make_app()   # conftest sets MYDM_COMPANION=fake
    cli_app = make_app(MYDM_COMPANION="cli")
    try:
        assert isinstance(fake_app.extensions.get("talecast_companion"), FakeCompanion)
        assert isinstance(cli_app.extensions.get("talecast_companion"), CliCompanion)
    finally:
        dispose_app(fake_app)
        dispose_app(cli_app)


# ── chips.py ─────────────────────────────────────────────────────────────────

def test_filter_drops_invalid_species(rules):
    from talecast_web.companion.chips import filter_chips
    d = _draft(rules)
    kept = filter_chips(RULESET, d, [
        _chip("species", "Dwarf"), _chip("class", "Wizard"), _chip("species", "Warforged")])
    assert kept == [_chip("species", "Dwarf"), _chip("class", "Wizard")]


def test_filter_drops_fields_the_creator_does_not_have(rules):
    from talecast_web.companion.chips import filter_chips
    d = _draft(rules)
    kept = filter_chips(RULESET, d, [
        _chip("alignment", "Lawful Good"), _chip("deity", "Moradin"),
        _chip("scores", {"STR": 15}), _chip("increase", {"STR": 2}),
        _chip("species", "Dwarf")])
    assert [c["field"] for c in kept] == ["species"]


def test_filter_multi_pick_accepts_one_allowed_item(rules):
    from talecast_web.companion.chips import filter_chips
    d = _draft(rules)
    opts = rules.options(RULESET, d)
    spec = opts["skills"]
    assert spec["pick"] > 1
    allowed = spec["values"][-1]
    outside = next(s for s in ("Arcana", "Religion", "Nature", "Stealth")
                   if s not in spec["values"])
    kept = filter_chips(RULESET, d, [
        _chip("skills", allowed),
        _chip("skills", outside),
        _chip("skills", spec["values"][:2]),     # a list: dropped
    ])
    assert kept == [_chip("skills", allowed)]


def test_filter_canonical_spelling_and_needs_a_reason(rules):
    from talecast_web.companion.chips import filter_chips
    d = _draft(rules)
    kept = filter_chips(RULESET, d, [
        _chip("species", "dwarf"),
        {"field": "class", "value": "Wizard"},          # no reason
        _chip("class", "Wizard", reason=""),            # empty reason
        "Species: Dwarf",                               # not a dict
    ])
    assert kept == [_chip("species", "Dwarf")]


def test_filter_name_chip(rules):
    from talecast_web.companion.chips import filter_chips
    d = _draft(rules)
    kept = filter_chips(RULESET, d, [
        _chip("name", "Thorga Flourbeard"), _chip("name", ""), _chip("name", "x" * 61)])
    assert kept == [_chip("name", "Thorga Flourbeard")]


def test_filter_is_relative_to_the_draft(rules):
    """Chips are checked against options() for the draft sent, so a Wizard's
    skill list differs from a Fighter's."""
    from talecast_web.companion.chips import filter_chips
    fighter = _draft(rules, cls="Fighter")
    wizard = _draft(rules, cls="Wizard")
    fs = set(rules.options(RULESET, fighter)["skills"]["values"])
    ws = set(rules.options(RULESET, wizard)["skills"]["values"])
    only_wizard = sorted(ws - fs)[0]
    assert filter_chips(RULESET, fighter, [_chip("skills", only_wizard)]) == []
    assert filter_chips(RULESET, wizard, [_chip("skills", only_wizard)]) == [_chip("skills", only_wizard)]


# ── POST /companion/creator ──────────────────────────────────────────────────

def test_three_chips_one_invalid_returns_two(signed_in, rules):
    app, client = signed_in
    fake = _install_fake(app, reply=_reply("A baker! What made them leave the ovens?", [
        _chip("species", "Dwarf", "Grumpy and sturdy."),
        _chip("background", "Soldier", "Maybe the bakery fed an army."),
        _chip("species", "Warforged", "Not in these rules."),
    ]))
    d = _draft(rules)
    resp = _ask(client, {"messages": _msgs(), "draft": d})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert set(body) == {"text", "chips"}
    assert body["text"] == "A baker! What made them leave the ovens?"
    assert body["chips"] == [
        _chip("species", "Dwarf", "Grumpy and sturdy."),
        _chip("background", "Soldier", "Maybe the bakery fed an army."),
    ]
    assert len(fake.calls) == 1


def test_reply_never_returns_or_changes_the_draft(signed_in, rules):
    app, client = signed_in
    fake = _install_fake(app, reply=_reply("Try a dwarf.", [_chip("species", "Dwarf")]))
    d = _draft(rules)
    sent = copy.deepcopy(d)
    body = _ask(client, {"messages": _msgs(), "draft": d}).get_json()
    assert "draft" not in body
    messages, context = fake.calls[-1]
    assert messages == _msgs()
    assert context["draft"] == sent, "the backend must see the draft as sent"
    assert context["ruleset"] == RULESET
    assert context["tone"] is None
    assert context["options"] == rules.options(RULESET, sent)
    assert d == sent


def test_unavailable_is_a_200_with_the_reason(signed_in, rules):
    app, client = signed_in
    _install_fake(app, unavailable="claude isn't installed on this computer")
    resp = _ask(client, {"messages": _msgs(), "draft": _draft(rules)})
    assert resp.status_code == 200
    assert resp.get_json() == {"unavailable": "claude isn't installed on this computer"}


def test_creator_still_saves_when_companion_unavailable(signed_in, rules):
    """AC7: the companion being down does not stop a hand-made save."""
    app, client = signed_in
    _install_fake(app, unavailable="busy, try again")
    token = _token(client)
    assert "unavailable" in _ask(client, {"messages": _msgs(), "draft": _draft(rules)}, token).get_json()
    resp = client.post("/characters", json={"draft": _draft(rules)}, headers={"X-CSRFToken": token})
    assert resp.status_code == 201, resp.get_data(as_text=True)


def test_signed_out_is_refused_and_backend_not_called(make_app, rules):
    app = make_app(WTF_CSRF_ENABLED=True)
    try:
        fake = _install_fake(app, reply=_reply("hi", []))
        resp = app.test_client().post("/companion/creator",
                                      json={"messages": _msgs(), "draft": _draft(rules)})
        assert resp.status_code in (302, 303, 401), resp.status_code
        assert fake.calls == []
    finally:
        dispose_app(app)


def test_needs_csrf(signed_in, rules):
    app, client = signed_in
    fake = _install_fake(app, reply=_reply("hi", []))
    resp = client.post("/companion/creator", json={"messages": _msgs(), "draft": _draft(rules)})
    assert resp.status_code == 400
    assert fake.calls == []


@pytest.mark.parametrize("payload", [
    {"draft": {}},                                            # no messages
    {"messages": [], "draft": {}},                            # empty
    {"messages": "hello", "draft": {}},                       # not a list
    {"messages": [{"role": "user"}], "draft": {}},            # no content
    {"messages": [{"role": "user", "content": "hi"}]},        # no draft
    {"messages": [{"role": "user", "content": "hi"}], "draft": "x"},
])
def test_bad_body_is_400(signed_in, payload):
    app, client = signed_in
    fake = _install_fake(app, reply=_reply("hi", []))
    resp = _ask(client, payload)
    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert "errors" in resp.get_json()
    assert fake.calls == []


def test_malformed_claude_output_is_unavailable_not_500(signed_in, rules, monkeypatch):
    from talecast_web.companion import cli
    app, client = signed_in
    monkeypatch.setattr(cli.shutil, "which", lambda name: "C:/bin/claude.cmd")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0] if a else k.get("args"), 0, stdout="Sure! How about a dwarf?", stderr=""))
    app.extensions["talecast_companion"] = cli.CliCompanion()
    resp = _ask(client, {"messages": _msgs(), "draft": _draft(rules)})
    assert resp.status_code == 200
    body = resp.get_json()
    assert set(body) == {"unavailable"} and body["unavailable"]


# ── cli.py ───────────────────────────────────────────────────────────────────

def _ctx(rules):
    d = _draft(rules)
    return {"ruleset": RULESET, "draft": d, "options": rules.options(RULESET, d), "tone": None}


def _completed(stdout="", stderr="", rc=0):
    return subprocess.CompletedProcess(["claude"], rc, stdout=stdout, stderr=stderr)


GOOD = json.dumps({"text": "What did they bake?",
                   "chips": [_chip("species", "Dwarf", "Grumpy and sturdy.")]})


@pytest.fixture
def cli_env(monkeypatch):
    """Patch shutil.which and subprocess.run inside companion/cli.py."""
    from talecast_web.companion import cli
    state = {"which": "C:/bin/claude.cmd", "run": lambda cmd, **kw: _completed(GOOD), "calls": []}
    monkeypatch.setattr(cli.shutil, "which", lambda name: state["which"])

    def run(cmd, *a, **kw):
        state["calls"].append((cmd, kw))
        return state["run"](cmd, **kw)

    monkeypatch.setattr(cli.subprocess, "run", run)
    return cli, state


def test_cli_good_reply(cli_env, rules):
    cli, state = cli_env
    r = cli.CliCompanion().reply(_msgs("a grumpy baker dwarf"), _ctx(rules))
    assert r.text == "What did they bake?"
    assert r.chips == [_chip("species", "Dwarf", "Grumpy and sturdy.")]
    cmd, kw = state["calls"][0]
    assert cmd[0] == "C:/bin/claude.cmd", "use shutil.which's path (Windows: claude.cmd)"
    assert "-p" in cmd and "--system-prompt" in cmd
    assert any("a grumpy baker dwarf" in str(part) for part in cmd), "the player's words reach claude"
    assert kw.get("timeout") == 60
    assert kw.get("capture_output") is True


def test_cli_reply_in_a_json_fence(cli_env, rules):
    cli, state = cli_env
    state["run"] = lambda cmd, **kw: _completed("Here you go:\n```json\n" + GOOD + "\n```\n")
    assert cli.CliCompanion().reply(_msgs(), _ctx(rules)).text == "What did they bake?"


def test_cli_not_on_path(cli_env, rules):
    cli, state = cli_env
    state["which"] = None
    with pytest.raises(cli.CompanionUnavailable) as ei:
        cli.CliCompanion().reply(_msgs(), _ctx(rules))
    assert re.search(r"claude isn.t installed", ei.value.reason, re.I), ei.value.reason
    assert state["calls"] == [], "no process is started when claude is not on PATH"


def test_cli_file_not_found(cli_env, rules):
    cli, state = cli_env

    def boom(cmd, **kw):
        raise FileNotFoundError(2, "No such file", cmd[0])

    state["run"] = boom
    with pytest.raises(cli.CompanionUnavailable) as ei:
        cli.CliCompanion().reply(_msgs(), _ctx(rules))
    assert re.search(r"claude isn.t installed", ei.value.reason, re.I), ei.value.reason


def test_cli_nonzero_exit_gives_last_stderr_line(cli_env, rules):
    cli, state = cli_env
    state["run"] = lambda cmd, **kw: _completed(
        stdout="", stderr="Starting up\nInvalid API key · Please run /login\n\n", rc=1)
    with pytest.raises(cli.CompanionUnavailable) as ei:
        cli.CliCompanion().reply(_msgs(), _ctx(rules))
    assert "Invalid API key · Please run /login" in ei.value.reason
    assert "Starting up" not in ei.value.reason


def test_cli_nonzero_exit_without_stderr_names_the_code(cli_env, rules):
    cli, state = cli_env
    state["run"] = lambda cmd, **kw: _completed(stdout="", stderr="", rc=7)
    with pytest.raises(cli.CompanionUnavailable) as ei:
        cli.CliCompanion().reply(_msgs(), _ctx(rules))
    assert "7" in ei.value.reason


def test_cli_timeout(cli_env, rules):
    cli, state = cli_env

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 60))

    state["run"] = slow
    with pytest.raises(cli.CompanionUnavailable) as ei:
        cli.CliCompanion().reply(_msgs(), _ctx(rules))
    assert "took too long" in ei.value.reason


@pytest.mark.parametrize("stdout", [
    "Sure! How about a dwarf?",
    "{not json",
    json.dumps(["text", "chips"]),
    json.dumps({"chips": []}),                     # no text
    json.dumps({"text": "hi", "chips": "Dwarf"}),  # chips not a list
    "",
])
def test_cli_malformed_output_is_a_friendly_reason(cli_env, rules, stdout):
    cli, state = cli_env
    state["run"] = lambda cmd, **kw: _completed(stdout)
    with pytest.raises(cli.CompanionUnavailable) as ei:
        cli.CliCompanion().reply(_msgs(), _ctx(rules))
    reason = ei.value.reason
    assert reason and len(reason) < 200
    for bad in ("Traceback", "JSONDecodeError", "KeyError", "TypeError", "Expecting"):
        assert bad not in reason, reason


def test_cli_fourth_concurrent_call_is_busy(cli_env, rules):
    cli, state = cli_env
    three_in = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    inside = {"n": 0}

    def held(cmd, **kw):
        with lock:
            inside["n"] += 1
            if inside["n"] == 3:
                three_in.set()
        release.wait(10)
        return _completed(GOOD)

    state["run"] = held
    comp = cli.CliCompanion()
    results = []
    threads = [threading.Thread(target=lambda: results.append(comp.reply(_msgs(), _ctx(rules))))
               for _ in range(3)]
    for t in threads:
        t.start()
    try:
        assert three_in.wait(10), "three calls never got going at once"
        started = len(state["calls"])
        with pytest.raises(cli.CompanionUnavailable) as ei:
            comp.reply(_msgs(), _ctx(rules))
        assert "busy" in ei.value.reason.lower()
        assert len(state["calls"]) == started, "a busy call must not start a process"
    finally:
        release.set()
        for t in threads:
            t.join(10)
    assert len(results) == 3
    state["run"] = lambda cmd, **kw: _completed(GOOD)
    assert comp.reply(_msgs(), _ctx(rules)).text == "What did they bake?", "slots free up after calls end"


def test_cli_failures_free_their_slots(cli_env, rules):
    cli, state = cli_env

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 60)

    state["run"] = slow
    comp = cli.CliCompanion()
    for _ in range(4):
        with pytest.raises(cli.CompanionUnavailable) as ei:
            comp.reply(_msgs(), _ctx(rules))
        assert "took too long" in ei.value.reason, "a failed call must release its slot"


# ── prompts.py ───────────────────────────────────────────────────────────────

def test_system_prompt_is_a_table_mate_asking_for_json():
    from talecast_web.companion.prompts import creator_system_prompt
    p = creator_system_prompt(RULESET)
    low = p.lower()
    assert re.search(r"table[- ]?mate", low), "D20: a friendly table-mate"
    assert re.search(r"not the (narrator|dungeon master|dm)", low), "D20: says it is not the narrator"
    assert not re.search(r"\byou are the (narrator|dungeon master|dm)\b", low)
    assert re.search(r"one or two questions", low), "D19: one or two questions at a time"
    assert "json" in low
    for key in ('"text"', '"chips"', '"field"', '"value"', '"reason"'):
        assert key in p, f"the prompt spells out the JSON key {key}"
    assert RULESET in p
    assert "name" in low and "backstory" in low, "D19: may suggest a name, personality and backstory"


def test_system_prompt_carries_the_campaign_tone():
    from talecast_web.companion.prompts import creator_system_prompt
    tone = "grim and gritty, with dark humour"
    assert tone in creator_system_prompt(RULESET, tone=tone)
    assert tone not in creator_system_prompt(RULESET)
    assert creator_system_prompt(RULESET, tone=None) == creator_system_prompt(RULESET)


# ── the page ─────────────────────────────────────────────────────────────────

def test_creator_page_has_the_panel_and_loads_companion_js(signed_in):
    app, client = signed_in
    html = client.get("/characters/new").get_data(as_text=True)
    m = re.search(r'<(\w+)[^>]*\bid="companion"[^>]*>', html)
    assert m, "no element with id=\"companion\" on the creator page"
    panel = html[m.start():]
    assert re.search(r"<textarea|<input", panel), "the panel needs a box for the player's message"
    assert re.search(r'<script[^>]+src="[^"]*site/companion\.js"', html), "companion.js not loaded"
    assert re.search(r'<script[^>]+src="[^"]*site/creator\.js"', html), "creator.js still loaded"


def test_companion_js_posts_shows_thinking_and_reasons():
    assert COMPANION_JS.exists(), f"{COMPANION_JS} missing"
    js = COMPANION_JS.read_text(encoding="utf-8")
    assert "/companion/creator" in js
    assert "thinking…" in js or "thinking\\u2026" in js, "D21: 'thinking…' while waiting"
    assert "unavailable" in js, "AC7: shows the unavailable reason"
    assert "applyChip" in js, "a tapped chip goes through creator.js applyChip"
    assert "X-CSRFToken" in js


# ── creator.js applyChip (node) ──────────────────────────────────────────────

_APPLY = re.compile(r"^function applyChip\(draft, options, chip\) \{.*?^\}", re.S | re.M)

_HARNESS = """
SLICE
const draft = DRAFT, options = OPTIONS, cases = CASES;
const out = cases.map(([d, chip]) => {
  const before = JSON.stringify(d);
  const r = applyChip(d, options, chip);
  return { result: r, mutated: JSON.stringify(d) !== before, same: r === d };
});
console.log(JSON.stringify(out));
"""


def _run_apply(rules, cases):
    src = CREATOR_JS.read_text(encoding="utf-8")
    m = _APPLY.search(src)
    assert m, ("creator.js has no top-level `function applyChip(draft, options, chip) {` "
               "closed by a `}` at column 0")
    d = _draft(rules)
    opts = rules.options(RULESET, d)
    js = (_HARNESS.replace("SLICE", m.group(0))
          .replace("DRAFT", json.dumps(d)).replace("OPTIONS", json.dumps(opts))
          .replace("CASES", json.dumps([[c[0] if c[0] is not None else d, c[1]] for c in cases])))
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "apply.js"
        p.write_text(js, encoding="utf-8")
        res = subprocess.run([NODE, str(p)], capture_output=True, text=True,
                             encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    return d, opts, json.loads(res.stdout.strip().splitlines()[-1])


def _diff(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_apply_chip_changes_exactly_one_field(rules):
    d0 = _draft(rules)
    opts = rules.options(RULESET, d0)
    skills = opts["skills"]["values"]
    have = list(d0["skills"])
    assert len(have) == opts["skills"]["pick"] == 2
    new_skill = next(s for s in skills if s not in have)
    short = dict(d0, skills=have[:1])
    cases = [
        (None, _chip("species", "Dwarf")),
        (None, _chip("name", "Thorga Flourbeard")),
        (None, _chip("skills", new_skill)),     # full list: oldest out, new in
        (short, _chip("skills", new_skill)),    # short list: appended
        (None, _chip("skills", have[0])),       # already there: unchanged
    ]
    d, _, out = _run_apply(rules, cases)

    for o in out:
        assert not o["mutated"], "applyChip must not mutate the draft it is given"
        assert not o["same"], "applyChip returns a new object"

    r = out[0]["result"]
    assert _diff(d, r) == ["species"] and r["species"] == "Dwarf"

    r = out[1]["result"]
    assert _diff(d, r) == ["name"] and r["name"] == "Thorga Flourbeard"

    r = out[2]["result"]
    assert _diff(d, r) == ["skills"]
    assert r["skills"] == [have[1], new_skill]

    r = out[3]["result"]
    assert _diff(short, r) == ["skills"]
    assert r["skills"] == [have[0], new_skill]

    r = out[4]["result"]
    assert _diff(d, r) == [], "a chip for a value already picked changes nothing"


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_apply_chip_refuses_what_the_options_do_not_allow(rules):
    cases = [
        (None, _chip("species", "Warforged")),
        (None, _chip("alignment", "Lawful Good")),
        (None, _chip("scores", {"STR": 15})),
        (None, _chip("increase", {"STR": 2})),
        (None, _chip("skills", "Definitely Not A Skill")),
    ]
    _, _, out = _run_apply(rules, cases)
    for (_, chip), o in zip(cases, out):
        assert o["result"] is None, f"{chip} should give null, got {o['result']}"
        assert not o["mutated"]
