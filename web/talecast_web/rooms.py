"""Room codes and joining a game (plan S14; spec D6, D12, D22-D24, AC11, AC13).

* Codes are 4 letters from ALPHABET (no vowels, so no words), unique among
  the campaigns that have one set, matched in any case.
* `/join` takes a code; `/join/<CODE>` checks it in the database and with
  the game server (`GET /session`): a code the game no longer runs is
  cleared ("That code has ended"). Ended codes are remembered (EndedCode) so
  they keep saying so, until new_code issues the code again.
* A signed-out player signs in or joins as a guest (a name only, kept in the
  signed `mydm_guest` cookie).
* The pick list: "Back to your seat" first, then my characters, campaign
  characters nobody holds (characters/*.md, so imported parties can play),
  the premades, and quick build.
* Seating writes `<folder>/characters/<Name>.md` only when it isn't there,
  records a Membership with the identity holding it, mints a signed ticket and
  sends the phone to the game server's `/phone?ticket=...` (D23).

The game server keeps the seats themselves, so once a phone is seated the
site can go away and play carries on (D24).
"""
import datetime as dt
import re
import secrets
import threading
import time
import urllib.parse
from collections import deque

import sqlalchemy as sa
from flask import (Blueprint, current_app, redirect, render_template, request)
from flask_login import current_user
from itsdangerous import BadData, URLSafeSerializer

from . import game
from .creation import premades, rules
from .creation.render import render_md
from .models import Campaign, Character, EndedCode, Guest, Membership

bp = Blueprint("rooms", __name__)

ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
CODE_LEN = 4
GUEST_COOKIE = "mydm_guest"
GUEST_SALT = "talecast.guest-cookie.v1"
GUEST_MAX_AGE = 90 * 24 * 3600
MAX_GUEST_NAME = 40
GAME_PORT = 5001
RULESET = "2024"        # what the creator and the premades build (D17)

# Failed code lookups per IP: 20 a minute, then "wait a minute".
JOIN_LIMIT = 20
JOIN_WINDOW = 60.0

_CODE_SHAPE = re.compile(r"^[A-Za-z]{4}$")


# ── codes ───────────────────────────────────────────────────────────────────

def _random_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def _valid(code) -> bool:
    return isinstance(code, str) and len(code) == CODE_LEN and all(c in ALPHABET for c in code)


def new_code(session, pick=None) -> str:
    """A code no campaign holds (in any case). `pick` gives candidates (tests)."""
    pick = pick or _random_code
    used = {str(c).upper() for c in session.scalars(
        sa.select(Campaign.room_code).where(Campaign.room_code.is_not(None)))}
    for _ in range(10000):
        code = str(pick() or "").strip().upper()
        if _valid(code) and code not in used:
            # Issued again: no longer an ended code.
            session.execute(sa.delete(EndedCode).where(EndedCode.code == code))
            return code
    raise RuntimeError("no free room code")


def mark_ended(session, code) -> None:
    """Remember that this code has ended (the caller commits)."""
    code = normalise(code)
    if not _valid(code):
        return
    row = session.get(EndedCode, code)
    if row is None:
        session.add(EndedCode(code=code, ended_at=dt.datetime.now(dt.timezone.utc)))
    else:
        row.ended_at = dt.datetime.now(dt.timezone.utc)


def has_ended(session, code) -> bool:
    code = normalise(code)
    return _valid(code) and session.get(EndedCode, code) is not None


def normalise(code) -> str:
    return str(code or "").strip().upper()


def campaign_for(session, code):
    """The campaign running this code (any case), or None."""
    code = normalise(code)
    if not _CODE_SHAPE.match(code):
        return None
    return session.scalars(sa.select(Campaign).where(
        sa.func.upper(Campaign.room_code) == code)).first()


# ── URLs ────────────────────────────────────────────────────────────────────

def _split_host(host: str):
    """("localhost", "5000") from "localhost:5000"; IPv6 "[::1]:5000" kept bracketed."""
    if host.startswith("["):
        end = host.find("]")
        name, rest = host[:end + 1], host[end + 1:]
        return name, rest[1:] if rest.startswith(":") else ""
    name, _, port = host.partition(":")
    return name, port


def _loopback(name: str) -> bool:
    name = name.strip("[]").lower()
    return name in ("localhost", "::1") or name.startswith("127.")


def _phone_reachable(name: str) -> str:
    """A loopback host name swapped for this computer's network address, so a
    URL made on the laptop works on a phone."""
    if _loopback(name):
        return game.lan_ip() or name
    return name


def site_url() -> str:
    """The site's URL for phones: MYDM_PUBLIC_URL, else this request's host."""
    configured = current_app.config.get("MYDM_PUBLIC_URL")
    if configured:
        return str(configured).rstrip("/")
    name, port = _split_host(request.host)
    host = _phone_reachable(name) + (f":{port}" if port else "")
    return f"{request.scheme}://{host}"


def host_url() -> str:
    """The game's host controls, on the same base the hand-off uses."""
    return f"{game_public_url()}/host"


def game_public_url() -> str:
    """Where this device reaches the game server: MYDM_GAME_PUBLIC_URL, else the
    host this request came in on, port 5001."""
    configured = current_app.config.get("MYDM_GAME_PUBLIC_URL")
    if configured:
        return str(configured).rstrip("/")
    name, _port = _split_host(request.host)
    return f"{request.scheme}://{name}:{GAME_PORT}"


def tv_url() -> str:
    """http://<ip>:5001/tv: the game's screen, as another device on the network opens it."""
    parts = urllib.parse.urlsplit(game_public_url())
    name = _phone_reachable(parts.hostname or "localhost")
    if ":" in name and not name.startswith("["):
        name = f"[{name}]"
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{name}{port}/tv"


def join_url(code) -> str:
    return f"{site_url()}/join/{normalise(code)}"


# ── the game client ─────────────────────────────────────────────────────────

def game_client():
    return current_app.extensions["talecast_game"]


def ticket_secret() -> str:
    return current_app.config.get("MYDM_SHARED_SECRET") or game.shared_secret()


# ── who is joining ──────────────────────────────────────────────────────────

def _sessions():
    return current_app.extensions["talecast_sessions"]


def _guest_serializer():
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt=GUEST_SALT)


def _guest_from_cookie(session):
    raw = request.cookies.get(GUEST_COOKIE)
    if not raw:
        return None
    try:
        key = _guest_serializer().loads(raw)
    except (BadData, Exception):  # noqa: BLE001 - a stranger's string
        return None
    if not isinstance(key, str) or not key:
        return None
    return session.scalars(sa.select(Guest).where(Guest.key == key)).first()


def identity(session):
    """{"id", "user_id", "guest_id", "name"} for the signed-in account, else the
    guest cookie's guest, else None. The name never carries an email."""
    if current_user.is_authenticated:
        uid = int(current_user.id)
        # The account's display name, never any part of the email: seat
        # names are shown on the TV and to other players.
        name = (getattr(current_user, "display_name", "") or "").strip()
        name = name.replace("@", "")[:MAX_GUEST_NAME] or "Player"
        return {"id": f"user:{uid}", "user_id": uid, "guest_id": None, "name": name}
    guest = _guest_from_cookie(session)
    if guest is not None:
        return {"id": f"guest:{guest.key}", "user_id": None, "guest_id": guest.id,
                "name": guest.display_name}
    return None


# ── the failed-lookup limiter ───────────────────────────────────────────────

def _limiter():
    store = current_app.extensions.get("talecast_join_limiter")
    if store is None:
        store = current_app.extensions.setdefault(
            "talecast_join_limiter", {"lock": threading.Lock(), "fails": {}})
    return store


def _limited() -> bool:
    store, now = _limiter(), time.time()
    with store["lock"]:
        q = store["fails"].setdefault(request.remote_addr or "?", deque())
        while q and now - q[0] >= JOIN_WINDOW:
            q.popleft()
        return len(q) >= JOIN_LIMIT


def _failed() -> None:
    store = _limiter()
    with store["lock"]:
        store["fails"].setdefault(request.remote_addr or "?", deque()).append(time.time())


# ── campaign characters ─────────────────────────────────────────────────────

def file_stem(name) -> str:
    """The .md file name for a character, in the alphabet the game's sheet
    route reads ([A-Za-z0-9 _-], at most 50)."""
    return re.sub(r"[^A-Za-z0-9 _-]", "", str(name or "")).strip()[:50]


def _chars_dir(camp):
    return game.campaigns_dir() / camp.folder / "characters"


def _files(camp) -> dict:
    """{lower-case stem: path} for characters/*.md in the campaign."""
    d = _chars_dir(camp)
    try:
        return {p.stem.lower(): p for p in d.glob("*.md") if p.is_file()}
    except OSError:
        return {}


def _members(session, camp) -> list:
    return list(session.scalars(sa.select(Membership)
                                .where(Membership.campaign_id == camp.id)
                                .order_by(Membership.id)))


def _member_for(members, name):
    key = str(name or "").strip().lower()
    stem = file_stem(name).lower()
    return next((m for m in members if m.md_name.lower() == key
                 or file_stem(m.md_name).lower() == stem), None)


# ── pages ───────────────────────────────────────────────────────────────────

def _code_page(message=None, code="", status=200):
    return render_template("join.html", message=message, code=code), status


NO_GAME = "No game with that code. Check the code on the TV and try again."
ENDED = "That code has ended. Ask the host for the new code on the TV."
GAME_DOWN = ("The game isn't running, so nobody can join right now. "
             "The host starts it with start_talecast.py.")


def _live_campaign(session, code):
    """(campaign, None) for a running code, else (None, response)."""
    if _limited():
        return None, _code_page("Too many wrong codes. Wait a minute, then try again.",
                                code, 429)
    camp = campaign_for(session, code)
    if camp is None:
        if has_ended(session, code):
            return None, _code_page(ENDED, code, 410)
        _failed()
        return None, _code_page(NO_GAME, code, 404)
    try:
        live = still_running(session, camp)
    except game.GameError:
        return None, (render_template("game_down.html", message=GAME_DOWN), 502)
    if not live:
        return None, _code_page(ENDED, code, 410)
    return camp, None


def still_running(session, camp) -> bool:
    """Ask the game whether camp's room code still runs. A code the game no
    longer runs (inactive, or another code) is marked ended and cleared, and
    committed. Raises game.GameError when the game can't be asked."""
    if not camp.room_code:
        return False
    status = game_client().status()
    if status.get("active") and normalise(status.get("code")) == normalise(camp.room_code):
        return True
    mark_ended(session, camp.room_code)
    camp.room_code = None
    session.commit()
    return False


def check_running(session, camp) -> bool:
    """For the host's pages: clear camp's code if the game ended it (from the
    Host tab or /host). True when the game couldn't be reached, so the page
    keeps showing the session with a short note."""
    if not camp.room_code:
        return False
    try:
        still_running(session, camp)
    except game.GameError:
        return True
    return False


@bp.get("/join")
def join_form():
    code = request.args.get("code")
    if code is not None:
        code = re.sub(r"\s+", "", code).upper()
        if code:
            return redirect(f"/join/{urllib.parse.quote(code, safe='')}", code=303)
    return _code_page()


def _pick_context(session, camp, who):
    members = _members(session, camp)
    files = _files(camp)
    mine = [m for m in members if m.identity == who["id"]]
    back = max(mine, key=lambda m: (m.seated_at or m.created_at or dt.datetime.min, m.id),
               default=None)
    # Who holds each campaign file: {lower stem: identity}
    holder = {file_stem(m.md_name).lower(): m.identity for m in members if m.identity}

    if who["user_id"] is not None:
        owner = Character.owner_user_id == who["user_id"]
    else:
        owner = Character.owner_guest_id == who["guest_id"]
    back_key = back.md_name.strip().lower() if back else None
    my_chars = [c for c in session.scalars(sa.select(Character).where(owner)
                                           .order_by(Character.updated_at.desc(),
                                                     Character.id.desc()))
                if c.name.strip().lower() != back_key]
    my_names = {c.name.strip().lower() for c in my_chars}
    in_campaign = []
    for stem, path in sorted(files.items()):
        if back and stem == file_stem(back.md_name).lower():
            continue
        held_by = holder.get(stem)
        if held_by and held_by != who["id"]:
            continue                                  # someone else's character
        if held_by == who["id"] and path.stem.lower() in my_names:
            continue                                  # listed under "Your characters"
        in_campaign.append({"name": path.stem, "yours": held_by == who["id"]})
    held = {m.md_name.lower() for m in members if m.identity}
    taken_names = set(files) | held
    # A premade already in the campaign is picked from the lists above instead.
    pre = [p for p in premades.list_premades()
           if file_stem(p["name"]).lower() not in taken_names
           and p["name"].lower() not in taken_names]
    return {
        "back": back.md_name if back else None,
        "my_chars": [{"id": c.id, "name": c.name, "line": _char_line(c)} for c in my_chars],
        "in_campaign": in_campaign,
        "premades": pre,
        "quick_build": (f"/characters/new?return=" +
                        urllib.parse.quote(f"/join/{camp.room_code}", safe="")
                        if who["user_id"] is not None else None),
    }


def _char_line(ch) -> str:
    built = (ch.data or {}).get("built") or {}
    bits = [str(built.get(k)) for k in ("species", "class") if built.get(k)]
    level = built.get("level")
    return " ".join(([f"Level {level}"] if level else []) + bits)


REMOVED = "The host removed you from this game."


@bp.get("/join/<code>")
def join_code(code):
    code = normalise(code)
    with _sessions()() as s:
        camp, problem = _live_campaign(s, code)
        if problem:
            return problem
        if request.args.get("removed") == "1":
            # D40 (Phase 5 verify F1): the game sends a removed player here,
            # from Remove itself or from a ticket it refused as removed. No
            # seat is offered: the game keeps that identity out until the host
            # starts a new session (a new code), the only way to re-admit them.
            return render_template("join_pick.html", code=camp.room_code, camp_name=camp.name,
                                   who=identity(s), removed=REMOVED)
        who = identity(s)
        if who is None:
            return render_template("join_name.html", code=camp.room_code, camp_name=camp.name,
                                   next_url=f"/join/{camp.room_code}")
        ctx = _pick_context(s, camp, who)
        return render_template("join_pick.html", code=camp.room_code, camp_name=camp.name,
                               who=who, **ctx)


@bp.post("/join/<code>/guest")
def join_guest(code):
    code = normalise(code)
    name = " ".join(str(request.form.get("name") or "").split())
    with _sessions()() as s:
        camp = campaign_for(s, code)
        if camp is None:
            if has_ended(s, code):
                return _code_page(ENDED, code, 410)
            _failed()
            return _code_page(NO_GAME, code, 404)
        if not name or len(name) > MAX_GUEST_NAME:
            msg = ("Type the name the table should see." if not name
                   else f"Keep the name to {MAX_GUEST_NAME} characters.")
            return render_template("join_name.html", code=camp.room_code, camp_name=camp.name,
                                   next_url=f"/join/{camp.room_code}", error=msg,
                                   name=name[:MAX_GUEST_NAME]), 400
        guest = _guest_from_cookie(s)
        if guest is None:
            guest = Guest(key=secrets.token_urlsafe(24), display_name=name)
            s.add(guest)
        else:
            guest.display_name = name
        s.commit()
        key, room = guest.key, camp.room_code
    resp = redirect(f"/join/{room}", code=303)
    resp.set_cookie(GUEST_COOKIE, _guest_serializer().dumps(key), max_age=GUEST_MAX_AGE,
                    path="/", httponly=True, samesite="Lax",
                    secure=bool(current_app.config.get("MYDM_COOKIE_SECURE")))
    return resp


class _Refuse(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def _source(s, who, form):
    """(name, character row or None, md text maker or None) for the pick."""
    if form.get("character_id"):
        try:
            cid = int(form["character_id"])
        except ValueError:
            raise _Refuse("Pick one of your characters.", 400) from None
        ch = s.get(Character, cid)
        if ch is None or not _owns(who, ch):
            raise _Refuse("That character isn't yours.", 403)
        return ch.name.strip(), ch
    if form.get("md_name"):
        return str(form["md_name"]).strip(), None
    if form.get("premade"):
        try:
            e = premades.entry(form["premade"])
        except KeyError:
            raise _Refuse("Pick one of the ready-made characters.", 400) from None
        draft = e["draft"]
        if who["user_id"] is not None:
            owner = Character.owner_user_id == who["user_id"]
        else:
            owner = Character.owner_guest_id == who["guest_id"]
        ch = s.scalars(sa.select(Character).where(owner, Character.premade_key == e["key"])
                       .order_by(Character.id)).first()
        if ch is None:      # D36: a premade is copied to the player, who owns it
            now = dt.datetime.now(dt.timezone.utc)
            ch = Character(owner_user_id=who["user_id"], owner_guest_id=who["guest_id"],
                           premade_key=e["key"], name=draft["name"].strip(),
                           data={"choices": draft, "built": rules.build(RULESET, draft),
                                 "personality": e["personality"], "backstory": e["backstory"]},
                           created_at=now, updated_at=now)
            s.add(ch)
            s.flush()
        return ch.name.strip(), ch
    raise _Refuse("Pick a character.", 400)


def _owns(who, ch) -> bool:
    if who["user_id"] is not None:
        return ch.owner_user_id == who["user_id"]
    return ch.owner_guest_id is not None and ch.owner_guest_id == who["guest_id"]


def _md_of(ch) -> str:
    data = ch.data or {}
    built = data.get("built")
    if not built:
        built = rules.build(RULESET, data.get("choices") or {})
    return render_md(built, data.get("personality"), data.get("backstory"))


def _seat_in(s, camp, who, form):
    """Write the campaign copy if needed and record the Membership. Returns the
    character's name. Raises _Refuse."""
    name, ch = _source(s, who, form)
    stem = file_stem(name)
    if not stem:
        raise _Refuse("That name can't be a character file. Rename the character first.", 400)
    members = _members(s, camp)
    member = _member_for(members, name)
    files = _files(camp)
    path = files.get(stem.lower())
    if member is not None and member.identity and member.identity != who["id"]:
        raise _Refuse(f"Someone else is already playing {member.md_name}.", 409)
    mine = member is not None and member.identity == who["id"]
    if ch is None:                       # md_name: a character already in the campaign
        if path is None:
            raise _Refuse(f"There's no {name} in this campaign.", 404)
        name = path.stem
    elif path is not None and not mine:
        raise _Refuse(f"There's already a {name} in this campaign. "
                      "Pick that character from the list, or rename yours.", 409)
    elif path is None:
        d = _chars_dir(camp)
        d.mkdir(parents=True, exist_ok=True)
        target = d / f"{stem}.md"
        try:
            with open(target, "x", encoding="utf-8", newline="\n") as f:
                f.write(_md_of(ch))
        except FileExistsError:          # written a moment ago by another join
            if not mine:
                raise _Refuse(f"There's already a {name} in this campaign.", 409) from None
    now = dt.datetime.now(dt.timezone.utc)
    if member is None:
        member = Membership(campaign_id=camp.id, md_name=name)
        s.add(member)
    member.identity = who["id"]
    member.seated_at = now
    if ch is not None:
        member.character_id = ch.id
    s.commit()
    return member.md_name


@bp.post("/join/<code>/seat")
def join_seat(code):
    code = normalise(code)
    with _sessions()() as s:
        camp, problem = _live_campaign(s, code)
        if problem:
            return problem
        who = identity(s)
        if who is None:
            return redirect(f"/join/{camp.room_code}", code=303)
        try:
            character = _seat_in(s, camp, who, request.form)
        except _Refuse as r:
            s.rollback()
            ctx = _pick_context(s, camp, who)
            return render_template("join_pick.html", code=camp.room_code, camp_name=camp.name,
                                   who=who, error=str(r), **ctx), r.status
        ticket = game.make_ticket(ticket_secret(), {
            "jti": secrets.token_urlsafe(16),
            "campaign": camp.folder,
            "code": camp.room_code,
            "character": character,
            "identity": who["id"],
            "name": who["name"],
            "host": who["user_id"] is not None and who["user_id"] == camp.owner_id,
        })
    return redirect(f"{game_public_url()}/phone?ticket={urllib.parse.quote(ticket, safe='')}",
                    code=303)
