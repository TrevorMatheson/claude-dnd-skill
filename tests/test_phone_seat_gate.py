"""Web app plan step S13: the game server's routes for sessions and seats.

AC12 — A ticket older than about 60 seconds, reused, or with a bad signature
       is refused by the game server.
AC13 — A seated player who reloads or re-enters the code gets the same seat.
D5   — Cookies are HttpOnly, SameSite=Lax and signed; Secure only when
       MYDM_COOKIE_SECURE is on (plain-http phones refuse Secure cookies).
D22  — Answer A: the code is the way in. During a code session a seated
       character can be acted for only by its seat or by the laptop
       (loopback); unseated characters work as today; with no session
       nothing changes.
D23  — The game server checks the ticket and seats the player.
D24  — Seats survive drops.
D40  — No Approve/Deny card for players who join by code.

Everything goes through the real Flask app (dnd-display-app.py) with the test
client; "another device" is REMOTE_ADDR 192.168.1.x, the laptop is 127.0.0.1.

API this file assumes, beyond tests/test_seat_ticket.py and tests/test_seats.py:

    The app uses `import seats` and `import host_notes` from its own folder
    (one shared module state with these tests).

    POST /session/start   JSON {"command": seat_ticket.make_command(secret,
                          {"op": "start", "code", "campaign", "site_url",
                           "host_identity", "rule"})}  -> 2xx, session begins.
    POST /session/end     JSON {"command": make_command(secret, {"op": "end"})}
                          A valid signed command is enough from any address
                          (it does not also need X-DND-Token); without one,
                          only _host_only() (token + loopback) may call.
                          Otherwise 403 and nothing changes.
    GET  /session         200 {"active": bool, "code": str | None}

    GET /phone?ticket=T   Good ticket: 302 to /phone?char=<Name> with
                          Set-Cookie mydm_seat=<signed seat id>; HttpOnly;
                          SameSite=Lax; Secure only when the environment has
                          MYDM_COOKIE_SECURE on (read when the cookie is set).
                          Adds the character to stats.players from
                          <campaign>/characters/<Name>.md if missing and
                          broadcasts the stats; writes the host note
                          "<Name> joined as a level 1 <species> <class>; sheet
                          at characters/<Name>.md" (host_notes, never
                          broadcast). A refused ticket sets no seat cookie and
                          does not redirect to /phone?char=.
    GET /phone            During a session, from another device with no valid
                          seat: 302 to <site_url>/join/<CODE>. From loopback,
                          with a valid seat, or with no session: 200.

    _seat_gate in /player-input/stage (and /ready, /unstage, /skip,
    /player-input, /player-input/dice, /sheet/<n>/change, /map/move,
    /mic/*, /stt): 403 {"seat": "other"|"removed", "join": "<site>/join/<CODE>"}
    when a seated character is acted for by anyone but its seat or loopback.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import unittest
import uuid
from unittest import mock
from urllib.parse import parse_qs, quote, urlparse

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
SCRIPTS = REPO / "skills" / "dnd" / "scripts"
for _p in (str(DISPLAY), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

TOKEN = "qa-lan-token"
SITE = "http://192.168.1.10:5000"
CODE = "ABCD"
LOCAL = {"REMOTE_ADDR": "127.0.0.1"}
HOST_PREFIX = "[Host — private, don't narrate this]: "


def _sheet(name, race, cls):
    return (f"# {name}\n**Player:** QA  **Campaign:** qa  **Last Updated:** 2026-12-03\n\n"
            f"## Identity\n- **Race:** {race} | **Class:** {cls} | **Level:** 1 | **Background:** Soldier\n"
            f"- **Alignment:** Neutral | **XP:** 0 / 300\n\n"
            f"## Combat Stats\n- **HP:** 12 / 12 | **Temp HP:** 0\n"
            f"- **AC:** 15 | **Initiative:** +1 | **Speed:** 30 ft.\n")


_APP = None


def _app():
    global _APP
    if _APP is None:
        spec = importlib.util.spec_from_file_location(f"dnd_display_app_seats_{uuid.uuid4().hex[:6]}",
                                                      str(DISPLAY / "dnd-display-app.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _APP = mod
    return _APP


def _run(script: str, timeout: int = 60) -> str:
    r = subprocess.run([sys.executable, str(DISPLAY / script)], capture_output=True,
                       timeout=timeout, env=dict(os.environ), cwd=str(REPO))
    return r.stdout.decode("utf-8", errors="replace")


def _remote(n=50):
    return {"REMOTE_ADDR": f"192.168.1.{n}"}


class _Base(unittest.TestCase):
    """A sandbox campaign (Havoc, Mira, Anony), the LAN token on, broadcasts
    captured, no session to start with."""

    def setUp(self):
        self.app = _app()
        # Imported here so each test fails on its own while they are missing.
        self.st = importlib.import_module("seat_ticket")
        self.seats = importlib.import_module("seats")
        self.hn = importlib.import_module("host_notes")
        self.secret = self.st.shared_secret()
        self.rt = pathlib.Path(os.path.dirname(self.app.QUEUE_FILE))

        root = pathlib.Path(os.environ["DND_CAMPAIGN_ROOT"])
        self.camp_name = f"seats-{uuid.uuid4().hex[:8]}"
        self.camp = root / "campaigns" / self.camp_name
        (self.camp / "characters").mkdir(parents=True)
        (self.camp / "state.md").write_text("# State\n\n## Session Flags\n", encoding="utf-8")
        for n, r, c in (("Havoc", "Human", "Fighter"), ("Mira", "Elf", "Wizard"), ("Anony", "Halfling", "Rogue")):
            (self.camp / "characters" / f"{n}.md").write_text(_sheet(n, r, c), encoding="utf-8")
        self.addCleanup(shutil.rmtree, str(self.camp), True)
        camp_file = pathlib.Path(self.app.CAMP_FILE)
        camp_file.parent.mkdir(parents=True, exist_ok=True)
        old = camp_file.read_bytes() if camp_file.exists() else None
        camp_file.write_text(self.camp_name, encoding="utf-8")
        self.addCleanup(lambda: camp_file.write_bytes(old) if old is not None else camp_file.unlink())

        a = self.app
        for attr, val in (("_lan_token", TOKEN), ("_REQUIRE_APPROVAL", False), ("_expected_count", 5),
                          ("_autorun_threshold", None)):
            self.addCleanup(setattr, a, attr, getattr(a, attr))
            setattr(a, attr, val)
        old_stats = json.loads(json.dumps(a._current_stats))
        self.addCleanup(lambda: (a._current_stats.clear(), a._current_stats.update(old_stats)))
        a._current_stats.clear()
        a._current_stats.update({"players": [{"name": "Mira"}, {"name": "Anony"}]})
        a._staged.clear()
        self.addCleanup(a._staged.clear)
        a._rate_buckets.clear()
        self.sent = []
        p = mock.patch.object(a, "_broadcast", side_effect=self.sent.append)
        p.start()
        self.addCleanup(p.stop)
        self._dev_snapshot = (set(a._approved_devices), set(a._denied_devices), dict(a._pending_devices))
        self.addCleanup(self._restore_devices)

        self.seats.end()
        self.addCleanup(self.seats.end)
        self._wipe()
        self.addCleanup(self._wipe)

    def _restore_devices(self):
        a = self.app
        appr, den, pend = self._dev_snapshot
        a._approved_devices.clear(); a._approved_devices.update(appr)
        a._denied_devices.clear(); a._denied_devices.update(den)
        a._pending_devices.clear(); a._pending_devices.update(pend)
        a._persist_approved_devices()
        a._persist_pending_devices()

    def _wipe(self):
        self.hn.clear(self.rt)
        for n in (".input_queue", ".rewind_note", ".autorun-session"):
            try:
                (self.rt / n).unlink()
            except OSError:
                pass

    # ── helpers ──
    def command(self, payload):
        return {"command": self.st.make_command(self.secret, payload)}

    def start_session(self):
        r = self.app.app.test_client().post("/session/start", environ_base=LOCAL, json=self.command({
            "op": "start", "code": CODE, "campaign": self.camp_name, "site_url": SITE,
            "host_identity": "user:1", "rule": {"need": "all"}}))
        self.assertLess(r.status_code, 300, f"/session/start: {r.status_code} {r.get_data(as_text=True)[:200]}")
        self.assertEqual((self.seats.current() or {}).get("code"), CODE)

    def ticket(self, character="Havoc", identity="user:1", code=CODE, host=False, name="Trev"):
        return self.st.make_ticket(self.secret, {
            "jti": uuid.uuid4().hex, "campaign": self.camp_name, "code": code,
            "character": character, "identity": identity, "name": name, "host": host})

    def redeem(self, client, ticket, ip=50):
        return client.get("/phone?ticket=" + quote(ticket, safe=""), environ_base=_remote(ip))

    def seat_device(self, character="Havoc", identity="user:1", ip=50):
        """A phone client holding a seat for `character`."""
        c = self.app.app.test_client()
        r = self.redeem(c, self.ticket(character, identity), ip)
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:200])
        return c

    def stage(self, client, character, ip=50, device="qa-dev", text="I look around"):
        return client.post("/player-input/stage", environ_base=_remote(ip) if ip else LOCAL,
                           json={"character": character, "text": text},
                           headers={"X-DND-Token": TOKEN, "X-DND-Device": device})

    @staticmethod
    def seat_cookie(resp):
        for h in resp.headers.getlist("Set-Cookie"):
            if h.startswith("mydm_seat="):
                return h
        return None

    def broadcast_text(self):
        return json.dumps(self.sent, ensure_ascii=False, default=str)


# ─── tickets at /phone ───────────────────────────────────────────────────────

class TestTicketAtPhone(_Base):
    def setUp(self):
        super().setUp()
        self.start_session()

    def test_good_ticket_redirects_with_seat_cookie(self):
        r = self.redeem(self.app.app.test_client(), self.ticket())
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:200])
        loc = urlparse(r.headers["Location"])
        self.assertEqual(loc.path, "/phone")
        self.assertEqual(parse_qs(loc.query).get("char"), ["Havoc"])
        self.assertIsNotNone(self.seat_cookie(r), "no mydm_seat cookie")
        self.assertIsNotNone(self.seats.for_character("Havoc"))

    def test_cookie_flags_default_http(self):
        env = {k: v for k, v in os.environ.items() if k != "MYDM_COOKIE_SECURE"}
        with mock.patch.dict(os.environ, env, clear=True):
            r = self.redeem(self.app.app.test_client(), self.ticket())
        ck = self.seat_cookie(r) or ""
        flags = [f.strip().lower() for f in ck.split(";")]
        self.assertIn("httponly", flags, ck)
        self.assertIn("samesite=lax", flags, ck)
        self.assertNotIn("secure", flags, "Secure on plain http: phones would drop the seat (D5)")

    def test_cookie_secure_when_configured(self):
        with mock.patch.dict(os.environ, {"MYDM_COOKIE_SECURE": "1"}):
            r = self.redeem(self.app.app.test_client(), self.ticket())
        ck = self.seat_cookie(r) or ""
        flags = [f.strip().lower() for f in ck.split(";")]
        self.assertIn("secure", flags, ck)
        self.assertIn("httponly", flags, ck)
        self.assertIn("samesite=lax", flags, ck)

    def test_cookie_value_is_signed_not_the_bare_seat_id(self):
        r = self.redeem(self.app.app.test_client(), self.ticket())
        value = (self.seat_cookie(r) or "mydm_seat=").split(";")[0].split("=", 1)[1]
        seat_id = self.seats.for_character("Havoc")["id"]
        self.assertNotEqual(value.strip('"'), seat_id, "the seat cookie must be signed (D5)")

    def _refused(self, r):
        self.assertIsNone(self.seat_cookie(r), "a refused ticket set a seat cookie")
        if r.status_code in (301, 302, 303, 307, 308):
            loc = urlparse(r.headers["Location"])
            self.assertNotIn("char", parse_qs(loc.query), "a refused ticket was sent to the play page")

    def test_61_second_old_ticket_refused(self):
        T0 = time.time()
        with mock.patch("time.time", return_value=T0):
            t = self.ticket()
        with mock.patch("time.time", return_value=T0 + 61):
            r = self.redeem(self.app.app.test_client(), t)
        self._refused(r)
        self.assertIsNone(self.seats.for_character("Havoc"))

    def test_same_ticket_twice_refused(self):
        t = self.ticket()
        self.assertEqual(self.redeem(self.app.app.test_client(), t).status_code, 302)
        self._refused(self.redeem(self.app.app.test_client(), t, ip=51))

    def test_tampered_ticket_refused(self):
        t = self.ticket()
        cut = t.rfind(".")
        mid = cut + 1 + (len(t) - cut - 1) // 2
        bad = t[:mid] + ("B" if t[mid] != "B" else "C") + t[mid + 1:]
        self._refused(self.redeem(self.app.app.test_client(), bad))
        self.assertIsNone(self.seats.for_character("Havoc"))

    def test_ticket_for_another_code_refused(self):
        self._refused(self.redeem(self.app.app.test_client(), self.ticket(code="WXYZ")))
        self.assertIsNone(self.seats.for_character("Havoc"))


# ─── same seat ───────────────────────────────────────────────────────────────

class TestSameSeat(_Base):
    def setUp(self):
        super().setUp()
        self.start_session()

    def test_reload_keeps_the_seat(self):
        c = self.seat_device("Havoc")
        seat_id = self.seats.for_character("Havoc")["id"]
        r = c.get("/phone?char=Havoc", environ_base=_remote(50))
        self.assertEqual(r.status_code, 200, "a seated phone reloading /phone was sent away")
        self.assertEqual(len(self.seats.all()), 1)
        self.assertEqual(self.seats.for_character("Havoc")["id"], seat_id)
        self.assertEqual(self.stage(c, "Havoc").status_code, 204)

    def test_second_ticket_same_identity_same_seat(self):
        self.seat_device("Havoc", "user:1")
        seat_id = self.seats.for_character("Havoc")["id"]
        c2 = self.seat_device("Havoc", "user:1", ip=52)     # re-entered the code
        self.assertEqual(len(self.seats.all()), 1)
        self.assertEqual(self.seats.for_character("Havoc")["id"], seat_id)
        self.assertEqual(self.stage(c2, "Havoc", ip=52).status_code, 204)

    def test_second_identity_refused_for_a_seated_character(self):
        self.seat_device("Havoc", "user:1")
        r = self.redeem(self.app.app.test_client(), self.ticket("Havoc", "guest:k2"), ip=53)
        self.assertIsNone(self.seat_cookie(r))
        self.assertEqual(self.seats.for_character("Havoc")["identity"], "user:1")


# ─── the seat gate (answer A) ────────────────────────────────────────────────

class TestSeatGate(_Base):
    def setUp(self):
        super().setUp()
        self.start_session()
        self.havoc = self.seat_device("Havoc", "user:1", ip=50)
        self.mira = self.seat_device("Mira", "guest:k2", ip=51)

    def test_own_seat_stages(self):
        self.assertEqual(self.stage(self.havoc, "Havoc", ip=50).status_code, 204)
        self.assertIn("Havoc", self.app._staged)

    def test_other_seat_is_refused(self):
        r = self.stage(self.mira, "Havoc", ip=51)
        self.assertEqual(r.status_code, 403, r.get_data(as_text=True)[:200])
        body = r.get_json(silent=True) or {}
        self.assertEqual(body.get("seat"), "other", body)
        self.assertEqual(body.get("join"), f"{SITE}/join/{CODE}", body)
        self.assertNotIn("Havoc", self.app._staged)

    def test_no_seat_from_another_device_is_refused(self):
        r = self.stage(self.app.app.test_client(), "Havoc", ip=60, device="stranger")
        self.assertEqual(r.status_code, 403)
        self.assertIn("seat", r.get_json(silent=True) or {})
        self.assertNotIn("Havoc", self.app._staged)

    def test_laptop_acts_for_a_seated_character(self):
        r = self.stage(self.app.app.test_client(), "Havoc", ip=None, device="laptop")
        self.assertEqual(r.status_code, 204)

    def test_unseated_character_works_as_today(self):
        for who, client, ip in (("seat holder", self.mira, 51),
                                ("no seat", self.app.app.test_client(), 61)):
            with self.subTest(who=who):
                self.app._staged.clear()
                self.assertEqual(self.stage(client, "Anony", ip=ip, device=f"d-{ip}").status_code, 204)
                self.assertIn("Anony", self.app._staged)

    def test_removed_seat_is_told_so(self):
        self.seats.remove(self.seats.for_character("Havoc")["id"])
        r = self.stage(self.havoc, "Havoc", ip=50)
        self.assertEqual(r.status_code, 403)
        self.assertEqual((r.get_json(silent=True) or {}).get("seat"), "removed")

    def test_other_gated_routes_refuse_another_seat(self):
        bodies = {
            "/player-input/ready":   {"character": "Havoc", "ready": True},
            "/player-input/unstage": {"character": "Havoc"},
            "/player-input/skip":    {"character": "Havoc"},
            "/player-input":         {"character": "Havoc", "text": "I attack"},
            "/player-input/dice":    {"character": "Havoc", "spec": "1d20", "modifier": 0, "faces": [10]},
        }
        for route, body in bodies.items():
            with self.subTest(route=route):
                self.app._rate_buckets.clear()
                r = self.mira.post(route, json=body, environ_base=_remote(51),
                                   headers={"X-DND-Token": TOKEN, "X-DND-Device": "qa-dev"})
                self.assertEqual(r.status_code, 403, f"{route}: {r.status_code}")
                self.assertEqual((r.get_json(silent=True) or {}).get("seat"), "other")


class TestPhoneWayIn(_Base):
    """D22, answer A: during a code session the way in is the code."""

    def test_no_seat_during_session_goes_to_join(self):
        self.start_session()
        r = self.app.app.test_client().get("/phone?char=Havoc", environ_base=_remote(70))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["Location"], f"{SITE}/join/{CODE}")

    def test_laptop_needs_no_seat(self):
        self.start_session()
        self.assertEqual(self.app.app.test_client().get("/phone", environ_base=LOCAL).status_code, 200)

    def test_no_session_phone_and_staging_as_today(self):
        self.assertIsNone(self.seats.current())
        c = self.app.app.test_client()
        self.assertEqual(c.get("/phone?char=Havoc", environ_base=_remote(71)).status_code, 200)
        self.app._current_stats["players"].append({"name": "Havoc"})
        self.assertEqual(self.stage(c, "Havoc", ip=71, device="d-71").status_code, 204)
        self.assertEqual(c.get("/session", environ_base=_remote(71)).get_json(),
                         {"active": False, "code": None})


# ─── D40: no approval card ───────────────────────────────────────────────────

class TestNoApprovalCard(_Base):
    def setUp(self):
        super().setUp()
        self.app._REQUIRE_APPROVAL = True     # DND_REQUIRE_APPROVAL=1
        self.start_session()

    def test_seated_device_stages_without_a_device_request(self):
        c = self.seat_device("Havoc", ip=80)
        r = self.stage(c, "Havoc", ip=80, device=f"new-phone-{uuid.uuid4().hex[:6]}")
        self.assertEqual(r.status_code, 204, r.get_data(as_text=True)[:200])
        self.assertNotIn("device_request", self.broadcast_text())

    def test_unseated_device_still_waits_for_approval(self):
        # Control: the gate is really on in this test.
        r = self.stage(self.app.app.test_client(), "Anony", ip=81, device=f"other-{uuid.uuid4().hex[:6]}")
        self.assertEqual(r.status_code, 202)
        self.assertIn("device_request", self.broadcast_text())


# ─── the joiner reaches the party and the DM ─────────────────────────────────

class TestJoiner(_Base):
    def setUp(self):
        super().setUp()
        self.start_session()

    def test_joiner_added_to_stats_players_and_broadcast(self):
        self.seat_device("Havoc")
        names = [p.get("name") for p in self.app._current_stats.get("players", [])]
        self.assertIn("Havoc", names)
        self.assertEqual(names.count("Havoc"), 1)
        self.assertTrue(any(isinstance(m.get("stats"), dict)
                            and "Havoc" in [p.get("name") for p in m["stats"].get("players", [])]
                            for m in self.sent), "the new party was not broadcast")
        # Seated and in the party: the phone can play at once.
        self.assertEqual(self.stage(self.seat_device("Havoc", ip=55), "Havoc", ip=55).status_code, 204)

    def test_rejoin_does_not_duplicate_the_player(self):
        self.seat_device("Havoc")
        self.seat_device("Havoc", ip=56)
        names = [p.get("name") for p in self.app._current_stats.get("players", [])]
        self.assertEqual(names.count("Havoc"), 1)

    def test_host_note_in_next_check_input_and_never_broadcast(self):
        self.seat_device("Havoc")
        lines = self.hn.peek(self.rt)
        self.assertEqual(len(lines), 1, lines)
        note = lines[0]
        self.assertTrue(note.startswith(HOST_PREFIX + "Havoc joined as a level 1 "), note)
        self.assertIn("human", note.lower())
        self.assertIn("fighter", note.lower())
        self.assertIn("characters/Havoc.md", note)
        self.assertNotIn("joined as", self.broadcast_text())
        self.assertNotIn("Host —", self.broadcast_text())

        self.rt.mkdir(parents=True, exist_ok=True)
        pathlib.Path(self.app.QUEUE_FILE).write_text("[Mira]: I wave", encoding="utf-8")
        out = _run("check_input.py")
        self.assertIn(note, out, out)
        self.assertLess(out.index(note), out.index("[Mira]: I wave"), out)
        self.assertEqual(self.hn.peek(self.rt), [], "the host note is read once")


# ─── signed commands ─────────────────────────────────────────────────────────

class TestSignedCommands(_Base):
    def post(self, route, body, ip=77, headers=None):
        return self.app.app.test_client().post(route, json=body, environ_base=_remote(ip),
                                               headers=headers or {})

    def start_payload(self):
        return {"op": "start", "code": CODE, "campaign": self.camp_name, "site_url": SITE,
                "host_identity": "user:1", "rule": {}}

    def test_start_without_command_from_lan_is_403(self):
        for body in ({}, {"code": CODE, "campaign": self.camp_name}, {"command": ""}, {"command": "junk"}):
            with self.subTest(body=body):
                self.assertEqual(self.post("/session/start", body).status_code, 403)
                self.assertIsNone(self.seats.current())

    def test_start_with_token_but_not_loopback_is_403(self):
        r = self.post("/session/start", self.start_payload(), headers={"X-DND-Token": TOKEN})
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(self.seats.current())

    def test_start_with_wrong_secret_is_403(self):
        bad = self.st.make_command("not-the-shared-secret-" + "v" * 32, self.start_payload())
        self.assertEqual(self.post("/session/start", {"command": bad}).status_code, 403)
        self.assertIsNone(self.seats.current())

    def test_start_with_a_ticket_as_command_is_403(self):
        t = self.st.make_ticket(self.secret, {**self.start_payload(), "jti": uuid.uuid4().hex,
                                              "character": "Havoc", "identity": "user:1",
                                              "name": "Trev", "host": True})
        self.assertEqual(self.post("/session/start", {"command": t}).status_code, 403)
        self.assertIsNone(self.seats.current())

    def test_start_with_stale_command_is_403(self):
        T0 = time.time()
        with mock.patch("time.time", return_value=T0):
            cmd = self.command(self.start_payload())
        with mock.patch("time.time", return_value=T0 + 31):
            r = self.post("/session/start", cmd)
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(self.seats.current())

    def test_start_with_valid_command_from_lan_works(self):
        r = self.post("/session/start", self.command(self.start_payload()))
        self.assertLess(r.status_code, 300, r.get_data(as_text=True)[:200])
        self.assertEqual(self.seats.current()["code"], CODE)
        got = self.app.app.test_client().get("/session", environ_base=_remote(78)).get_json()
        self.assertEqual(got, {"active": True, "code": CODE})

    def test_end_needs_a_command_too(self):
        self.start_session()
        self.assertEqual(self.post("/session/end", {}).status_code, 403)
        self.assertEqual(self.seats.current()["code"], CODE)
        r = self.post("/session/end", self.command({"op": "end"}))
        self.assertLess(r.status_code, 300)
        self.assertIsNone(self.seats.current())


if __name__ == "__main__":
    unittest.main()
