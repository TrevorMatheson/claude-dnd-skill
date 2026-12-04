"""S18 (second half): the host edits a member's campaign copy.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S18. Covers AC20 ("The host
edits a member's character in a campaign, and only the campaign copy changes.
A non-host can't.") and D37 (the campaign copy as sheet text with a live
preview; the save is refused if the file changed since it was opened). The
fixtures and the fake game client are S14's (test_rooms.py).

CONTRACT these tests assume (names are the plan's; the builder follows it)
==========================================================================

"The host" is the campaign's owner. A member is a Membership row of the
campaign; its campaign copy is <campaigns>/<folder>/characters/<md_name>.md.

    GET  /campaigns/<cid>/members/<mid>   template campaigns/member.html,
         owner only (403 for anyone else signed in; 404 when <mid> isn't a
         Membership of <cid>). Inside <main>:
           - the sheet preview: <script src="/game-static/phone/sheet.js"> and
             an element with data-src="/campaigns/<cid>/members/<mid>/sheet.json"
             (the same pattern as characters/sheet.html);
           - a form that POSTs to /campaigns/<cid>/members/<mid> with
               <textarea name="text">  the copy's text, as on disk
               <input type="hidden" name="mtime" value="...">
               <input type="hidden" name="hash"  value="...">
               the csrf_token hidden field.
             mtime and hash are the file's as it was read for this page
             (suggested: st_mtime_ns and the sha256 hex of its bytes; the
             tests only echo them back or alter them).
         The live preview while typing is a browser check (verify).
    GET  /campaigns/<cid>/members/<mid>/sheet.json   owner only:
         game.sheet_parse(<the copy's text>).
    POST /campaigns/<cid>/members/<mid>   owner only (403 otherwise, nothing
         written). Fields text, mtime, hash, csrf_token.
           - mtime or hash differs from the file now: 409, body says
             "This sheet changed in play; reload", file untouched.
           - otherwise writes text to the copy with the file's original line
             endings (CRLF stays CRLF, LF stays LF, whatever the browser
             posted; never "\\r\\r\\n"), then 303 back to the member page.
         Nothing else changes: no other file under the data root, and never
         the account's Character row (its data JSON hashes the same).
    GET  /campaigns/<cid>   the campaign page links each member to
         /campaigns/<cid>/members/<mid>.
"""
import hashlib
import html as _html
import json
import os
import re

import sqlalchemy as sa

from conftest import dispose_app  # noqa: F401
from test_rooms import (FakeGame, _campaign, _char_file, _my_character, _resumed, _seat,  # noqa: F401
                        _text, _ticket_of, _token, _token_in, root, table)

STALE = "This sheet changed in play; reload"


# ── helpers ─────────────────────────────────────────────────────────────────

def _member(table, root, name="Brakka"):
    """The player joins the host's campaign with their own character.
    Returns (camp, membership id, copy path, Character id)."""
    app, host, player, up = table["app"], table["host"], table["player"], table["up"]
    camp = _campaign(app, host)
    char_id = _my_character(app, up.id, name)
    code = _resumed(app, host, camp)
    _ticket_of(_seat(player, code, character_id=str(char_id)))
    from talecast_web.models import Membership
    with app.extensions["talecast_sessions"]() as s:
        m = s.scalars(sa.select(Membership).where(Membership.campaign_id == camp.id,
                                                  Membership.md_name == name)).one()
        mid = m.id
    return camp, mid, _char_file(root, camp, name), char_id


def _url(camp, mid):
    return f"/campaigns/{camp.id}/members/{mid}"


def _form_of(html):
    """(text, mtime, hash, csrf) from the member page's edit form."""
    def hidden(name):
        m = (re.search(rf'<input[^>]*name="{name}"[^>]*value="([^"]*)"', html)
             or re.search(rf'<input[^>]*value="([^"]*)"[^>]*name="{name}"', html))
        assert m, f"no hidden {name} field on the member page"
        return _html.unescape(m.group(1))

    t = re.search(r'<textarea[^>]*name="text"[^>]*>(.*?)</textarea>', html, re.S)
    assert t, 'no <textarea name="text"> on the member page'
    text = _html.unescape(t.group(1))
    if text.startswith("\n"):       # HTML drops one newline right after <textarea>
        text = text[1:]
    return text, hidden("mtime"), hidden("hash"), _token_in(html)


def _open(client, camp, mid):
    resp = client.get(_url(camp, mid))
    assert resp.status_code == 200, f"GET member page gave {resp.status_code}"
    return _form_of(resp.get_data(as_text=True))


def _save(client, camp, mid, text, mtime, hsh, csrf):
    return client.post(_url(camp, mid), data={"text": text, "mtime": mtime, "hash": hsh,
                                              "csrf_token": csrf})


def _char_data_hash(app, char_id):
    from talecast_web.models import Character
    with app.extensions["talecast_sessions"]() as s:
        ch = s.get(Character, char_id)
        return hashlib.sha256(json.dumps([ch.name, ch.data], sort_keys=True,
                                         default=str).encode()).hexdigest()


def _tree(root):
    """{relative path: bytes} for every file under the data root but the
    runtime folder (the game's, not ours)."""
    out = {}
    for p in root.rglob("*"):
        if p.is_file() and ".runtime" not in p.relative_to(root).parts:
            out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


def _bump(path):
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


# ── the member page (D37) ───────────────────────────────────────────────────

def test_member_page_shows_the_copy_in_an_editor_and_a_preview(table, root):
    camp, mid, path, _ = _member(table, root)
    resp = table["host"].get(_url(camp, mid))
    assert resp.status_code == 200, resp.status_code
    html = resp.get_data(as_text=True)
    text, mtime, hsh, _ = _form_of(html)
    assert text.replace("\r\n", "\n") == path.read_text(encoding="utf-8").replace("\r\n", "\n"), \
        "the editor must hold the campaign copy's text"
    assert mtime and hsh
    assert '/game-static/phone/sheet.js' in html, "the preview uses the phone's sheet renderer"
    assert f'data-src="/campaigns/{camp.id}/members/{mid}/sheet.json"' in html


def test_member_page_shows_the_copy_not_the_account_character(table, root):
    camp, mid, path, _ = _member(table, root)
    edited = path.read_text(encoding="utf-8") + "\nLost an eye to the goblin king.\n"
    path.write_text(edited, encoding="utf-8")
    text, *_ = _open(table["host"], camp, mid)
    assert "Lost an eye to the goblin king." in text


def test_sheet_json_is_the_parsed_copy(table, root):
    camp, mid, path, _ = _member(table, root)
    resp = table["host"].get(_url(camp, mid) + "/sheet.json")
    assert resp.status_code == 200, resp.status_code
    from talecast_web import game
    assert resp.get_json() == json.loads(json.dumps(game.sheet_parse(
        path.read_text(encoding="utf-8"))))


def test_campaign_page_links_to_each_member(table, root):
    camp, mid, _, _ = _member(table, root)
    html = table["host"].get(f"/campaigns/{camp.id}").get_data(as_text=True)
    assert f'href="/campaigns/{camp.id}/members/{mid}"' in html


def test_member_of_another_campaign_is_404(table, root):
    app, host = table["app"], table["host"]
    camp, mid, _, _ = _member(table, root)
    other = _campaign(app, host, name="Another Quest")
    assert host.get(_url(camp, mid)).status_code == 200, "the member page itself must exist"
    assert host.get(f"/campaigns/{other.id}/members/{mid}").status_code == 404


# ── saving (AC20) ───────────────────────────────────────────────────────────

def test_host_edit_changes_the_md_only(table, root):
    app, host = table["app"], table["host"]
    camp, mid, path, char_id = _member(table, root)
    text, mtime, hsh, csrf = _open(host, camp, mid)
    tree_before = _tree(root)
    data_before = _char_data_hash(app, char_id)

    new_text = text.rstrip("\n") + "\nScar across the left cheek.\n"
    resp = _save(host, camp, mid, new_text, mtime, hsh, csrf)
    assert resp.status_code in (302, 303), \
        f"save gave {resp.status_code}: {_text(resp)[:300]}"
    assert resp.headers["Location"].endswith(_url(camp, mid))

    assert path.read_text(encoding="utf-8").replace("\r\n", "\n") == new_text
    tree_after = _tree(root)
    rel = path.relative_to(root).as_posix()
    changed = {k for k in set(tree_before) | set(tree_after)
               if tree_before.get(k) != tree_after.get(k)}
    assert changed == {rel}, f"only the campaign copy may change; changed: {sorted(changed)}"
    assert _char_data_hash(app, char_id) == data_before, \
        "the account's Character row must never be written (D12, D37)"


def test_host_edit_keeps_crlf(table, root):
    host = table["host"]
    camp, mid, path, _ = _member(table, root)
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    text, mtime, hsh, csrf = _open(host, camp, mid)
    new_text = text.replace("\r\n", "\n").rstrip("\n") + "\nOwes the ferryman a favour.\n"
    resp = _save(host, camp, mid, new_text, mtime, hsh, csrf)   # posted with "\n"
    assert resp.status_code in (302, 303), resp.status_code
    out = path.read_bytes()
    assert b"Owes the ferryman a favour.\r\n" in out
    assert b"\r\r\n" not in out
    assert out.count(b"\n") == out.count(b"\r\n"), "every line must keep its CRLF"


def test_host_edit_keeps_lf_when_the_browser_posts_crlf(table, root):
    host = table["host"]
    camp, mid, path, _ = _member(table, root)
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
    text, mtime, hsh, csrf = _open(host, camp, mid)
    posted = (text.rstrip("\n") + "\nSworn to the river god.\n").replace("\n", "\r\n")
    resp = _save(host, camp, mid, posted, mtime, hsh, csrf)    # browsers post CRLF
    assert resp.status_code in (302, 303), resp.status_code
    out = path.read_bytes()
    assert b"Sworn to the river god.\n" in out
    assert b"\r" not in out, "an LF file stays LF"


# ── who may edit ────────────────────────────────────────────────────────────

def test_non_owner_gets_403(table, root):
    host, player = table["host"], table["player"]
    camp, mid, path, _ = _member(table, root)
    text, mtime, hsh, _ = _open(host, camp, mid)
    before = path.read_bytes()

    assert player.get(_url(camp, mid)).status_code == 403
    assert player.get(_url(camp, mid) + "/sheet.json").status_code == 403
    csrf = _token(player)    # the player's own valid token
    resp = _save(player, camp, mid, text + "\nHacked.\n", mtime, hsh, csrf)
    assert resp.status_code == 403, resp.status_code
    assert path.read_bytes() == before


def test_signed_out_cannot_edit(table, root):
    app, host = table["app"], table["host"]
    camp, mid, path, _ = _member(table, root)
    text, mtime, hsh, _ = _open(host, camp, mid)
    before = path.read_bytes()
    anon = app.test_client()
    assert anon.get(_url(camp, mid)).status_code in (302, 401)
    resp = anon.post(_url(camp, mid), data={"text": "x", "mtime": mtime, "hash": hsh})
    assert resp.status_code in (400, 401, 403), resp.status_code
    assert path.read_bytes() == before


# ── the file changed in play (D37) ──────────────────────────────────────────

def test_file_changed_in_play_gives_409(table, root):
    host = table["host"]
    camp, mid, path, _ = _member(table, root)
    text, mtime, hsh, csrf = _open(host, camp, mid)
    in_play = path.read_text(encoding="utf-8") + "\nHP: 3 (took a crossbow bolt)\n"
    path.write_text(in_play, encoding="utf-8")
    _bump(path)
    played = path.read_bytes()

    resp = _save(host, camp, mid, text + "\nHost edit.\n", mtime, hsh, csrf)
    assert resp.status_code == 409, resp.status_code
    assert STALE in _text(resp)
    assert path.read_bytes() == played, "a refused save must not write"


def test_stale_mtime_alone_gives_409(table, root):
    host = table["host"]
    camp, mid, path, _ = _member(table, root)
    text, mtime, hsh, csrf = _open(host, camp, mid)
    before = path.read_bytes()
    resp = _save(host, camp, mid, text + "\nHost edit.\n", mtime + "1", hsh, csrf)
    assert resp.status_code == 409, resp.status_code
    assert STALE in _text(resp)
    assert path.read_bytes() == before


def test_stale_hash_alone_gives_409(table, root):
    host = table["host"]
    camp, mid, path, _ = _member(table, root)
    text, mtime, hsh, csrf = _open(host, camp, mid)
    before = path.read_bytes()
    bad = ("0" if not hsh.startswith("0") else "1") + hsh[1:]
    resp = _save(host, camp, mid, text + "\nHost edit.\n", mtime, bad, csrf)
    assert resp.status_code == 409, resp.status_code
    assert STALE in _text(resp)
    assert path.read_bytes() == before


def test_touched_but_same_bytes_gives_409(table, root):
    """Only the mtime moved (the game rewrote the same text): still refused."""
    host = table["host"]
    camp, mid, path, _ = _member(table, root)
    text, mtime, hsh, csrf = _open(host, camp, mid)
    _bump(path)
    before = path.read_bytes()
    resp = _save(host, camp, mid, text + "\nHost edit.\n", mtime, hsh, csrf)
    assert resp.status_code == 409, resp.status_code
    assert path.read_bytes() == before
