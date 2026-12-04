"""S8b: bring your own Claude API key (spec D43).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S8b. Done when:
  - the key is stored encrypted (the raw key isn't in the DB file), the page
    shows only its last 4 characters, and Remove deletes it;
  - a key the check refuses isn't saved;
  - a signed-in user with a key gets the API backend; without one, they get
    MYDM_COMPANION;
  - `none` gives the Settings message;
  - each SDK error class maps to its plain reason (mocked client, no network);
  - saving needs a CSRF token and a sign-in.
D43 also: the key is never sent back to the browser, logged or written to a
character or campaign file; deleting the account deletes the key; at most 3
calls at once per account; claude-opus-5-5 (or MYDM_COMPANION_MODEL) at low
effort with the server-side refusal fallback on.

CONTRACT these tests assume (the builder follows it)
====================================================

Dependencies: `anthropic` and `cryptography` in web/requirements.txt.

talecast_web/secrets.py
    encrypt(app, text: str) -> bytes | str
    decrypt(app, blob) -> str        raises on a blob made with another key
    The key is app.config["MYDM_SECRETS_KEY"] (a Fernet key: urlsafe base64
    of 32 bytes; "MYDM_SECRETS_KEY" is added to config.ENV_KEYS so the env
    var reaches it). Without one, a key is generated once into
    <runtime_dir>/.mydm_secrets_key (game.runtime_dir()) and reused.

Storage: table `api_keys` (migration in web/migrations/versions/, model
    ApiKey in models.py):
      id, user_id (FK users.id ON DELETE CASCADE, unique: one key per
      account), secret (the encrypted key), last4, created_at.
    Saving again replaces the account's key.

Injectable hooks on app.extensions (tests never touch the network):
    app.extensions["talecast_anthropic_client"] = factory(api_key) -> client
        Default: anthropic.Anthropic(api_key=api_key). Used by the key check
        and by ApiCompanion built through backend_for().
    app.extensions["talecast_key_check"] = check(api_key) -> None, or raises
        ValueError(reason) to refuse. Default (when absent): call
        factory(api_key).models.list(); any exception refuses the key with
        reason companion.api.map_error(exc).reason.

Pages (blueprint in talecast_web/account.py):
    GET  /account                 sign-in required (302 to /signin when
                                  signed out). Shows the Settings page: a
                                  form with a hidden csrf_token and an
                                  `api_key` field. With a key saved it shows
                                  the last 4 characters only and a Remove
                                  form posting to /account/api-key/remove.
    POST /account/api-key         field api_key. Sign-in, then CSRF (400
                                  without a token). Runs the check; on
                                  success saves and redirects (302/303) to
                                  /account. Refused: 400, the page shows the
                                  reason, nothing is saved, and the typed key
                                  is NOT put back into the form.
    POST /account/api-key/remove  sign-in + CSRF; deletes the key; redirects.
    base.html shows a link to /account for a signed-in user.
    The raw key never appears in any response body or log record.

Companion (talecast_web/companion/):
    __init__.py
      make_backend("none") -> a Companion whose reply() raises
          CompanionUnavailable(SETTINGS_MESSAGE) where
          SETTINGS_MESSAGE = "Add your Claude API key in Settings to use the helper."
      backend_for(app, user) -> Companion
          user: Flask-Login's current_user (has .id, a str) or None/anonymous.
          Works outside a request. With a saved key: an ApiCompanion holding
          the decrypted key, built with app.extensions["talecast_anthropic_client"]
          when set. Otherwise app.extensions["talecast_companion"] (the
          MYDM_COMPANION backend; existing tests swap it).
      routes.py: POST /companion/creator uses backend_for(current_app,
          current_user) instead of app.extensions["talecast_companion"].
    api.py
      DEFAULT_MODEL = "claude-opus-5-5"
      ApiCompanion(api_key, *, client_factory=None, model=None, account=None)
          model: model or env MYDM_COMPANION_MODEL or DEFAULT_MODEL.
          account: key for the per-account limit; at most 3 replies run at
          once per account across ALL ApiCompanion instances (backend_for
          passes the user id). A 4th raises CompanionUnavailable whose reason
          contains "busy", without calling the client.
          reply() makes exactly one call, client.messages.create(**kw) or
          client.beta.messages.create(**kw) (the beta path is needed for the
          refusal fallback), with kw:
            model, max_tokens, system=prompts.creator_system_prompt(ruleset, tone),
            messages=[{"role": "user", "content": <prompts.creator_prompt(...)>}]
              (the latest player message text appears in it),
            output_config={"effort": "low", ...},
            fallbacks=<the server-side refusal fallback> (+ its beta),
            no thinking {"type": "disabled"} (a 400 on this model).
          The answer is the response's "text" blocks joined, read with
          cli.parse_reply (so garbled -> its friendly reason).
          stop_reason "refusal" -> CompanionUnavailable(REFUSED).
          Any exception from the client -> map_error(exc) is raised.
      map_error(exc) -> CompanionUnavailable with a plain reason:
          by `status_code` attribute (so any status error, SDK or not):
            401                         -> "Claude refused your API key. Check it in Settings."
            400 whose message/body says "credit balance", or 402,
            or body error type "billing_error"
                                        -> "Your Claude account is out of credit."
            429                         -> a reason containing "busy"
          anthropic.APIConnectionError (incl. APITimeoutError)
                                        -> "Couldn't reach Claude."
          The reason never contains the API key.
      REFUSED = "The helper can't help with that one."

Run from the worktree root:  python -m pytest web/tests/test_api_key.py
"""
import base64
import importlib
import itertools
import os
import re
import threading
import time
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from conftest import (DATA_ROOT, RUNTIME_DIR, dispose_app, form_token,
                      signed_in_user_id, signout, signup)

PASSWORD = "correct horse battery staple"
SETTINGS_MESSAGE = "Add your Claude API key in Settings to use the helper."
REFUSED_KEY = "Claude refused your API key. Check it in Settings."
NO_CREDIT = "Your Claude account is out of credit."
REFUSAL = "The helper can't help with that one."
NO_NETWORK = "Couldn't reach Claude."
CREDIT_MSG = ("Your credit balance is too low to access the Anthropic API. "
              "Please go to Plans & Billing to upgrade or purchase credits.")

_n = itertools.count()


def _new_key():
    """A realistic-looking key with a random body and a distinctive tail."""
    body = base64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("=")
    return f"sk-ant-api03-{body}Q{next(_n):03d}"


# ── fakes ────────────────────────────────────────────────────────────────────

class FakeStatusError(Exception):
    """Shaped like anthropic.APIStatusError, without needing the SDK."""

    def __init__(self, status, message, body=None):
        super().__init__(message)
        self.status_code = status
        self.message = message
        self.body = body


def _text_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking="", signature="x"),
                 SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason, stop_details=None, model="claude-opus-5-5")


GOOD_ANSWER = '{"text": "A dwarf baker! Why did they leave?", "chips": [' \
              '{"field": "species", "value": "Dwarf", "reason": "Sturdy."}]}'


class FakeClient:
    """messages.create, beta.messages.create and models.list, all recorded."""

    def __init__(self, response=None, error=None, list_error=None, gate=None):
        self.response = response if response is not None else _text_response(GOOD_ANSWER)
        self.error = error
        self.list_error = list_error
        self.gate = gate
        self.calls = []
        self.list_calls = 0
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(list=self._list)

    def _create(self, **kw):
        self.calls.append(kw)
        if self.gate is not None:
            self.gate.wait(5)
        if self.error is not None:
            raise self.error
        return self.response

    def _list(self, **kw):
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return SimpleNamespace(data=[SimpleNamespace(id="claude-opus-5-5")])


class FakeFactory:
    def __init__(self, client=None):
        self.client = client or FakeClient()
        self.keys = []

    def __call__(self, api_key):
        self.keys.append(api_key)
        return self.client


def _accept(key):
    return None


def _refuse(reason):
    def check(key):
        raise ValueError(reason)
    return check


# ── fixtures and helpers ─────────────────────────────────────────────────────

@pytest.fixture
def signed_in(csrf_app, csrf_client):
    """CSRF on, a fresh account, the key check stubbed to accept, a fake client."""
    email = f"apikey{next(_n)}@example.com"
    resp = signup(csrf_client, email, PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    csrf_app.extensions["talecast_key_check"] = _accept
    csrf_app.extensions["talecast_anthropic_client"] = FakeFactory()
    return csrf_app, csrf_client


def _save_key(client, key, token=None):
    token = token if token is not None else form_token(client, "/account")
    return client.post("/account/api-key", data={"csrf_token": token, "api_key": key})


def _remove_key(client):
    token = form_token(client, "/account")
    return client.post("/account/api-key/remove", data={"csrf_token": token})


def _account_page(client):
    resp = client.get("/account")
    assert resp.status_code == 200, f"GET /account gave {resp.status_code}"
    return resp.get_data(as_text=True)


def _user(client):
    uid = signed_in_user_id(client)
    assert uid, "not signed in"
    return SimpleNamespace(id=str(uid), is_authenticated=True, is_anonymous=False)


def _key_rows(app, user_id=None):
    sql = "SELECT * FROM api_keys"
    params = {}
    if user_id is not None:
        sql += " WHERE user_id = :uid"
        params["uid"] = int(user_id)
    with app.extensions["talecast_db"].connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text(sql), params)]


def _ctx():
    from talecast_web.creation import rules
    d = rules.defaults("2024", "Fighter", "Human", "Soldier")
    d["name"] = "Brannoc"
    return {"ruleset": "2024", "draft": d, "options": rules.options("2024", d),
            "tone": None}


def _msgs(text="A grumpy dwarf who used to be a baker."):
    return [{"role": "user", "content": text}]


def _meta_csrf(html):
    m = re.search(r'<meta[^>]*name="csrf-token"[^>]*content="([^"]*)"', html)
    assert m and m.group(1), "no csrf-token meta on the page"
    return m.group(1)


def _ask(client):
    from talecast_web.creation import rules
    token = _meta_csrf(client.get("/characters/new").get_data(as_text=True))
    d = rules.defaults("2024", "Fighter", "Human", "Soldier")
    return client.post("/companion/creator", json={"messages": _msgs(), "draft": d},
                       headers={"X-CSRFToken": token})


def _fernet_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


# ── secrets.py ───────────────────────────────────────────────────────────────

def test_secrets_round_trip_and_ciphertext_hides_the_key(make_app):
    from talecast_web import secrets as site_secrets
    app = make_app(MYDM_SECRETS_KEY=_fernet_key())
    try:
        key = _new_key()
        blob = site_secrets.encrypt(app, key)
        raw = blob.encode() if isinstance(blob, str) else bytes(blob)
        assert key.encode() not in raw
        assert key[-12:].encode() not in raw
        assert site_secrets.decrypt(app, blob) == key
    finally:
        dispose_app(app)


def test_secrets_key_from_config_is_used(make_app, tmp_path):
    from talecast_web import secrets as site_secrets
    shared = _fernet_key()
    a = make_app(MYDM_SECRETS_KEY=shared)
    b = make_app(MYDM_SECRETS_KEY=shared)
    c = make_app(MYDM_SECRETS_KEY=_fernet_key())
    try:
        blob = site_secrets.encrypt(a, "hello there")
        assert site_secrets.decrypt(b, blob) == "hello there"
        with pytest.raises(Exception):
            site_secrets.decrypt(c, blob)
    finally:
        for x in (a, b, c):
            dispose_app(x)


def test_secrets_env_var_reaches_config(make_app, monkeypatch):
    key = _fernet_key()
    monkeypatch.setenv("MYDM_SECRETS_KEY", key)
    app = make_app()
    try:
        assert app.config.get("MYDM_SECRETS_KEY") == key
    finally:
        dispose_app(app)


def test_secrets_key_file_made_once_in_runtime_dir(make_app):
    from talecast_web import secrets as site_secrets
    a = make_app()
    b = make_app()
    try:
        assert not a.config.get("MYDM_SECRETS_KEY")
        blob = site_secrets.encrypt(a, "kept between restarts")
        path = RUNTIME_DIR / ".mydm_secrets_key"
        assert path.is_file(), "no <runtime>/.mydm_secrets_key was written"
        first = path.read_bytes()
        assert site_secrets.decrypt(b, blob) == "kept between restarts"
        site_secrets.encrypt(b, "again")
        assert path.read_bytes() == first, "the key file was rewritten"
    finally:
        dispose_app(a)
        dispose_app(b)


# ── the Settings page: save, mask, remove ────────────────────────────────────

def test_account_page_needs_sign_in(csrf_client):
    resp = csrf_client.get("/account")
    assert resp.status_code in (302, 303, 401), resp.status_code
    if resp.status_code != 401:
        assert "/signin" in resp.headers["Location"]


def test_settings_link_in_the_header_when_signed_in(signed_in):
    app, client = signed_in
    html = client.get("/").get_data(as_text=True)
    assert re.search(r'href="/account"', html), "no Settings link to /account"


def test_account_page_has_a_key_form(signed_in):
    app, client = signed_in
    html = _account_page(client)
    assert 'name="api_key"' in html
    assert 'name="csrf_token"' in html
    assert "/account/api-key" in html


def test_save_shows_only_last_four(signed_in):
    app, client = signed_in
    key = _new_key()
    resp = _save_key(client, key)
    assert resp.status_code in (302, 303), resp.get_data(as_text=True)[:500]
    assert key not in resp.get_data(as_text=True)
    html = _account_page(client)
    assert key[-4:] in html, "the page doesn't show the key's last 4 characters"
    assert key not in html
    assert key[-8:] not in html, "the page shows more than the last 4 characters"
    assert key[:20] not in html
    assert "/account/api-key/remove" in html, "no Remove form"
    rows = _key_rows(app, signed_in_user_id(client))
    assert len(rows) == 1
    assert rows[0]["last4"] == key[-4:]


def test_raw_key_is_not_in_the_db_file(signed_in, db_path):
    app, client = signed_in
    key = _new_key()
    assert _save_key(client, key).status_code in (302, 303)
    dispose_app(app)
    for p in [db_path] + [db_path.with_name(db_path.name + s) for s in ("-wal", "-journal")]:
        if p.exists():
            data = p.read_bytes()
            assert key.encode() not in data, f"raw key found in {p.name}"
            assert key[13:40].encode() not in data, f"part of the raw key found in {p.name}"


def test_saved_key_decrypts_to_what_was_typed(signed_in):
    app, client = signed_in
    from talecast_web import secrets as site_secrets
    key = _new_key()
    _save_key(client, key)
    rows = _key_rows(app, signed_in_user_id(client))
    assert site_secrets.decrypt(app, rows[0]["secret"]) == key


def test_saving_again_replaces_the_key(signed_in):
    app, client = signed_in
    first, second = _new_key(), _new_key()
    _save_key(client, first)
    _save_key(client, second)
    rows = _key_rows(app, signed_in_user_id(client))
    assert len(rows) == 1
    assert rows[0]["last4"] == second[-4:]


def test_remove_deletes_the_key(signed_in):
    app, client = signed_in
    key = _new_key()
    _save_key(client, key)
    resp = _remove_key(client)
    assert resp.status_code in (302, 303), resp.status_code
    assert _key_rows(app, signed_in_user_id(client)) == []
    html = _account_page(client)
    assert "/account/api-key/remove" not in html


def test_key_is_trimmed_and_blank_is_refused(signed_in):
    app, client = signed_in
    resp = _save_key(client, "   ")
    assert resp.status_code == 400
    assert _key_rows(app, signed_in_user_id(client)) == []


# ── the key check ────────────────────────────────────────────────────────────

def test_refused_key_is_not_saved_and_the_page_says_why(signed_in):
    app, client = signed_in
    app.extensions["talecast_key_check"] = _refuse("That key was turned down by Claude.")
    key = _new_key()
    resp = _save_key(client, key)
    body = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert "That key was turned down by Claude." in body
    assert key not in body, "the refused key was sent back to the browser"
    assert _key_rows(app, signed_in_user_id(client)) == []


def test_check_is_called_with_the_typed_key(signed_in):
    app, client = signed_in
    seen = []
    app.extensions["talecast_key_check"] = seen.append
    key = _new_key()
    _save_key(client, "  " + key + "  ")
    assert seen == [key]


def test_default_check_lists_models_with_the_key(signed_in):
    app, client = signed_in
    del app.extensions["talecast_key_check"]
    factory = FakeFactory()
    app.extensions["talecast_anthropic_client"] = factory
    key = _new_key()
    assert _save_key(client, key).status_code in (302, 303)
    assert factory.keys and factory.keys[-1] == key
    assert factory.client.list_calls == 1
    assert factory.client.calls == [], "the check must not spend tokens"


def test_default_check_refuses_a_401_with_plain_words(signed_in):
    app, client = signed_in
    del app.extensions["talecast_key_check"]
    app.extensions["talecast_anthropic_client"] = FakeFactory(FakeClient(
        list_error=FakeStatusError(401, "invalid x-api-key")))
    key = _new_key()
    resp = _save_key(client, key)
    assert resp.status_code == 400
    assert REFUSED_KEY in resp.get_data(as_text=True)
    assert _key_rows(app, signed_in_user_id(client)) == []


# ── sign-in and CSRF ─────────────────────────────────────────────────────────

def test_save_needs_csrf(signed_in):
    app, client = signed_in
    resp = client.post("/account/api-key", data={"api_key": _new_key()})
    assert resp.status_code == 400
    assert _key_rows(app, signed_in_user_id(client)) == []


def test_remove_needs_csrf(signed_in):
    app, client = signed_in
    _save_key(client, _new_key())
    resp = client.post("/account/api-key/remove", data={})
    assert resp.status_code == 400
    assert len(_key_rows(app, signed_in_user_id(client))) == 1


def test_save_needs_sign_in(csrf_app, csrf_client):
    csrf_app.extensions["talecast_key_check"] = _accept
    token = form_token(csrf_client, "/signin")
    resp = csrf_client.post("/account/api-key",
                            data={"csrf_token": token, "api_key": _new_key()})
    assert resp.status_code in (302, 303, 401), resp.status_code
    assert _key_rows(csrf_app) == []


def test_remove_needs_sign_in(csrf_app, csrf_client):
    token = form_token(csrf_client, "/signin")
    resp = csrf_client.post("/account/api-key/remove", data={"csrf_token": token})
    assert resp.status_code in (302, 303, 401), resp.status_code


# ── never sent back, logged or written to files ──────────────────────────────

def test_raw_key_never_in_a_response_or_log(signed_in, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    app, client = signed_in
    key = _new_key()
    bodies = [_save_key(client, key).get_data(as_text=True)]
    for path in ("/account", "/", "/characters", "/characters/new"):
        bodies.append(client.get(path).get_data(as_text=True))
    bodies.append(_ask(client).get_data(as_text=True))
    for b in bodies:
        assert key not in b
    assert key not in caplog.text


def test_raw_key_not_written_to_data_files(signed_in):
    app, client = signed_in
    key = _new_key()
    _save_key(client, key)
    _ask(client)
    for root in (DATA_ROOT, RUNTIME_DIR):
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file() and p.stat().st_size < 50_000_000:
                assert key.encode() not in p.read_bytes(), f"raw key found in {p}"


# ── account deletion ─────────────────────────────────────────────────────────

def test_api_keys_table_cascades_from_users(app):
    insp = sa.inspect(app.extensions["talecast_db"])
    assert "api_keys" in insp.get_table_names()
    fks = [fk for fk in insp.get_foreign_keys("api_keys") if fk["referred_table"] == "users"]
    assert fks, "api_keys has no foreign key to users"
    assert (fks[0].get("options") or {}).get("ondelete", "").upper() == "CASCADE"
    dispose_app(app)


def test_deleting_the_account_deletes_the_key(signed_in):
    app, client = signed_in
    _save_key(client, _new_key())
    uid = int(signed_in_user_id(client))
    assert len(_key_rows(app, uid)) == 1
    with app.extensions["talecast_db"].begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
    assert _key_rows(app, uid) == []


# ── backend choice ───────────────────────────────────────────────────────────

def test_backend_for_user_with_a_key_is_the_api_backend(signed_in):
    app, client = signed_in
    from talecast_web.companion import backend_for
    from talecast_web.companion.api import ApiCompanion
    key = _new_key()
    _save_key(client, key)
    factory = FakeFactory()
    app.extensions["talecast_anthropic_client"] = factory
    backend = backend_for(app, _user(client))
    assert isinstance(backend, ApiCompanion)
    backend.reply(_msgs(), _ctx())
    assert factory.keys == [key], "the API backend didn't use the account's own key"


def test_backend_for_user_without_a_key_is_the_server_backend(signed_in):
    app, client = signed_in
    from talecast_web.companion import backend_for
    from talecast_web.companion.fake import FakeCompanion
    server = FakeCompanion()
    app.extensions["talecast_companion"] = server
    assert backend_for(app, _user(client)) is server
    assert backend_for(app, None) is server


def test_backend_after_remove_is_the_server_backend(signed_in):
    app, client = signed_in
    from talecast_web.companion import backend_for
    _save_key(client, _new_key())
    _remove_key(client)
    assert backend_for(app, _user(client)) is app.extensions["talecast_companion"]


def test_route_uses_the_accounts_key(signed_in):
    app, client = signed_in
    from talecast_web.companion.fake import FakeCompanion
    server = FakeCompanion()
    app.extensions["talecast_companion"] = server
    key = _new_key()
    _save_key(client, key)
    factory = FakeFactory()
    app.extensions["talecast_anthropic_client"] = factory
    resp = _ask(client)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body.get("text") == "A dwarf baker! Why did they leave?", body
    assert body["chips"] == [{"field": "species", "value": "Dwarf", "reason": "Sturdy."}]
    assert factory.keys == [key]
    assert server.calls == [], "the server backend was used although the account has a key"


def test_route_without_a_key_uses_talecast_companion(signed_in):
    app, client = signed_in
    from talecast_web.companion.fake import FakeCompanion
    server = FakeCompanion()
    app.extensions["talecast_companion"] = server
    factory = FakeFactory()
    app.extensions["talecast_anthropic_client"] = factory
    resp = _ask(client)
    assert resp.status_code == 200 and "text" in resp.get_json()
    assert len(server.calls) == 1
    assert factory.client.calls == []


def test_keys_are_per_account(csrf_app):
    csrf_app.extensions["talecast_key_check"] = _accept
    from talecast_web.companion import backend_for
    from talecast_web.companion.api import ApiCompanion
    a, b = csrf_app.test_client(), csrf_app.test_client()
    signup(a, f"keya{next(_n)}@example.com", PASSWORD)
    signup(b, f"keyb{next(_n)}@example.com", PASSWORD)
    _save_key(a, _new_key())
    assert isinstance(backend_for(csrf_app, _user(a)), ApiCompanion)
    assert not isinstance(backend_for(csrf_app, _user(b)), ApiCompanion)
    assert "/account/api-key/remove" not in _account_page(b)


# ── MYDM_COMPANION=none ──────────────────────────────────────────────────────

def test_make_backend_none_says_add_a_key():
    from talecast_web.companion import make_backend
    from talecast_web.companion.base import Companion, CompanionUnavailable
    backend = make_backend("none")
    assert isinstance(backend, Companion)
    with pytest.raises(CompanionUnavailable) as ei:
        backend.reply(_msgs(), _ctx())
    assert ei.value.reason == SETTINGS_MESSAGE


def test_none_route_gives_the_settings_message(make_app):
    app = make_app(WTF_CSRF_ENABLED=True, MYDM_COMPANION="none")
    try:
        client = app.test_client()
        signup(client, f"none{next(_n)}@example.com", PASSWORD)
        resp = _ask(client)
        assert resp.status_code == 200
        assert resp.get_json() == {"unavailable": SETTINGS_MESSAGE}
    finally:
        dispose_app(app)


def test_none_with_a_key_uses_the_key(make_app):
    app = make_app(WTF_CSRF_ENABLED=True, MYDM_COMPANION="none")
    try:
        app.extensions["talecast_key_check"] = _accept
        factory = FakeFactory()
        app.extensions["talecast_anthropic_client"] = factory
        client = app.test_client()
        signup(client, f"nonekey{next(_n)}@example.com", PASSWORD)
        _save_key(client, _new_key())
        body = _ask(client).get_json()
        assert "text" in body, body
        assert len(factory.client.calls) == 1
    finally:
        dispose_app(app)


# ── ApiCompanion: the request ────────────────────────────────────────────────

def _api(client=None, **kw):
    from talecast_web.companion.api import ApiCompanion
    factory = FakeFactory(client)
    kw.setdefault("account", f"acct{next(_n)}")
    return ApiCompanion("sk-ant-test-key", client_factory=factory, **kw), factory


def test_api_request_shape(monkeypatch):
    monkeypatch.delenv("MYDM_COMPANION_MODEL", raising=False)
    from talecast_web.companion.prompts import creator_system_prompt
    backend, factory = _api()
    reply = backend.reply(_msgs("I want to play a grumpy baker."), _ctx())
    assert reply.text == "A dwarf baker! Why did they leave?"
    assert reply.chips == [{"field": "species", "value": "Dwarf", "reason": "Sturdy."}]
    assert len(factory.client.calls) == 1
    kw = factory.client.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert (kw.get("output_config") or {}).get("effort") == "low"
    assert kw.get("fallbacks"), "the server-side refusal fallback is not on"
    assert kw.get("thinking") != {"type": "disabled"}
    assert isinstance(kw.get("max_tokens"), int) and kw["max_tokens"] > 0
    system = kw["system"]
    if isinstance(system, list):
        system = "".join(b.get("text", "") for b in system)
    assert system == creator_system_prompt("2024", None)
    sent = repr(kw["messages"])
    assert "I want to play a grumpy baker." in sent
    assert "ALLOWED VALUES" in sent


def test_api_model_from_env(monkeypatch):
    monkeypatch.setenv("MYDM_COMPANION_MODEL", "claude-sonnet-5-5")
    backend, factory = _api()
    backend.reply(_msgs(), _ctx())
    assert factory.client.calls[0]["model"] == "claude-sonnet-5-5"


def test_api_garbled_answer_is_a_friendly_reason():
    from talecast_web.companion.base import CompanionUnavailable
    from talecast_web.companion.cli import GARBLED
    backend, _ = _api(FakeClient(response=_text_response("not json at all")))
    with pytest.raises(CompanionUnavailable) as ei:
        backend.reply(_msgs(), _ctx())
    assert ei.value.reason == GARBLED


def test_api_refusal_stop_reason():
    from talecast_web.companion.base import CompanionUnavailable
    refused = SimpleNamespace(
        content=[], stop_reason="refusal", model="claude-opus-5-5",
        stop_details=SimpleNamespace(type="refusal", category="cyber", explanation="no"))
    backend, _ = _api(FakeClient(response=refused))
    with pytest.raises(CompanionUnavailable) as ei:
        backend.reply(_msgs(), _ctx())
    assert ei.value.reason == REFUSAL


def test_api_at_most_three_at_once_per_account():
    from talecast_web.companion.api import ApiCompanion
    from talecast_web.companion.base import CompanionUnavailable
    gate = threading.Event()
    client = FakeClient(gate=gate)
    factory = FakeFactory(client)
    acct = f"busy{next(_n)}"
    threads = [threading.Thread(target=lambda: ApiCompanion(
        "k", client_factory=factory, account=acct).reply(_msgs(), _ctx())) for _ in range(3)]
    for t in threads:
        t.start()
    deadline = time.time() + 5
    while len(client.calls) < 3 and time.time() < deadline:
        time.sleep(0.01)
    try:
        assert len(client.calls) == 3
        with pytest.raises(CompanionUnavailable) as ei:
            ApiCompanion("k", client_factory=factory, account=acct).reply(_msgs(), _ctx())
        assert "busy" in ei.value.reason.lower()
        assert len(client.calls) == 3, "a 4th call reached Claude"
        other = FakeFactory()
        ApiCompanion("k2", client_factory=other, account=acct + "-other").reply(_msgs(), _ctx())
        assert len(other.client.calls) == 1, "another account was blocked"
    finally:
        gate.set()
        for t in threads:
            t.join(5)
    ApiCompanion("k", client_factory=factory, account=acct).reply(_msgs(), _ctx())
    assert len(client.calls) == 4, "a slot wasn't freed when a call ended"


def test_api_slot_freed_after_an_error():
    from talecast_web.companion.api import ApiCompanion
    from talecast_web.companion.base import CompanionUnavailable
    acct = f"err{next(_n)}"
    bad = FakeFactory(FakeClient(error=FakeStatusError(429, "rate limited")))
    for _ in range(5):
        with pytest.raises(CompanionUnavailable):
            ApiCompanion("k", client_factory=bad, account=acct).reply(_msgs(), _ctx())
    good = FakeFactory()
    ApiCompanion("k", client_factory=good, account=acct).reply(_msgs(), _ctx())
    assert len(good.client.calls) == 1


# ── map_error: plain words (SDK-free, by status code) ────────────────────────

@pytest.mark.parametrize("exc, expected", [
    (FakeStatusError(401, "invalid x-api-key",
                     {"type": "error", "error": {"type": "authentication_error",
                                                 "message": "invalid x-api-key"}}), REFUSED_KEY),
    (FakeStatusError(400, "Error code: 400 - " + CREDIT_MSG,
                     {"type": "error", "error": {"type": "invalid_request_error",
                                                 "message": CREDIT_MSG}}), NO_CREDIT),
    (FakeStatusError(402, "billing", {"type": "error", "error": {"type": "billing_error",
                                                                 "message": "Payment required"}}),
     NO_CREDIT),
])
def test_map_error_by_status(exc, expected):
    from talecast_web.companion.api import map_error
    from talecast_web.companion.base import CompanionUnavailable
    out = map_error(exc)
    assert isinstance(out, CompanionUnavailable)
    assert out.reason == expected


def test_map_error_rate_limit_is_busy():
    from talecast_web.companion.api import map_error
    out = map_error(FakeStatusError(429, "rate_limit_error"))
    assert "busy" in out.reason.lower()


def test_map_error_other_400_is_not_credit():
    from talecast_web.companion.api import map_error
    out = map_error(FakeStatusError(400, "messages: field required"))
    assert out.reason not in (NO_CREDIT, REFUSED_KEY)
    assert out.reason and "Traceback" not in out.reason


# ── the real SDK classes (need `anthropic` installed) ────────────────────────

def _sdk():
    anthropic = pytest.importorskip("anthropic")
    # anthropic 1.x+ is built on httpx2 (its own Timeout class lives in
    # `anthropic`); older SDKs re-export httpx's Timeout.
    try:
        httpmod = importlib.import_module("httpx2")
    except ImportError:
        httpmod = importlib.import_module(anthropic.Timeout.__module__.split(".")[0])
    req = httpmod.Request("POST", "https://api.anthropic.com/v1/messages")

    def status(cls, code, message, body=None):
        return cls(message, response=httpmod.Response(code, request=req), body=body)

    return anthropic, req, status


def test_sdk_errors_map_through_the_backend():
    anthropic, req, status = _sdk()
    from talecast_web.companion.base import CompanionUnavailable
    cases = [
        (status(anthropic.AuthenticationError, 401, "invalid x-api-key"), REFUSED_KEY),
        (status(anthropic.BadRequestError, 400, "Error code: 400 - " + CREDIT_MSG,
                {"type": "error", "error": {"type": "invalid_request_error",
                                            "message": CREDIT_MSG}}), NO_CREDIT),
        (status(anthropic.RateLimitError, 429, "rate_limit_error"), "busy"),
        (anthropic.APIConnectionError(request=req), NO_NETWORK),
        (anthropic.APITimeoutError(request=req), NO_NETWORK),
    ]
    for exc, expected in cases:
        backend, _ = _api(FakeClient(error=exc))
        with pytest.raises(CompanionUnavailable) as ei:
            backend.reply(_msgs(), _ctx())
        if expected == "busy":
            assert "busy" in ei.value.reason.lower(), (type(exc).__name__, ei.value.reason)
        else:
            assert ei.value.reason == expected, (type(exc).__name__, ei.value.reason)


def test_sdk_connection_error_maps_directly():
    anthropic, req, _ = _sdk()
    from talecast_web.companion.api import map_error
    assert map_error(anthropic.APIConnectionError(request=req)).reason == NO_NETWORK

