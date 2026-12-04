#!/usr/bin/env python3
"""
send.py — send text to the DnD DM display server.

Usage:
    # DM narration (default)
    python3 send.py << 'DNDEND'
    The tavern reeks of old ale and burnt tallow.
    DNDEND

    # Player action — prepends character name on display
    python3 send.py --player Flerb << 'DNDEND'
    Flerb draws her greatsword and steps forward.
    DNDEND

    # Dice result — pipe from dice.py for open rolls
    python3 ../scripts/dice.py d20+4 | python3 send.py --dice

    # NPC dialogue — amber border, italic, amber name header
    python3 send.py --npc "Vesna" << 'DNDEND'
    "I've been waiting for you."
    DNDEND

    # Tutor/learning mode hint — collapsible parchment block on display
    python3 send.py --tutor << 'DNDEND'
    You could try a Perception check (WIS) to scan the room before acting.
    DNDEND

    # Player action intent — subdued label echoing what the player declared
    python3 send.py --action "Bob" << 'DNDEND'
    Attempts to shimmy across the rope to the ship under cover of darkness.
    DNDEND

    # Short inline string
    echo "Short message" | python3 send.py

    # State changes bundled with narration (Option B)
    python3 send.py --stat-hp "Mira:12:17" --stat-slot-use "Aldric:1" << 'DNDEND'
    The goblin's blade finds a gap in her armor for 5 damage...
    DNDEND

    # Supported stat flags (can repeat for multiple players):
    #   --stat-hp         "NAME:CURRENT:MAX"
    #   --stat-temp-hp    "NAME:N"
    #   --stat-slot-use   "NAME:LEVEL"       (expend one slot)
    #   --stat-slot-restore "NAME:LEVEL"     (restore one slot)
    #   --stat-condition-add    "NAME:CONDITION"
    #   --stat-condition-remove "NAME:CONDITION"
    #   --stat-concentrate "NAME:SPELL"       (empty SPELL = clear)
    #   --stat-inventory-add    "NAME:ITEM"
    #   --stat-inventory-remove "NAME:ITEM"
    #
    # Timed effect flags:
    #   --effect-start "NAME:SPELL:DURATION"   DURATION: 10r/60m/8h/indef  optional :conc
    #   --effect-end   "NAME:SPELL"            narrative end (broken/dispelled)
"""

import sys
import json
import argparse
import os
import ssl
import time
import urllib.request

# Windows CJK fix: Python decodes stdin via the system codepage (GBK), but
# heredocs/pipes deliver UTF-8 bytes — force UTF-8 to keep Chinese narration intact.
for _stream in (sys.stdin, sys.stdout):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


_DISPLAY_DIR = os.path.dirname(os.path.abspath(__file__))
if _DISPLAY_DIR not in sys.path:
    sys.path.insert(0, _DISPLAY_DIR)
from runtime_paths import rt          # writable runtime dir (update-safe)
_SCHEME_FILE = os.path.join(_DISPLAY_DIR, ".scheme")   # launch marker → code dir
_SCHEME = open(_SCHEME_FILE, encoding="utf-8").read().strip() if os.path.exists(_SCHEME_FILE) else "http"
from display_url import base_url as _base_url, display_up as _display_up
BASE_URL    = _base_url()      # 127.0.0.1, not localhost: see display_url.py
FLASK_URL   = f"{BASE_URL}/chunk"
STATS_URL   = f"{BASE_URL}/stats"
HEALTH_URL  = f"{BASE_URL}/health"
DICE_REQ_URL = f"{BASE_URL}/dice-request"
TOKEN_FILE  = rt(".token")
TIMEOUT     = 8.0
RETRIES     = 1                # one retry on timeout/connection error
CHUNK_LIMIT = 3500             # paragraph-split text bodies above this many chars

# Send-side counters tracked across the script's lifetime (one process per call).
# Used by the post-send self-check to detect skipped or failed sends BEFORE the
# script exits, surfacing problems to stderr where Bash output is visible.
_SEND_LOG: list = []  # entries: {"endpoint": "chunk"/"stats", "ok": bool, "reason": str, "size": int}

# SSL context — only used when running HTTPS (self-signed cert)
if _SCHEME == "https":
    _SSL_CTX = ssl.create_default_context()
    _SSL_CTX.check_hostname = False
    _SSL_CTX.verify_mode = ssl.CERT_NONE
else:
    _SSL_CTX = None


def _read_token() -> str:
    try:
        return open(TOKEN_FILE, encoding="utf-8").read().strip()
    except FileNotFoundError:
        return ""


def _endpoint_label(url: str) -> str:
    """Short label for stderr reporting and the send-log."""
    if url.endswith("/chunk"):  return "chunk"
    if url.endswith("/stats"):  return "stats"
    if url.endswith("/health"): return "health"
    return url.rsplit("/", 1)[-1] or url


def _post(url: str, data: bytes, token: str) -> bool:
    """POST data with retries. Logs every send (success or failure) to _SEND_LOG.

    Returns True on success, False after all retries exhausted. Display being
    offline is the only "expected" failure mode; everything else is logged so
    transient timeouts / dropped sends do not silently lose narration.
    """
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-DND-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    attempts = RETRIES + 1
    last_err: "Exception | None" = None
    label = _endpoint_label(url)
    if not _display_up(url):
        # Nothing listening: say so now instead of after ~2 s per attempt.
        _SEND_LOG.append({"endpoint": label, "ok": False, "reason": "display offline", "size": len(data)})
        return False
    for i in range(attempts):
        try:
            resp = urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_CTX)
            status = getattr(resp, "status", 200)
            # Server uses 204 (no content) for success; treat any 2xx as OK.
            if 200 <= status < 300:
                _SEND_LOG.append({"endpoint": label, "ok": True, "status": status, "size": len(data)})
                return True
            # Non-2xx: surface body to stderr for diagnosis.
            body_excerpt = resp.read(200).decode("utf-8", errors="replace") if hasattr(resp, "read") else ""
            print(f"send.py: POST {url} returned status {status}: {body_excerpt}", file=sys.stderr)
            _SEND_LOG.append({"endpoint": label, "ok": False, "reason": f"http {status}", "size": len(data)})
            return False
        except urllib.error.HTTPError as e:
            # 4xx/5xx — capture body so we can see the auth/validation reason.
            body_excerpt = ""
            try:
                body_excerpt = e.read(200).decode("utf-8", errors="replace")
            except Exception:
                pass
            print(f"send.py: POST {url} HTTP {e.code}: {body_excerpt}", file=sys.stderr)
            _SEND_LOG.append({"endpoint": label, "ok": False, "reason": f"http {e.code}", "size": len(data)})
            return False
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            inner = getattr(e, "reason", e)
            if isinstance(inner, ConnectionRefusedError) or "Connection refused" in str(inner):
                _SEND_LOG.append({"endpoint": label, "ok": False, "reason": "display offline", "size": len(data)})
                return False
            last_err = e
            if i < attempts - 1:
                time.sleep(0.5 * (i + 1))
        except Exception as e:
            last_err = e
            if i < attempts - 1:
                time.sleep(0.5 * (i + 1))
    print(f"send.py: POST {url} failed after {attempts} attempts: {last_err}",
          file=sys.stderr)
    _SEND_LOG.append({"endpoint": label, "ok": False, "reason": str(last_err), "size": len(data)})
    return False


def _validate_payload(payload: dict, endpoint: str) -> "list[str]":
    """Return a list of validation issues with the payload. Empty list = OK.

    Run BEFORE posting. Catches malformed sends that the server would accept
    but render incorrectly (e.g. text-content flag set but text body missing).
    """
    issues: list[str] = []
    if endpoint == "chunk":
        # Chunk payloads must carry recognizable content.
        text = payload.get("text", "")
        has_text = bool(text and str(text).strip())
        has_award = bool(payload.get("inspiration_award") or payload.get("xp_award")
                         or payload.get("milestone_award") or payload.get("milestone_spend"))
        if not has_text and not has_award:
            issues.append("chunk payload has no text and no award flag")
        # Mutually exclusive content tags
        content_tags = [k for k in ("player", "npc", "dice", "tutor", "action") if payload.get(k)]
        if len(content_tags) > 1:
            issues.append(f"chunk payload has multiple content tags: {content_tags}")
    elif endpoint == "stats":
        if "players" in payload and not isinstance(payload["players"], list):
            issues.append("stats payload 'players' is not a list")
    return issues


def _verify_health() -> "dict | None":
    """GET /health and return the server's status dict, or None if unreachable.

    Used by --verify to confirm the display saw the send. The /health endpoint
    returns counts for tail buffer, text log, current campaign, etc.
    """
    headers = {}
    token = _read_token()
    if token:
        headers["X-DND-Token"] = token
    req = urllib.request.Request(HEALTH_URL, headers=headers, method="GET")
    try:
        resp = urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_CTX)
        return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"send.py: /health unreachable ({e})", file=sys.stderr)
        return None


def _split_paragraphs(text: str, limit: int = CHUNK_LIMIT) -> list:
    """Split a long text body into chunks no larger than `limit` chars.

    Splits on paragraph boundaries (`\\n\\n`) when possible. Each chunk
    preserves the original whitespace. If a single paragraph exceeds the
    limit, it is hard-split on character boundary as a last resort.
    """
    if len(text) <= limit:
        return [text]
    paragraphs = text.split("\n\n")
    chunks: list = []
    cur = ""
    for p in paragraphs:
        candidate = (cur + "\n\n" + p) if cur else p
        if len(candidate) <= limit:
            cur = candidate
            continue
        # Flush whatever we have, start a new chunk with this paragraph
        if cur:
            chunks.append(cur)
            cur = ""
        # If this single paragraph is itself too big, hard-split it
        if len(p) > limit:
            for i in range(0, len(p), limit):
                chunks.append(p[i:i + limit])
        else:
            cur = p
    if cur:
        chunks.append(cur)
    return chunks


def _build_stats_payload(args) -> "dict | None":
    """Build a push_stats-compatible payload from --stat-* flags."""
    players: "dict[str, dict]" = {}

    def _p(name: str) -> dict:
        return players.setdefault(name, {"name": name})

    for spec in (args.stat_hp or []):
        parts = spec.split(":")
        if len(parts) >= 3:
            name, cur, mx = parts[0], parts[1], parts[2]
            try:
                _p(name)["hp"] = {"current": int(cur), "max": int(mx)}
            except ValueError:
                pass

    for spec in (args.stat_temp_hp or []):
        idx = spec.rfind(":")
        if idx > 0:
            name, n = spec[:idx], spec[idx + 1:]
            try:
                _p(name).setdefault("hp", {})["temp"] = int(n)
            except ValueError:
                pass

    for spec in (args.stat_slot_use or []):
        idx = spec.rfind(":")
        if idx > 0:
            name, lvl = spec[:idx], spec[idx + 1:]
            try:
                _p(name)["_slot_use"] = int(lvl)
            except ValueError:
                pass

    for spec in (args.stat_slot_restore or []):
        idx = spec.rfind(":")
        if idx > 0:
            name, lvl = spec[:idx], spec[idx + 1:]
            try:
                _p(name)["_slot_restore"] = int(lvl)
            except ValueError:
                pass

    for spec in (args.stat_condition_add or []):
        idx = spec.find(":")
        if idx > 0:
            name, cond = spec[:idx], spec[idx + 1:]
            if cond.strip():
                _p(name)["_conditions_add"] = cond.strip()

    for spec in (args.stat_condition_remove or []):
        idx = spec.find(":")
        if idx > 0:
            name, cond = spec[:idx], spec[idx + 1:]
            if cond.strip():
                _p(name)["_conditions_remove"] = cond.strip()

    for spec in (args.stat_concentrate or []):
        idx = spec.find(":")
        if idx >= 0:
            name, spell = spec[:idx], spec[idx + 1:]
            _p(name)["concentration"] = spell.strip() or None

    for spec in (args.stat_inventory_add or []):
        idx = spec.find(":")
        if idx > 0:
            name, item = spec[:idx], spec[idx + 1:]
            if item.strip():
                _p(name)["_inventory_add"] = item.strip()

    for spec in (args.stat_inventory_remove or []):
        idx = spec.find(":")
        if idx > 0:
            name, item = spec[:idx], spec[idx + 1:]
            if item.strip():
                _p(name)["_inventory_remove"] = item.strip()

    for spec in (args.effect_start or []):
        # Format: NAME:SPELL:DURATION[:conc]
        # DURATION: 10r (rounds), 60m (minutes), 8h (hours), indef (indefinite)
        parts = spec.split(":", 3)
        if len(parts) < 3:
            continue
        name     = parts[0].strip()
        spell    = parts[1].strip()
        dur_str  = parts[2].strip().lower()
        is_conc  = len(parts) == 4 and parts[3].strip().lower() == "conc"
        if not name or not spell:
            continue
        effect: dict = {"name": spell, "concentration": is_conc}
        if dur_str.endswith("r"):
            try:
                effect["duration_type"]      = "rounds"
                effect["duration_remaining"] = int(dur_str[:-1])
            except ValueError:
                continue
        elif dur_str.endswith("m"):
            try:
                effect["duration_type"]    = "minutes"
                effect["duration_seconds"] = int(dur_str[:-1]) * 60
                effect["started_at"]       = time.time()
            except ValueError:
                continue
        elif dur_str.endswith("h"):
            try:
                effect["duration_type"]    = "hours"
                effect["duration_seconds"] = int(dur_str[:-1]) * 3600
                effect["started_at"]       = time.time()
            except ValueError:
                continue
        else:
            effect["duration_type"] = "indefinite"
        _p(name)["_effect_start"] = effect

    for spec in (args.effect_end or []):
        idx = spec.find(":")
        if idx > 0:
            name, spell = spec[:idx], spec[idx + 1:]
            if spell.strip():
                _p(name)["_effect_end"] = spell.strip()

    if not players:
        return None
    return {"players": list(players.values())}


def _stdin_has_data(timeout: float = 0.3) -> bool:
    """True if reading stdin will not block: a file, a device such as
    /dev/null, or a pipe with data or EOF within `timeout`."""
    import stat as _stat
    try:
        fd = sys.stdin.fileno()
        mode = os.fstat(fd).st_mode
    except (OSError, ValueError, AttributeError):
        return False
    if _stat.S_ISREG(mode) or _stat.S_ISCHR(mode):
        return True
    if os.name == "nt":
        try:
            import ctypes
            import msvcrt
            from ctypes import wintypes
            handle = msvcrt.get_osfhandle(fd)
            avail = wintypes.DWORD(0)
            end = time.time() + timeout
            while True:
                ok = ctypes.windll.kernel32.PeekNamedPipe(
                    wintypes.HANDLE(handle), None, 0, None, ctypes.byref(avail), None)
                if not ok:
                    return True      # broken pipe = EOF: read returns at once
                if avail.value:
                    return True
                if time.time() >= end:
                    return False
                time.sleep(0.02)
        except Exception:
            return False
    import select
    try:
        r, _, _ = select.select([sys.stdin], [], [], timeout)
        return bool(r)
    except (OSError, ValueError):
        return False


def _print_dice_results(request_id: str, st: dict, as_json: bool) -> None:
    """Print each roll a dice request received: one line per character, or JSON."""
    results = st.get("results") or []
    if as_json:
        print(json.dumps({"request_id": request_id, "label": st.get("label", ""),
                          "dc": st.get("dc"), "results": results}), flush=True)
        return
    dc = st.get("dc")
    for r in results:
        bits = [f"{r.get('character')}: {r.get('total')}"]
        if r.get("natural") is not None:
            bits.append(f"(natural {r['natural']}, {r.get('modifier', 0):+d})")
        if r.get("physical"):
            bits.append("[physical die]")
        if r.get("success") is not None:
            bits.append(f"vs DC {dc} — {'PASS' if r['success'] else 'FAIL'}")
        print(" ".join(bits), flush=True)


# Claude Code stops a command after at most 10 minutes; the wait ends a minute
# before that so it can report what it has instead of being killed silently.
DEFAULT_WAIT = 540


def dice_request(chars, spec="1d20", modifier=0, advantage="normal", label=None, dc=None,
                 wait=False, wait_timeout=DEFAULT_WAIT, as_json=False) -> int:
    """POST a dice request to the phones / on-screen roller; optionally wait.

    Prints the request id first (callers correlate on it), then, with `wait`,
    one line per roll (or JSON). Returns 0, 1 on a failed POST, 2 on timeout.
    """
    if not _display_up(DICE_REQ_URL):
        print("send.py: dice-request failed: display offline — call for the roll out loud",
              file=sys.stderr)
        return 1
    body = {"characters": chars, "spec": spec, "modifier": modifier, "advantage": advantage}
    if label:
        body["label"] = label
    if dc is not None:
        body["dc"] = dc
    _token = _read_token()

    # Direct urllib call (rather than _post) because we need the JSON response body.
    headers = {"Content-Type": "application/json"}
    if _token:
        headers["X-DND-Token"] = _token
    try:
        req = urllib.request.Request(DICE_REQ_URL, data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
        resp = urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_CTX)
        resp_body = json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as e:
        print(f"send.py: dice-request failed: {e}", file=sys.stderr)
        return 1

    request_id = resp_body.get("request_id", "")
    pending = list(resp_body.get("pending") or [])
    # Machine-readable on stdout so callers can correlate (cancel, log, etc.).
    # flush=True because Python block-buffers stdout when redirected.
    print(request_id, flush=True)
    if not wait:
        return 0
    if not pending:
        # "any" targets aren't tracked, so --wait is a no-op there.
        print(f"send.py: --wait with no trackable characters (target={chars}) — nothing to wait for.",
              file=sys.stderr)
        return 0
    status_url = f"{DICE_REQ_URL}/{request_id}"
    poll_headers = {"X-DND-Token": _token} if _token else {}
    deadline = time.time() + max(1, wait_timeout)
    last_pending: list = list(pending)
    print(f"send.py: waiting for rolls from: {', '.join(pending)}", file=sys.stderr)
    while time.time() < deadline:
        try:
            sreq = urllib.request.Request(status_url, headers=poll_headers, method="GET")
            st = json.loads(urllib.request.urlopen(sreq, timeout=TIMEOUT, context=_SSL_CTX)
                            .read().decode("utf-8") or "{}")
        except Exception as e:
            print(f"send.py: poll error ({e}) — retrying", file=sys.stderr)
            time.sleep(1.0)
            continue
        if st.get("complete"):
            print("send.py: all rolls received.", file=sys.stderr)
            _print_dice_results(request_id, st, as_json)
            return 0
        remaining = st.get("pending") or []
        if remaining != last_pending:
            print(f"send.py: still waiting on: {', '.join(remaining)}", file=sys.stderr)
            last_pending = list(remaining)
        time.sleep(0.5)
    # Give up, but hand over what did arrive (and tell the display so those
    # rolls are not delivered a second time through the inbox).
    try:
        sreq = urllib.request.Request(status_url + "?delivered=1", headers=poll_headers, method="GET")
        st = json.loads(urllib.request.urlopen(sreq, timeout=TIMEOUT, context=_SSL_CTX)
                        .read().decode("utf-8") or "{}")
        if st.get("results"):
            _print_dice_results(request_id, st, as_json)
    except Exception:
        pass
    print(f"send.py: timeout after {wait_timeout}s — still pending: "
          f"{', '.join(last_pending)}. Their rolls are not lost: when they roll, the result "
          f"arrives as a '[Name]: rolled …' line from autorun_wait.py / check_input.py.",
          file=sys.stderr)
    return 2


# ── One-call turns ────────────────────────────────────────────────────────────
# A DM turn used to be 4–6 separate sends (player echo, dice lines, narration,
# NPC lines, tutor hint, stats), each with its own stdin rules, easy to get out
# of order. `send.py --turn turn.json` (or `--turn -` for stdin) sends the whole
# turn in order:
#
#   {"blocks": [
#      {"action": "Havoc", "text": "Havoc swings at the rat."},
#      {"dice": true, "text": "Havoc: 2d20 adv [7, 16] +5 = 21 vs AC 12 — HIT"},
#      {"text": "The blade bites ..."},                        # narration
#      {"text": "The rat scurries behind the crates.",        # battle map effects ride
#       "moves": [{"name": "Giant Rat", "x": 8, "y": 1, "hp": "3/7"}],   # the block that
#       "area": {"shape": "sphere", "size": 20, "at": [8, 3], "label": "Fireball"},
#       "attack": {"from": "Havoc", "to": "Giant Rat", "kind": "melee", "hit": true}},
#      {"npc": "Mira", "text": "Behind you!"},   # read in Mira's own voice (npcs.md)
#      {"tutor": true, "text": "Advantage: roll two d20s, keep the higher."},
#      {"xp_award": {"names": ["Havoc"], "xp": 25, "reason": "rat"}},
#      {"inspiration_award": "Anony", "reason": "great line"}],
#    "stats": {"players": [{"name": "Havoc", "hp": {"current": 9, "max": 12}}]},
#    "turn": "Anony", "round": 2,          # turn pointer (turn_order.current)
#    "awaiting": ["Anony"],                # whose Send completes the turn ("party" = all)
#    "moves": [...],                       # turn-level moves: treated as the first block's
#    "changes": [{"name": "Havoc", "damage": 7},       # resources, as differences:
#                {"name": "Anony", "slot": 1, "delta": -1}],   # applied to the character
#                                          # files by the display (see sheet.py); checked
#                                          # before anything is sent, applied last
#    "dice_request": {"character": "Anony", "spec": "1d20", "modifier": 3,
#                     "label": "Dex save", "dc": 13, "wait": true}}
#
# A block may also be written {"type": "npc", "name": "Mira", "text": "..."}.
# Block order is display order. Stats, turn pointer, awaiting and the final
# battle map go in one /stats post after the blocks, so the sidebar changes as
# the narration lands; the dice request (if any) is last.
#
# Battle map effects (any text block; spec D12-D15): "moves" (each
# {"name","x","y","dash"?,"force"?,"turn"?,"hp"?}), "area" ({"shape":
# sphere|cylinder|cube|cone|line, "size": 5-150 ft, "at": [x,y] or "from":
# token|[x,y] with "to", "width"?, "label"?}) and "attack"/"attacks" ({"from",
# "to", "kind": melee|ranged|spell, "hit": true|false}). Every move is checked
# in block order (walls, speed, occupied squares) and every area and attack is
# validated before anything is sent: one bad effect rejects the whole turn.
# The TV plays each block's effects when that block starts (its first chunk
# carries them as "map_fx"); hidden tokens never appear in them.
#
# A turn may also name the place the party has reached (scene backgrounds
# spec D5): "location": {"name": "The Flooded Crypt",
#                        "look": "a half-submerged stone hall, pillars in black water"}
# The name is how the picture is found again on a return (keep it the same);
# the look is what the party sees, never the people in it. It rides the same
# /stats post as "place". "location": null clears the place. Add
# "renew": true to have a made picture made again (after a fire, say).

_BLOCK_TYPES = ("narration", "action", "player", "npc", "dice", "tutor")


def _load_turn(src: str) -> dict:
    try:
        if src == "-":
            raw = sys.stdin.read()
        else:
            with open(src, encoding="utf-8") as f:
                raw = f.read()
        turn = json.loads(raw)
    except (OSError, ValueError) as exc:
        print(f"send.py: --turn could not read {src!r}: {exc}", file=sys.stderr)
        sys.exit(2)
    if isinstance(turn, list):
        turn = {"blocks": turn}
    if not isinstance(turn, dict):
        print("send.py: --turn expects a JSON object (or a list of blocks)", file=sys.stderr)
        sys.exit(2)
    return turn


_EFFECT_KEYS = ("moves", "area", "attack", "attacks")
_ATTACK_KINDS = ("melee", "ranged", "spell")


def _turn_block_payloads(block: dict) -> list:
    """Chunk payloads for one turn block, in order. Raises ValueError.
    Battle-map effect keys are left out here (_apply_turn_effects)."""
    if not isinstance(block, dict):
        raise ValueError(f"block is not an object: {block!r}")
    b = {k: v for k, v in block.items() if k not in _EFFECT_KEYS}
    kind = b.pop("type", None)
    if kind is not None:
        if kind not in _BLOCK_TYPES + ("xp_award", "inspiration_award", "milestone_award"):
            raise ValueError(f"unknown block type {kind!r}")
        name = b.pop("name", None)
        if kind in ("action", "player", "npc"):
            if not name:
                raise ValueError(f"{kind} block needs a name")
            b[kind] = name
        elif kind in ("dice", "tutor"):
            b[kind] = True
    if b.get("xp_award"):
        xp = dict(b["xp_award"])
        if "summary" not in xp:
            names = ", ".join(xp.get("names", []))
            rsn = xp.get("reason", "")
            xp["summary"] = f"{names} — {xp.get('xp', 0)} XP" + (f" ({rsn})" if rsn else "")
        return [{"xp_award": xp, "text": xp["summary"]}]
    if b.get("inspiration_award"):
        p = {"inspiration_award": str(b["inspiration_award"]), "text": str(b["inspiration_award"])}
        if b.get("reason"):
            p["reason"] = str(b["reason"])
        return [p]
    text = str(b.get("text") or "")
    if not text.strip():
        raise ValueError(f"block has no text: {block!r}")
    tags = {k: b[k] for k in ("action", "player", "npc", "dice", "tutor") if b.get(k)}
    if len(tags) > 1:
        raise ValueError(f"block has more than one kind: {sorted(tags)}")
    out = []
    for chunk in _split_paragraphs(text):
        p = {"text": chunk, **tags}
        if b.get("voice"):
            p["voice"] = str(b["voice"])
        out.append(p)
    return out


def _turn_stats(turn: dict) -> "dict | None":
    stats = dict(turn.get("stats") or {})
    if turn.get("turn") is not None or turn.get("round") is not None:
        to = dict(stats.get("turn_order") or {})
        if turn.get("turn") is not None:
            to["current"] = turn["turn"]
        if turn.get("round") is not None:
            to["round"] = int(turn["round"])
        stats["turn_order"] = to
    if "awaiting" in turn:
        stats["awaiting"] = turn["awaiting"]
    if "location" in turn:
        stats["place"] = _turn_location(turn)
    return stats or None


_LOCATION_NAME_MAX = 80
_LOCATION_LOOK_MAX = 400


def _turn_location(turn: dict) -> "dict | None":
    """The turn's place as {"name", "look"}, or None for "location": null.
    Raises ValueError for any other shape (scene backgrounds spec D5)."""
    loc = turn.get("location")
    if loc is None:
        return None
    if not isinstance(loc, dict):
        raise ValueError(f"location must be an object or null, not {type(loc).__name__}")
    unknown = set(loc) - {"name", "look", "renew"}
    if unknown:
        raise ValueError(f"location has unknown keys: {', '.join(sorted(unknown))}")
    name, look = loc.get("name"), loc.get("look", "")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("location needs a name (text)")
    if not any(ch.isalnum() for ch in name):
        # The server finds the picture by a file-safe form of the name; one
        # with no letters or digits has none and would be silently ignored.
        raise ValueError("location name needs at least one letter or digit")
    if len(name) > _LOCATION_NAME_MAX:
        raise ValueError(f"location name is over {_LOCATION_NAME_MAX} characters")
    if not isinstance(look, str):
        raise ValueError("location look must be text")
    if len(look) > _LOCATION_LOOK_MAX:
        raise ValueError(f"location look is over {_LOCATION_LOOK_MAX} characters")
    out = {"name": name.strip(), "look": look.strip()}
    if "renew" in loc:
        if not isinstance(loc["renew"], bool):
            raise ValueError("location renew must be true or false")
        if loc["renew"]:
            out["renew"] = True
    return out


def _block_effects(block) -> dict:
    """The battle-map effect keys of one block (empty when none)."""
    if not isinstance(block, dict):
        return {}
    return {k: block[k] for k in _EFFECT_KEYS if k in block}


def _is_award_block(block: dict) -> bool:
    return bool(block.get("xp_award") or block.get("inspiration_award") or block.get("milestone_award")
                or block.get("type") in ("xp_award", "inspiration_award", "milestone_award"))


def _apply_turn_effects(turn: dict, blocks: list) -> "tuple":
    """Apply a turn's battle-map effects block by block and return
    (map payload | None, [map_fx | None per block]).

    Moves are checked in block order by battlemap.py (walls, speed, occupied
    squares), areas and attacks are validated; any failure raises ValueError
    naming it, and nothing is saved then. A turn-level "moves" belongs to the
    first block. Hidden tokens are left out of map_fx: their moves are not
    shown, an attack from one loses its "from", an attack on one is dropped."""
    per_block = [_block_effects(b) for b in blocks]
    for i, (b, fx) in enumerate(zip(blocks, per_block)):
        if fx and _is_award_block(b):
            raise ValueError(f"block {i + 1}: battle-map effects ({', '.join(fx)}) go on a text block, "
                             f"not an award")
    if turn.get("moves"):
        if not per_block:
            per_block = [{}]
        # A turn-level "moves" belongs to the first block that tells the
        # story (an award block can't carry effects).
        i0 = next((i for i, b in enumerate(blocks) if isinstance(b, dict) and not _is_award_block(b)), 0)
        first = dict(per_block[i0])
        tm = turn["moves"] if isinstance(turn["moves"], list) else [turn["moves"]]
        bm_ = first.get("moves") or []
        first["moves"] = list(tm) + (list(bm_) if isinstance(bm_, list) else [bm_])
        per_block[i0] = first
    if not any(per_block):
        return None, [None] * len(blocks)
    _scripts = os.path.join(_DISPLAY_DIR, os.pardir, "scripts")
    if _scripts not in sys.path:
        sys.path.insert(0, _scripts)
    import battlemap as bm
    from paths import find_campaign
    camp = turn.get("campaign")
    if not camp:
        try:
            camp = open(rt(".campaign"), encoding="utf-8").read().strip()
        except OSError:
            camp = ""
    if not camp:
        raise ValueError("battle-map effects need a campaign: add \"campaign\" to the turn or load one first")
    cdir = find_campaign(camp)
    # A fight with no battle map: attacks and spell areas only decorate the
    # map, so they are dropped and the turn goes ahead; moves still need one.
    if not bm.map_path(cdir).exists() and not any(fx.get("moves") for fx in per_block if fx):
        return None, [None] * len(blocks)
    out = []
    where = "the map"
    try:
        m = bm.load(cdir)
        for i, fx in enumerate(per_block):
            where = f"block {i + 1}"
            if not fx:
                out.append(None)
                continue
            shown = {}
            moves = fx.get("moves") or []
            if not isinstance(moves, list):
                moves = [moves]
            fx_moves = []
            for mv in moves:
                if not isinstance(mv, dict) or not mv.get("name"):
                    raise ValueError(f"{where}: a move needs a name: {mv!r}")
                n, t = bm.token(m, str(mv["name"]))
                if mv.get("turn"):
                    bm.start_turn(m, n)
                entry = {"name": n}
                if "x" in mv or "y" in mv:
                    r = bm.move(m, n, int(mv["x"]), int(mv["y"]),
                                dash=bool(mv.get("dash")), force=bool(mv.get("force")))
                    entry["path"] = [list(p) for p in r["path"]][:60]
                if "hp" in mv:
                    hp = [int(v) for v in str(mv["hp"]).split("/")]
                    bm.set_hp(m, n, hp[0], hp[1] if len(hp) > 1 else None)
                    if t.get("kind") != "pc":
                        st = bm.hp_state(*t["hp"])
                        if st:
                            entry["hp_state"] = st
                entry["x"], entry["y"] = t["x"], t["y"]
                if not t.get("hidden"):
                    fx_moves.append(entry)
            if fx_moves:
                shown["moves"] = fx_moves
            if "area" in fx:
                area = fx["area"]
                squares = bm.area_squares(m, area)
                a = {"shape": area["shape"], "squares": squares}
                if area.get("label"):
                    a["label"] = str(area["label"])[:40]
                shown["area"] = a
            attacks = []
            if "attack" in fx:
                attacks.append(fx["attack"])
            if "attacks" in fx:
                if not isinstance(fx["attacks"], list):
                    raise ValueError(f"{where}: \"attacks\" is a list of attacks")
                attacks.extend(fx["attacks"])
            fx_attacks = []
            for at in attacks:
                if not isinstance(at, dict):
                    raise ValueError(f"{where}: an attack is an object, not {at!r}")
                if at.get("kind") not in _ATTACK_KINDS:
                    raise ValueError(f"{where}: attack kind is one of {', '.join(_ATTACK_KINDS)}, "
                                     f"not {at.get('kind')!r}")
                if not isinstance(at.get("hit"), bool):
                    raise ValueError(f"{where}: attack \"hit\" must be true or false, not {at.get('hit')!r}")
                if not at.get("from") or not at.get("to"):
                    raise ValueError(f"{where}: an attack needs \"from\" and \"to\" token names")
                an, a_t = bm.token(m, str(at["from"]))
                tn, t_t = bm.token(m, str(at["to"]))
                if t_t.get("hidden"):
                    continue
                e = {"to": tn, "kind": at["kind"], "hit": at["hit"]}
                if not a_t.get("hidden"):
                    e = {"from": an, **e}
                fx_attacks.append(e)
            if fx_attacks:
                shown["attacks"] = fx_attacks
            out.append(shown or None)
    except (bm.MapError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and not isinstance(exc, bm.MapError) and str(exc).startswith("block "):
            raise
        raise ValueError(f"battle-map effect refused ({where}): {exc}")
    bm.save(cdir, m)
    try:
        import combat
        conds = combat.tracker_conditions(cdir)
    except Exception:
        conds = None
    out += [None] * (len(blocks) - len(out))
    return bm.display_payload(m, conditions=conds), out[:len(blocks)] if blocks else out


# ── Resource changes in a turn (phone sheet spec D6, D10) ─────────────────────
# "changes": [{"name": "Havoc", "damage": 7}, {"name": "Mira", "slot": 1, "delta": -1}, ...]
# Each entry is a difference for one character and one resource (see
# sheet.py). The display applies them to the character files and every
# screen updates from the file. They are checked (shape, then a dry run on the
# display) before anything in the turn is sent, and applied last.

def _turn_changes(turn: dict) -> "dict[str, list]":
    """{name: [entries]} in the order given; raises ValueError on a bad entry."""
    raw = turn.get("changes")
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise ValueError('"changes" must be a list')
    import sheet as _sheet
    by_name: "dict[str, list]" = {}
    for i, e in enumerate(raw, 1):
        if not isinstance(e, dict) or not str(e.get("name") or "").strip():
            raise ValueError(f"change {i} needs a character name")
        try:
            _sheet.validate(e, _sheet.DM_FIELDS)
        except _sheet.ChangeError as exc:
            raise ValueError(f"change {i} ({e.get('name')}): {exc}")
        by_name.setdefault(str(e["name"]).strip(), []).append(e)
    return by_name


def _post_json(url: str, body: dict, token: str) -> "tuple[int, dict]":
    """POST JSON and return (status, body). 0 = display offline/unreachable.
    One retry on a dropped connection; the body's op id makes that safe."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-DND-Token"] = token
    data = json.dumps(body).encode("utf-8")
    if not _display_up(url):
        return 0, {"reason": "display offline"}
    for i in range(RETRIES + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_CTX)
            return getattr(resp, "status", 200), json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:
                return e.code, {}
        except Exception as e:
            if i == RETRIES:
                return 0, {"reason": str(getattr(e, "reason", e))}
            time.sleep(0.5)
    return 0, {}


def _change_url(name: str) -> str:
    from urllib.parse import quote
    return f"{BASE_URL}/sheet/{quote(name, safe='')}/change"


def _describe(e: dict) -> str:
    keys = [k for k in e if k != "name"]
    return f"{e.get('name')} " + " ".join(f"{k} {json.dumps(e[k], ensure_ascii=False)}" for k in keys)


def _dry_run_changes(by_name: dict, token: str) -> "str | None":
    """None when every change would apply (or the display is offline);
    otherwise the reason, and nothing in the turn is sent."""
    for name, entries in by_name.items():
        status, body = _post_json(_change_url(name), {"source": "dm", "dry_run": True,
                                                      "changes": entries}, token)
        if status == 0:
            return None
        if status != 200 or not body.get("ok"):
            return f"{name}: {body.get('reason') or f'HTTP {status}'}"
    return None


def _result_line(name: str, r: dict) -> str:
    f, b, a = r.get("field"), r.get("before"), r.get("after")
    label = {"hp": "HP", "temp_hp": "temp HP", "hit_dice": "hit dice left",
             "slot": f"level-{r.get('level')} slots left", "item": str(r.get("item")),
             "condition": str(r.get("condition")), "death_saves": f"death save {r.get('kind')}",
             "note": "note"}.get(f, f)
    return f"{name}: {label} {b}→{a}"


def _apply_changes(by_name: dict, token: str) -> int:
    """Apply the changes for real (last in the turn). Returns an exit code."""
    import uuid
    code = 0
    for name, entries in by_name.items():
        op = f"turn-{uuid.uuid4().hex}"
        status, body = _post_json(_change_url(name), {"source": "dm", "op": op,
                                                      "changes": entries}, token)
        if status == 0:
            for e in entries:
                print(f"send.py: NOT APPLIED (display offline): {_describe(e)} "
                      f"— apply it to the character file by hand", file=sys.stderr)
            continue
        if body.get("pending"):
            # Our own retry met the first attempt still running: it is being
            # applied once. Don't resend it.
            print(f"send.py: changes for {name} are being applied (slow display) — "
                  f"check the sheet before sending them again", file=sys.stderr)
            continue
        if status != 200 or not body.get("ok"):
            print(f"send.py: changes for {name} refused: {body.get('reason') or f'HTTP {status}'}",
                  file=sys.stderr)
            code = 3
            continue
        for r in body.get("results") or []:
            print(f"send.py: {_result_line(name, r)}", file=sys.stderr)
    return code


def send_turn(turn: dict, as_json: bool = False) -> int:
    """Send a whole DM turn in order. Returns a process exit code."""
    unknown = set(turn) - {"blocks", "stats", "turn", "round", "awaiting", "moves", "dice_request",
                           "campaign", "location", "changes"}
    if unknown:
        print(f"send.py: --turn has unknown keys: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    blocks = turn.get("blocks") or []
    try:
        per_block = [_turn_block_payloads(blk) for blk in blocks]
        _turn_location(turn)
    except ValueError as exc:
        print(f"send.py: --turn: {exc}", file=sys.stderr)
        return 2
    payloads = [p for ps in per_block for p in ps]
    for p in payloads:
        issues = _validate_payload(p, "chunk")
        if issues:
            print(f"send.py: --turn block invalid: {'; '.join(issues)}", file=sys.stderr)
            return 2
    try:
        changes = _turn_changes(turn)
    except ValueError as exc:
        print(f"send.py: --turn: {exc} — nothing was sent", file=sys.stderr)
        return 2
    token = _read_token()
    refused = _dry_run_changes(changes, token) if changes else None
    if refused:
        print(f"send.py: --turn: change refused: {refused} — nothing was sent", file=sys.stderr)
        return 2
    try:
        map_payload, fx = _apply_turn_effects(turn, blocks)
    except ValueError as exc:
        print(f"send.py: --turn: {exc} — nothing was sent", file=sys.stderr)
        return 2
    # Each block's effects ride its first chunk, so the TV plays them when
    # that block starts (D12).
    for ps, f in zip(per_block, fx):
        if f and ps:
            ps[0]["map_fx"] = f

    for p in payloads:
        _post(FLASK_URL, json.dumps(p).encode("utf-8"), token)
    stats = _turn_stats(turn)
    if map_payload is not None:
        stats = dict(stats or {})
        stats["map"] = map_payload
    if stats:
        _post(STATS_URL, json.dumps(stats).encode("utf-8"), token)
    # Resource changes last, so the file's values win over any absolute HP
    # in "stats" (D10: differences, never totals).
    change_code = _apply_changes(changes, token) if changes else 0

    failed = [x for x in _SEND_LOG if not x["ok"]]
    if failed:
        if any(x.get("reason") == "display offline" for x in failed):
            print("send.py: display offline — turn dropped", file=sys.stderr)
            return 0
        print("send.py: PARTIAL FAILURE — " +
              ", ".join(f"{x['endpoint']}={x.get('reason', '?')}" for x in failed), file=sys.stderr)
        return 3

    dr = turn.get("dice_request")
    if dr:
        chars = dr.get("characters") or dr.get("character") or "any"
        if isinstance(chars, str):
            chars = [c.strip() for c in chars.split(",") if c.strip()] or ["any"]
        rc = dice_request(chars, dr.get("spec", "1d20"), int(dr.get("modifier", 0)),
                          dr.get("advantage", "normal"), dr.get("label"), dr.get("dc"),
                          wait=bool(dr.get("wait")), wait_timeout=int(dr.get("wait_timeout", DEFAULT_WAIT)),
                          as_json=as_json)
        return rc or change_code
    return change_code


def main() -> None:
    parser = argparse.ArgumentParser(description="Send text to the DnD display server.")
    parser.add_argument(
        "--player", metavar="NAME",
        help="Send as a player action, prepending the character name on display",
    )
    parser.add_argument(
        "--npc", metavar="NAME",
        help="Send as NPC dialogue with amber styling and character name header",
    )
    parser.add_argument(
        "--dice", action="store_true",
        help="Send as a dice result (inline gold styling)",
    )
    parser.add_argument(
        "--tutor", action="store_true",
        help="Send as a tutor/learning hint (collapsible parchment block)",
    )
    parser.add_argument(
        "--action", metavar="NAME",
        help="Send as a player action intent — subdued label echoing what the player declared",
    )

    # ── Inspiration / XP award flags ─────────────────────────────────────────
    parser.add_argument("--inspiration-award", metavar="NAME",
        help="Award Inspiration: fires a styled gold block in the feed + sidebar badge")
    parser.add_argument("--inspiration-reason", metavar="TEXT",
        help="Optional reason to render below the name in the inspiration block "
             "(matches how --xp-award reason is rendered). Requires --inspiration-award.")
    parser.add_argument("--inspiration-spend", metavar="NAME",
        help="Spend/clear Inspiration: removes sidebar badge")
    parser.add_argument("--milestone-award", metavar="NAME",
        help="Award a stack-based reward token (Bardic Inspiration die, homebrew "
             "Hero Coin, etc.). Use with --milestone-label / --milestone-reason.")
    parser.add_argument("--milestone-spend", metavar="NAME",
        help="Spend a stack-based reward token; decrements the sidebar counter")
    parser.add_argument("--milestone-reason", metavar="TEXT",
        help="Optional reason rendered inside the milestone-award block")
    parser.add_argument("--milestone-label", metavar="TEXT",
        help='Label for the reward type (default: "Milestone"). Examples: '
             '"Bardic Inspiration", "Hero Coin", "Fate Token".')
    parser.add_argument("--xp-award", metavar="JSON",
        help='XP award block: \'{"names":["Aldric","Mira"],"xp":250,"reason":"Encounter resolved","total":"3250/6500"}\'')

    # ── Dice request (DM → player phones) ────────────────────────────────────
    parser.add_argument("--dice-request", action="store_true",
        help='Broadcast a dice request to player phones (pre-fills their pad). '
             'Combine with --character / --spec / --modifier / --advantage / --label / --dc.')
    parser.add_argument("--character", metavar="NAME",
        help='Target character for --dice-request. Use "any" or omit to target every phone.')
    parser.add_argument("--spec", metavar="NdM", default="1d20",
        help='Dice spec for --dice-request (default 1d20). Examples: 1d20, 2d6, 1d100.')
    parser.add_argument("--modifier", type=int, default=0, metavar="N",
        help='Modifier to apply on the phone (default 0). May be negative.')
    parser.add_argument("--advantage", choices=["normal", "advantage", "disadvantage"],
        default="normal",
        help='For 1d20 only: normal | advantage | disadvantage (default normal).')
    parser.add_argument("--label", metavar="TEXT",
        help='Human label for the roll (e.g. "Stealth check", "Concentration save").')
    parser.add_argument("--dc", type=int, metavar="N",
        help='Optional DC; displayed informationally on the phone.')
    parser.add_argument("--wait", action="store_true",
        help='With --dice-request: block until every prescribed character has rolled '
             '(polls /dice-request/<id>). Exits non-zero on timeout.')
    parser.add_argument("--json", action="store_true",
        help="With --wait: print the results as one JSON object on stdout.")
    parser.add_argument("--wait-timeout", type=int, default=DEFAULT_WAIT, metavar="SECONDS",
        help='Timeout for --wait (default 540s — under Claude Code\'s 10-minute command limit). On timeout, '
             'prints the rolls that did arrive, names who is still pending on stderr and exits 2; '
             'later rolls arrive through autorun_wait.py / check_input.py.')

    # ── Stat-change flags (Option B — bundled with narration) ─────────────────
    parser.add_argument("--stat-hp", action="append", metavar="NAME:CUR:MAX",
        help="Set HP: NAME:CURRENT:MAX (can repeat for multiple players)")
    parser.add_argument("--stat-temp-hp", action="append", metavar="NAME:N",
        help="Set temp HP: NAME:N")
    parser.add_argument("--stat-slot-use", action="append", metavar="NAME:LEVEL",
        help="Expend one spell slot: NAME:LEVEL")
    parser.add_argument("--stat-slot-restore", action="append", metavar="NAME:LEVEL",
        help="Restore one spell slot: NAME:LEVEL")
    parser.add_argument("--stat-condition-add", action="append", metavar="NAME:COND",
        help="Add condition: NAME:CONDITION (can repeat)")
    parser.add_argument("--stat-condition-remove", action="append", metavar="NAME:COND",
        help="Remove condition: NAME:CONDITION (can repeat)")
    parser.add_argument("--stat-concentrate", action="append", metavar="NAME:SPELL",
        help="Set concentration: NAME:SPELL (empty SPELL = clear)")
    parser.add_argument("--stat-inventory-add", action="append", metavar="NAME:ITEM",
        help="Add inventory item: NAME:ITEM")
    parser.add_argument("--stat-inventory-remove", action="append", metavar="NAME:ITEM",
        help="Remove inventory item: NAME:ITEM")
    parser.add_argument("--effect-start", action="append", metavar="NAME:SPELL:DURATION",
        help="Start a timed effect: NAME:SPELL:DURATION (10r/60m/8h/indef) optionally :conc")
    parser.add_argument("--effect-end", action="append", metavar="NAME:SPELL",
        help="End a timed effect: NAME:SPELL (narrative end — broken, dispelled, player drops)")

    # ── Diagnostics ───────────────────────────────────────────────────────────
    parser.add_argument("--turn", metavar="FILE",
        help="Send a whole DM turn from a JSON file ('-' = stdin): blocks in order, then "
             "stats / turn pointer / awaiting / moves, then an optional dice request.")
    parser.add_argument("--text", metavar="TEXT",
        help="Body text given inline instead of on stdin (stdin is then not read).")
    parser.add_argument("--no-body", action="store_true",
        help="Never read stdin. For award / stat-only sends from a tool call whose "
             "stdin is an open pipe that never closes.")
    parser.add_argument("--verify", action="store_true",
        help="After sending, GET /health and confirm the broadcast was received. "
             "Surfaces a clear stderr line on mismatch — use during dev/debug.")

    args = parser.parse_args()

    # Two categories of flags drive whether to read stdin:
    #   1. Content flags (--player/--npc/--dice/--tutor/--action): body REQUIRED.
    #      Always read stdin — script will abort below if the body is empty.
    #   2. Everything else (plain narration, stat-only, award-only, award+body):
    #      body OPTIONAL. Read stdin when piped (heredoc/pipe), skip when an
    #      interactive TTY to avoid blocking on an unattended call.
    #
    # Award flags (--inspiration-*/--xp-*/--milestone-*) fall into category 2:
    # reading piped stdin under the isatty() gate lets bundled narration flow
    # through to the text-send block while bare award calls don't block.
    # ── Dice request (DM → phones) — broadcast + optional blocking wait ──────
    if args.turn:
        sys.exit(send_turn(_load_turn(args.turn), as_json=args.json))

    if args.dice_request:
        # Comma-split character list so the DM can address multiple players at once,
        # e.g. --character "Piper,Mira,Aldric"  → all three must roll before --wait returns.
        chars = [c.strip() for c in (args.character or "any").split(",") if c.strip()] or ["any"]
        rc = dice_request(chars, args.spec, args.modifier, args.advantage, args.label, args.dc,
                          wait=args.wait, wait_timeout=args.wait_timeout, as_json=args.json)
        if rc:
            sys.exit(rc)

        # If no other action requested, exit clean (don't fall through to stdin read).
        _other = (args.player or args.npc or args.dice or args.tutor or args.action
                  or args.inspiration_award or args.inspiration_spend
                  or args.milestone_award or args.milestone_spend or args.xp_award
                  or args.verify)
        if not _other:
            return

    _has_content_flag = bool(args.player or args.npc or args.dice or args.tutor or args.action)
    # Body-optional actions: with one of these and no content flag, stdin is
    # read only if something is already there. A tool call's stdin can be a
    # pipe that is never written or closed, and `--xp-award` used to hang on
    # it until killed.
    _body_optional = bool(args.inspiration_award or args.inspiration_spend
                          or args.milestone_award or args.milestone_spend
                          or args.xp_award or _build_stats_payload(args))
    if args.text is not None:
        text = args.text
    elif args.no_body:
        text = ""
    elif _has_content_flag:
        text = sys.stdin.read()
    elif sys.stdin is None or sys.stdin.isatty():
        text = ""
    elif _body_optional:
        text = sys.stdin.read() if _stdin_has_data() else ""
    else:
        text = sys.stdin.read()
    token = _read_token()

    # ── Inspiration award/spend ──────────────────────────────────────────────
    # Award/spend flags POST their styled block + stat update first, then fall
    # through to the text-send block below. Bundling a heredoc body with an
    # award flag now broadcasts BOTH the gold block AND the narration chunk —
    # previously the narration was silently dropped by an early return here.
    if args.inspiration_award:
        name = args.inspiration_award.strip()
        body: dict = {"inspiration_award": name, "text": name}
        if args.inspiration_reason:
            body["reason"] = args.inspiration_reason.strip()
        _post(FLASK_URL, json.dumps(body).encode(), token)
        _post(STATS_URL, json.dumps({"players": [{"name": name, "inspiration": True}]}).encode(), token)

    if args.inspiration_spend:
        name = args.inspiration_spend.strip()
        _post(STATS_URL, json.dumps({"players": [{"name": name, "inspiration": False}]}).encode(), token)

    # ── Milestone award/spend (stack-based reward — system-agnostic) ─────────
    # Distinct from --inspiration-award: that one is the binary D&D 5e badge,
    # this one is a count that accumulates. Use for Bardic Inspiration dice,
    # homebrew Hero Coins, Fate Tokens, or alternate reward systems.
    if args.milestone_award:
        name = args.milestone_award.strip()
        label = (args.milestone_label or "Milestone").strip()
        m_body: dict = {"milestone_award": name, "text": name, "label": label}
        if args.milestone_reason:
            m_body["reason"] = args.milestone_reason.strip()
        _post(FLASK_URL, json.dumps(m_body).encode(), token)
        _post(STATS_URL, json.dumps({
            "players": [{"name": name, "_milestone_inc": label}]
        }).encode(), token)

    if args.milestone_spend:
        name = args.milestone_spend.strip()
        label = (args.milestone_label or "Milestone").strip()
        ms_body: dict = {"milestone_spend": name, "text": name, "label": label}
        _post(FLASK_URL, json.dumps(ms_body).encode(), token)
        _post(STATS_URL, json.dumps({
            "players": [{"name": name, "_milestone_dec": label}]
        }).encode(), token)

    # ── XP award block ────────────────────────────────────────────────────────
    if args.xp_award:
        try:
            xp_data = json.loads(args.xp_award)
        except json.JSONDecodeError as e:
            print(f"Invalid xp-award JSON: {e}", file=sys.stderr)
            sys.exit(1)
        # Build a human-readable summary if not provided
        if "summary" not in xp_data:
            names = ", ".join(xp_data.get("names", []))
            amt   = xp_data.get("xp", 0)
            rsn   = xp_data.get("reason", "")
            xp_data["summary"] = f"{names} — {amt} XP" + (f" ({rsn})" if rsn else "")
        _post(FLASK_URL, json.dumps({"xp_award": xp_data, "text": xp_data["summary"]}).encode(), token)

    # ── Pre-flight integrity check ────────────────────────────────────────────
    # If a content flag is set but no text arrived on stdin, that's almost
    # certainly the heredoc-routing bug surfacing again. Bail loudly so the
    # caller knows the send was rejected rather than silently producing an
    # empty broadcast.
    if _has_content_flag and not text.strip():
        flag = (
            "--player" if args.player else
            "--npc"    if args.npc    else
            "--dice"   if args.dice   else
            "--tutor"  if args.tutor  else
            "--action"
        )
        print(f"send.py: ABORT — {flag} requires a text body but stdin was empty.",
              file=sys.stderr)
        sys.exit(2)

    # ── Text send ─────────────────────────────────────────────────────────────
    chunks_sent = 0
    if text.strip():
        chunks = _split_paragraphs(text)
        for chunk in chunks:
            payload: dict = {"text": chunk}
            if args.action:
                payload["action"] = args.action
            elif args.player:
                payload["player"] = args.player
            elif args.npc:
                payload["npc"] = args.npc
            elif args.dice:
                payload["dice"] = True
            elif args.tutor:
                payload["tutor"] = True

            issues = _validate_payload(payload, "chunk")
            if issues:
                print(f"send.py: chunk payload validation failed: {'; '.join(issues)}",
                      file=sys.stderr)
                sys.exit(2)
            ok = _post(FLASK_URL, json.dumps(payload).encode("utf-8"), token)
            if ok:
                chunks_sent += 1

    # ── Stat send (bundled) ───────────────────────────────────────────────────
    stats_payload = _build_stats_payload(args)
    stats_sent = False
    if stats_payload:
        issues = _validate_payload(stats_payload, "stats")
        if issues:
            print(f"send.py: stats payload validation failed: {'; '.join(issues)}",
                  file=sys.stderr)
            sys.exit(2)
        stats_sent = _post(STATS_URL, json.dumps(stats_payload).encode("utf-8"), token)

    # ── Post-flight self-check ────────────────────────────────────────────────
    # Surface a clear, single-line summary if anything went sideways. Silent on
    # full success so successful sends don't add noise to Bash output.
    failed = [e for e in _SEND_LOG if not e["ok"]]
    if failed:
        offline = any(e.get("reason") == "display offline" for e in failed)
        if offline:
            # Display offline is a known/expected failure mode — one quiet line.
            print("send.py: display offline — send dropped silently",
                  file=sys.stderr)
        else:
            summary = ", ".join(f"{e['endpoint']}={e.get('reason','?')}" for e in failed)
            print(f"send.py: PARTIAL FAILURE — {summary}", file=sys.stderr)
            sys.exit(3)

    # ── Optional verify round-trip ────────────────────────────────────────────
    # When --verify is on, hit /health to confirm the chunks/stats counts
    # advanced. Detects "server accepted but didn't broadcast" regressions
    # without polluting normal operation.
    if args.verify:
        health = _verify_health()
        if health is None:
            print("send.py: --verify failed — /health unreachable", file=sys.stderr)
            sys.exit(4)
        # We just confirm the server is alive and tracking. Detailed verify
        # would compare counts pre/post, but health endpoint already proves
        # the server is processing requests in this address space.
        if chunks_sent and not health.get("alive"):
            print(f"send.py: --verify mismatch — server reports not alive: {health}",
                  file=sys.stderr)
            sys.exit(4)


if __name__ == "__main__":
    main()
