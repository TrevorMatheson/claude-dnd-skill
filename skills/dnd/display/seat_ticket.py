"""Signed tickets and site-to-game commands (web app plan S13, D23).

One place for the formats both servers use, so the site (web/talecast_web)
and the game server (dnd-display-app.py) can't drift apart:

  * A **ticket** is what the site hands a player after a good room code: it
    rides in `/phone?ticket=...`, lasts 60 seconds and is single-use (the
    game server's seats.redeem keeps the used ids).
  * A **command** is a site-to-game call (`/session/start`, `/session/end`,
    `/session/note`), valid for 30 seconds.
  * The **seat cookie** (`mydm_seat`) carries a signed seat id.

Each kind is signed with its own salt, so a ticket a player carries in a URL
is never accepted as a command, nor the reverse. Built on itsdangerous, which
ships with Flask: no new dependency.
"""
from __future__ import annotations

import os
import secrets
import time

from itsdangerous import BadData, URLSafeSerializer, URLSafeTimedSerializer

TICKET_SALT = "talecast.seat-ticket.v1"
COMMAND_SALT = "talecast.site-command.v1"
SEAT_COOKIE_SALT = "talecast.seat-cookie.v1"
SECRET_NAME = ".mydm_secret"
COOKIE_NAME = "mydm_seat"
TICKET_MAX_AGE = 60
COMMAND_MAX_AGE = 30


class BadTicket(ValueError):
    """An expired, tampered, malformed or wrongly signed ticket or command."""


def _dump(secret: str, salt: str, payload: dict) -> str:
    return URLSafeTimedSerializer(secret, salt=salt).dumps(payload)


def _load(secret: str, salt: str, s: str, max_age: int) -> dict:
    if not isinstance(s, str) or not s or not secret:
        raise BadTicket("empty")
    try:
        got = URLSafeTimedSerializer(secret, salt=salt).loads(s, max_age=max_age)
    except BadData as e:
        raise BadTicket(type(e).__name__) from None
    except Exception as e:   # anything odd in a string a stranger sent
        raise BadTicket(type(e).__name__) from None
    if not isinstance(got, dict):
        raise BadTicket("not an object")
    return got


def make_ticket(secret: str, payload: dict) -> str:
    """payload = {jti, campaign, code, character, identity, name, host}."""
    return _dump(secret, TICKET_SALT, dict(payload))


def read_ticket(secret: str, s: str, max_age: int = TICKET_MAX_AGE) -> dict:
    return _load(secret, TICKET_SALT, s, max_age)


def make_command(secret: str, payload: dict) -> str:
    return _dump(secret, COMMAND_SALT, dict(payload))


def read_command(secret: str, s: str, max_age: int = COMMAND_MAX_AGE) -> dict:
    return _load(secret, COMMAND_SALT, s, max_age)


def make_seat_cookie(secret: str, seat_id: str, character: str) -> str:
    """The `mydm_seat` value: the seat id and its character, signed."""
    return URLSafeSerializer(secret, salt=SEAT_COOKIE_SALT).dumps(
        {"seat": str(seat_id), "character": str(character)})


def read_seat_cookie(secret: str, s: str) -> dict | None:
    """{seat, character} from a good cookie, else None."""
    if not s or not secret:
        return None
    try:
        got = URLSafeSerializer(secret, salt=SEAT_COOKIE_SALT).loads(s)
    except Exception:
        return None
    if not isinstance(got, dict) or not got.get("seat"):
        return None
    return got


def _secret_path() -> str:
    from runtime_paths import rt
    return rt(SECRET_NAME)


def shared_secret() -> str:
    """MYDM_SHARED_SECRET when set; else rt(".mydm_secret"), created once
    (O_EXCL) by whichever process asks first and read by every later call."""
    env = os.environ.get("MYDM_SHARED_SECRET", "").strip()
    if env:
        return env
    path = _secret_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        pass
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        fd = None
    if fd is not None:
        value = secrets.token_urlsafe(48)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value)
        return value
    # Another process made it; it may still be writing the value.
    deadline = time.monotonic() + 2.0
    while True:
        try:
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
        except OSError:
            value = ""
        if value or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    if not value:
        raise RuntimeError(f"{path} is empty: delete it and start again")
    return value
