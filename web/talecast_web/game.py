"""The one place the site reaches into the repo's game code.

Everything else in talecast_web imports game helpers from here, so the rest of the
site never needs to know where the game code lives.
"""
import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / "skills" / "dnd"
DISPLAY_DIR = SKILL_DIR / "display"
SCRIPTS_DIR = SKILL_DIR / "scripts"
DATA_DIR = SKILL_DIR / "data"
DISPLAY_STATIC = DISPLAY_DIR / "static"

# scripts/ has a calendar.py (the campaign calendar) that shadows the standard
# library's once scripts/ is on sys.path, and http.cookiejar (which the
# anthropic SDK imports) needs the real one. Load the real one first so it is
# the one cached in sys.modules (as dnd-display-app.py does).
import calendar as _stdlib_calendar  # noqa: E402,F401

for _p in (SCRIPTS_DIR, DISPLAY_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import paths  # noqa: E402  (skills/dnd/scripts/paths.py)
import utf8io  # noqa: E402  (skills/dnd/scripts/utf8io.py: lossless reads, kept line endings)


def data_root() -> pathlib.Path:
    """The user's data root (~/.claude/dnd, or DND_CAMPAIGN_ROOT)."""
    return paths._root()


def campaigns_dir() -> pathlib.Path:
    """Where campaign folders live (<data root>/campaigns; follows DND_CAMPAIGN_ROOT)."""
    return paths.campaigns_dir()


def templates_dir() -> pathlib.Path:
    """The campaign file templates (skills/dnd/templates/)."""
    return SKILL_DIR / "templates"


def kokoro_voices() -> dict:
    """The local Kokoro voices, {id: name} (skills/dnd/display/tts.py)."""
    import tts
    return dict(tts.KOKORO_VOICES)


def default_narrator() -> str:
    import tts
    return tts.DEFAULT_NARRATOR


DEFAULT_NARRATOR = default_narrator()   # "bm_lewis"

# The line the TV's own voice picker previews (skills/dnd/display/static/
# layout/voices.js, `const PREVIEW_LINE = '...'`), read from there so the two
# pickers always say the same words.
VOICES_JS = DISPLAY_STATIC / "layout" / "voices.js"
_PREVIEW_FALLBACK = "The lantern gutters, and something in the dark takes a breath."


def _read_preview_line() -> str:
    import re
    try:
        m = re.search(r"const PREVIEW_LINE = '([^']+)';", VOICES_JS.read_text(encoding="utf-8"))
    except OSError:
        m = None
    return m.group(1) if m else _PREVIEW_FALLBACK


PREVIEW_LINE = _read_preview_line()


def tts_error():
    """The exception class tts raises when a voice can't be made (tts.TtsError)."""
    import tts
    return tts.TtsError


def kokoro_synthesize(text: str, voice: str) -> bytes:
    """Read text with a local Kokoro voice: raw L16 PCM, 24 kHz, 16-bit mono.

    Raises tts.TtsError when the game's Kokoro helper isn't running."""
    import tts
    return tts.kokoro_synthesize(text, voice)


def runtime_dir() -> pathlib.Path:
    """The game's runtime folder (<data root>/.runtime, or DND_RUNTIME_DIR)."""
    return paths.runtime_dir()


def sheet_parse(text: str) -> dict:
    """A character .md read the way the game and the phone read it
    (skills/dnd/display/sheet.py parse())."""
    import sheet  # skills/dnd/display/sheet.py
    return sheet.parse(text)


# ── campaign files the game reads (S14) ─────────────────────────────────────

def set_narrator(folder: str, voice: str) -> None:
    """display.json voice.narrator for the campaign, the way the TV's picker sets it
    (skills/dnd/display/cast.py set_voice). ValueError when the voice isn't allowed
    (unknown, or a player character's)."""
    import cast  # skills/dnd/display/cast.py
    cast.set_voice(folder, "narrator", None, voice)


_LAN_IP: list = []


def lan_ip():
    """This computer's address on the home network (start_display.lan_ip), found once."""
    if not _LAN_IP:
        try:
            import start_display
            _LAN_IP.append(start_display.lan_ip())
        except Exception:  # noqa: BLE001 - only a nicer URL is lost
            _LAN_IP.append(None)
    return _LAN_IP[0]


# ── tickets and commands, shared with the game server (S13/S14, D23) ────────
# skills/dnd/display/seat_ticket.py holds the formats; this is the only site
# module that imports it.

import seat_ticket  # noqa: E402

TICKET_MAX_AGE = seat_ticket.TICKET_MAX_AGE


def shared_secret() -> str:
    """MYDM_SHARED_SECRET, else rt(".mydm_secret") (made once, read by both servers)."""
    return seat_ticket.shared_secret()


def make_ticket(secret: str, payload: dict) -> str:
    return seat_ticket.make_ticket(secret, payload)


class GameError(Exception):
    """The game server couldn't be reached (unreachable=True) or refused a call."""

    def __init__(self, message: str, unreachable: bool = False):
        super().__init__(message)
        self.unreachable = unreachable


class GameClient:
    """The site's calls to the game server's /session routes, each POST a
    command signed with the shared secret (seat_ticket.make_command)."""

    TIMEOUT = 5.0

    def __init__(self, base_url: str, secret):
        self.base_url = str(base_url or "").rstrip("/")
        self._secret = secret          # a str, or a zero-argument callable

    def secret(self) -> str:
        return self._secret() if callable(self._secret) else self._secret

    def _call(self, method: str, path: str, payload=None) -> dict:
        import json
        import urllib.error
        import urllib.request
        data, headers = None, {}
        if payload is not None:
            data = json.dumps({"command": seat_ticket.make_command(self.secret(), payload)}).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers,
                                     method=method)
        try:
            # No proxy: the game is on this computer or this network.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=self.TIMEOUT) as resp:
                body = resp.read()
        except urllib.error.HTTPError as e:
            try:
                reason = json.loads(e.read() or b"{}").get("reason") or e.reason
            except Exception:  # noqa: BLE001
                reason = e.reason
            raise GameError(f"the game refused {path} ({e.code}: {reason})") from None
        except (urllib.error.URLError, OSError) as e:
            raise GameError(f"the game isn't reachable at {self.base_url} ({e})",
                            unreachable=True) from None
        try:
            got = json.loads(body or b"{}")
        except ValueError:
            raise GameError(f"the game sent something odd for {path}") from None
        return got if isinstance(got, dict) else {}

    def start(self, code, campaign, site_url, host_identity, rule=None) -> dict:
        return self._call("POST", "/session/start", {
            "op": "start", "code": code, "campaign": campaign, "site_url": site_url,
            "host_identity": host_identity, "rule": rule or {}})

    def end(self) -> dict:
        return self._call("POST", "/session/end", {"op": "end"})

    def note(self, text) -> dict:
        return self._call("POST", "/session/note", {"op": "note", "text": text})

    def status(self) -> dict:
        got = self._call("GET", "/session")
        return {"active": bool(got.get("active")), "code": got.get("code")}
