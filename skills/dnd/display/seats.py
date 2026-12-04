"""Code sessions and seats on the game server (web app plan S13, D22-D24).

A session is started from the site (`/session/start`): it carries the room
code, the campaign folder, the site's URL (for "/join/<CODE>" links), the
host's identity and the response rule. A player's ticket (seat_ticket.py)
is redeemed here for a seat {id, identity, character, name, host, created}.

Everything lives in rt("session.json") and is written on every change, so a
restart of the game server keeps the session and its seats (D24). With no
session (`current()` is None) the game server behaves as it always has.
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
import time

import seat_ticket
from runtime_paths import rt

SESSION_FILE = "session.json"
_JTI_KEEP = 2 * seat_ticket.TICKET_MAX_AGE   # a used id outlives its ticket

_lock = threading.RLock()
_session: dict | None = None
_seats: list = []
_used: dict = {}          # jti -> time first redeemed
# Identities the host removed this session (D40, Phase 5 verify F1). They are
# refused a seat until the session ends: the host re-admits someone only by
# starting a new session (a new code), which forgets this list.
_removed: list = []


class Refused(Exception):
    """A ticket that can't seat anyone. `reason` is one of: no_session,
    expired, bad, used, code, campaign, taken, removed."""

    def __init__(self, reason: str, message: str = ""):
        super().__init__(message or reason)
        self.reason = reason


def _path() -> str:
    return rt(SESSION_FILE)


def _load() -> None:
    global _session, _seats, _used, _removed
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("session"), dict):
        _session, _seats, _used, _removed = None, [], {}, []
        return
    _session = data["session"]
    _seats = [s for s in (data.get("seats") or []) if isinstance(s, dict) and s.get("id")]
    used = data.get("used") or {}
    _used = {str(k): float(v) for k, v in used.items()} if isinstance(used, dict) else {}
    removed = data.get("removed") or []
    _removed = [str(x) for x in removed] if isinstance(removed, list) else []


def _save() -> None:
    path = _path()
    if _session is None:
        try:
            os.unlink(path)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".session.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"session": _session, "seats": _seats, "used": _used,
                   "removed": _removed}, f, ensure_ascii=False)
    os.replace(tmp, path)


def _copy(d):
    return json.loads(json.dumps(d)) if d is not None else None


def start(code: str, campaign: str, site_url: str, host_identity: str, rule=None) -> dict:
    """Begin a session. A new code clears the old session's seats; starting
    the same code again (a retried call) keeps them, and keeps the removed
    list; a new code forgets it."""
    global _session, _seats, _used, _removed
    code = str(code or "").strip().upper()
    with _lock:
        same = _session is not None and _session.get("code") == code \
            and _session.get("campaign") == campaign
        _session = {"code": code, "campaign": str(campaign or ""),
                    "site_url": str(site_url or "").rstrip("/"),
                    "host_identity": str(host_identity or ""),
                    "rule": rule if isinstance(rule, dict) else {},
                    "started": time.time()}
        if not same:
            _seats, _used, _removed = [], {}, []
        _save()
        return _copy(_session)


def current() -> dict | None:
    with _lock:
        return _copy(_session)


def join_url() -> str | None:
    """<site>/join/<CODE> for the active session, else None."""
    with _lock:
        if _session is None:
            return None
        return f"{_session.get('site_url', '')}/join/{_session.get('code', '')}"


def redeem(ticket: str) -> dict:
    """Seat the ticket's holder, or raise Refused."""
    global _used
    with _lock:
        if _session is None:
            raise Refused("no_session", "no game session is running")
        try:
            data = seat_ticket.read_ticket(seat_ticket.shared_secret(), ticket)
        except seat_ticket.BadTicket as e:
            reason = "expired" if "Expired" in str(e) else "bad"
            raise Refused(reason, f"ticket refused ({e})") from None
        now = time.time()
        _used = {k: v for k, v in _used.items() if now - v < _JTI_KEEP}
        jti = str(data.get("jti") or "")
        if not jti:
            raise Refused("bad", "ticket has no id")
        if jti in _used:
            raise Refused("used", "this ticket was already used")
        _used[jti] = now
        _save()
        if str(data.get("code") or "").upper() != _session.get("code"):
            raise Refused("code", "that code has ended")
        if data.get("campaign") and str(data["campaign"]) != _session.get("campaign"):
            raise Refused("campaign", "ticket is for another campaign")
        character = str(data.get("character") or "").strip()
        identity = str(data.get("identity") or "").strip()
        if not character or not identity:
            raise Refused("bad", "ticket has no character or identity")
        if identity in _removed:
            raise Refused("removed", "the host removed this player from the game")
        holder = _for_character(character)
        if holder is not None and holder["identity"] != identity:
            raise Refused("taken", f"{holder['character']} is already taken")
        mine = next((s for s in _seats if s["identity"] == identity), None)
        if mine is None:
            mine = {"id": secrets.token_urlsafe(12), "identity": identity, "created": now}
            _seats.append(mine)
        mine.update(character=character, name=str(data.get("name") or "")[:60],
                    host=bool(data.get("host")))
        _save()
        return dict(mine)


def _for_character(name: str):
    key = str(name or "").strip().lower()
    return next((s for s in _seats if s.get("character", "").lower() == key), None) if key else None


def get(seat_id: str) -> dict | None:
    with _lock:
        s = next((s for s in _seats if s["id"] == seat_id), None) if seat_id else None
        return dict(s) if s else None


def for_character(name: str) -> dict | None:
    with _lock:
        s = _for_character(name)
        return dict(s) if s else None


def all() -> list:  # noqa: A001 (the plan's name)
    with _lock:
        return [dict(s) for s in _seats]


def remove(seat_id: str) -> bool:
    """Free the seat and keep its holder out for the rest of the session."""
    global _seats
    with _lock:
        gone = next((s for s in _seats if s["id"] == seat_id), None)
        if gone is None:
            return False
        _seats = [s for s in _seats if s["id"] != seat_id]
        ident = str(gone.get("identity") or "")
        if ident and ident not in _removed:
            _removed.append(ident)
        _save()
        return True


def removed(identity: str) -> bool:
    with _lock:
        return bool(identity) and str(identity) in _removed


def end() -> None:
    global _session, _seats, _used, _removed
    with _lock:
        _session, _seats, _used, _removed = None, [], {}, []
        _save()


_load()
