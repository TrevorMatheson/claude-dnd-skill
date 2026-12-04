"""Web app plan step S17: the game server's host routes (Host tab and /host).

AC21 — The Host tab appears only on the owner's /phone. Its replay, rewind,
       private correction, pause/resume, Remove and end-session controls
       work. A correction reaches the DM and never appears on the TV. Remove
       sends that phone back to the join page. Ending the session expires
       the code.
D38  — A Host tab on /phone for the campaign owner; the laptop offers the
       same controls (GET /host, loopback only).
D39  — What the Host tab does: replay, rewind, private correction,
       pause/resume, seat list with Remove, end session.
D40  — Remove replaces the TV's Deny card for players who joined by code.

Everything goes through the real Flask app, reusing the session and seat
fixtures of tests/test_phone_seat_gate.py (_Base): a code session ABCD, the
LAN token on, "another device" is REMOTE_ADDR 192.168.1.x, the laptop is
127.0.0.1. Here Havoc's seat is the host's (ticket host=True, 192.168.1.50)
and Mira's is a guest's (192.168.1.51). Every request carries the LAN token,
as every page served does (the token alone is not the gate).

Every broadcast is captured (and still reaches the real /stream queues), and
real /stream connections are opened for the TV, the host's phone and Mira's
phone, so "no payload on /stream" covers both broadcasts and targeted sends.

API this file assumes (plan Shape, "Host routes"):

    Gate: every /host* route answers 403 to a non-host seat and to a request
    with no seat from a non-loopback address; the host's seat (from its
    phone) and loopback (the laptop) may call. A refused call changes nothing.

    GET  /host                  The laptop's page. Loopback only: 200 HTML
                                that loads /static/phone/host.js. 403 from
                                any other address, the host's phone included
                                (the phone has its Host tab instead).
    POST /host/replay {seq}     2xx; broadcasts {"host_replay": {"seq": seq}}
                                (the TV looks the block up and plays it, or
                                refuses while live voice speaks; see
                                tests/test_tv_host_cmds.py). A seq that is not
                                an integer: 400 and no broadcast.
    POST /host/pause {paused}   2xx; broadcasts {"narration_paused": bool}.
                                /stream replays {"narration_paused": bool} on
                                connect.
    POST /host/correction {text}
                                204; the text goes to host_notes (so the next
                                check_input.py prints it as "[Host — private,
                                don't narrate this]: <text>" in front of the
                                input) and is in NO /stream payload. Empty
                                text: 400 and no note.
    POST /host/seats/<id>/remove
                                2xx; seats.remove(id); the removed seat's
                                cookie then gets 403 {"seat": "removed"} on
                                /player-input/stage; that seat's open /stream
                                connections get {"seat_removed": {"seat": id,
                                "join": "<site>/join/<CODE>"}}, and no other
                                stream does; the new seat list is broadcast
                                ({"seats": [...]} without the seat). Unknown
                                id: 404.
    POST /host/end              2xx; the session ends: GET /session is
                                {"active": false, "code": null}; broadcasts
                                {"room": null} and {"session_ended": ...}.
    POST /rewind                Unchanged (token only): from the host's phone
                                it works exactly as from the TV.

    GET /phone (templates/phone.html, `is_host`): the host's seat gets the
    fourth tab (data-tab="host"), the pane (id="pane-host") and
    /static/phone/host.js; any other seat and the laptop's /phone do not.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
from unittest import mock

from tests import test_phone_seat_gate as G

TOKEN = G.TOKEN
SITE = G.SITE
CODE = G.CODE
LOCAL = G.LOCAL
HOST_PREFIX = G.HOST_PREFIX
JOIN = f"{SITE}/join/{CODE}"
SEQ = 7
CORRECTION = "That NPC is dead, Brother Aldous died in the fire"

HOST_IP, PLAYER_IP, STRANGER_IP = 50, 51, 60


class _HostBase(G._Base):
    """A session with Havoc seated as the host and Mira as a guest; broadcasts
    captured and passed through to real /stream queues."""

    def setUp(self):
        real_broadcast = G._app()._broadcast
        super().setUp()
        a = self.app
        p = mock.patch.object(a, "_broadcast",
                              side_effect=lambda pl: (self.sent.append(pl), real_broadcast(pl))[1])
        p.start()
        self.addCleanup(p.stop)

        # One narration block with a known seq, for replay.
        old_log = list(a._text_log)
        self.addCleanup(lambda: (a._text_log.clear(), a._text_log.extend(old_log)))
        a._text_log.append({"seq": SEQ, "text": "The bell tolls once over the drowned chapel."})

        self.start_session()
        self.host = self.seat_host()
        self.player = self.seat_device("Mira", "guest:k2", ip=PLAYER_IP)
        self.host_id = self.seats.for_character("Havoc")["id"]
        self.mira_id = self.seats.for_character("Mira")["id"]
        self.assertTrue(self.seats.get(self.host_id)["host"])
        self.assertFalse(self.seats.get(self.mira_id)["host"])
        self.hn.clear(self.rt)          # the two join notes are not under test
        self.sent.clear()

    # ── helpers ──
    def seat_host(self):
        c = self.app.app.test_client()
        t = self.st.make_ticket(self.secret, {
            "jti": os.urandom(8).hex(), "campaign": self.camp_name, "code": CODE,
            "character": "Havoc", "identity": "user:1", "name": "Trev", "host": True})
        r = self.redeem(c, t, HOST_IP)
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:200])
        return c

    def caller(self, who):
        """(client, environ) for 'host', 'player', 'stranger' or 'laptop'."""
        if who == "host":
            return self.host, G._remote(HOST_IP)
        if who == "player":
            return self.player, G._remote(PLAYER_IP)
        if who == "stranger":
            return self.app.app.test_client(), G._remote(STRANGER_IP)
        if who == "laptop":
            return self.app.app.test_client(), LOCAL
        raise ValueError(who)

    def post(self, who, route, body=None):
        c, env = self.caller(who)
        self.app._rate_buckets.clear()
        return c.post(route, json=body if body is not None else {}, environ_base=env,
                      headers={"X-DND-Token": TOKEN, "X-DND-Device": f"dev-{who}"})

    def open_stream(self, who):
        """Open a real /stream for `who` and return its queue; it stays
        registered (so it gets every later broadcast and targeted send)."""
        a = self.app
        c, env = self.caller(who)
        with a._clients_lock:
            before = list(a._clients)
        resp = c.get("/stream", environ_base=env)
        with a._clients_lock:
            q = next(x for x in a._clients if x not in before)

        def _close():
            with a._clients_lock:
                if q in a._clients:
                    a._clients.remove(q)
                a._client_chars.pop(q, None)
                a._client_seats.pop(q, None)
            try:
                resp.close()
            except Exception:
                pass
        self.addCleanup(_close)
        return q

    @staticmethod
    def items(q):
        return list(q.queue)

    def keyed(self, key, payloads=None):
        return [p[key] for p in (self.sent if payloads is None else payloads)
                if isinstance(p, dict) and key in p]

    def routes(self):
        return [("/host/replay", {"seq": SEQ}),
                ("/host/pause", {"paused": True}),
                ("/host/correction", {"text": CORRECTION}),
                (f"/host/seats/{self.mira_id}/remove", {}),
                ("/host/end", {})]

    def assert_nothing_changed(self):
        self.assertEqual((self.seats.current() or {}).get("code"), CODE, "the session ended")
        self.assertIsNotNone(self.seats.get(self.mira_id), "a seat was removed")
        self.assertEqual(self.hn.peek(self.rt), [], "a host note was written")
        for key in ("host_replay", "narration_paused", "session_ended", "seat_removed"):
            self.assertEqual(self.keyed(key), [], f"a refused call broadcast {key}")
        self.assertNotIn(CORRECTION, json.dumps(self.sent, ensure_ascii=False, default=str))


# ─── the gate ────────────────────────────────────────────────────────────────

class TestHostGate(_HostBase):

    def test_non_host_seat_gets_403_on_every_host_route(self):
        for route, body in self.routes():
            with self.subTest(route=route):
                r = self.post("player", route, body)
                self.assertEqual(r.status_code, 403, f"{route}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        self.assert_nothing_changed()

    def test_no_seat_from_another_device_gets_403_on_every_host_route(self):
        for route, body in self.routes():
            with self.subTest(route=route):
                r = self.post("stranger", route, body)
                self.assertEqual(r.status_code, 403, f"{route}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        self.assert_nothing_changed()

    def test_get_host_page_is_loopback_only(self):
        for who in ("host", "player", "stranger"):
            with self.subTest(who=who):
                c, env = self.caller(who)
                r = c.get("/host", environ_base=env, headers={"X-DND-Token": TOKEN})
                self.assertEqual(r.status_code, 403, f"/host from {who}: {r.status_code}")

    def test_get_host_page_from_laptop_serves_host_js(self):
        c, env = self.caller("laptop")
        r = c.get("/host", environ_base=env)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:200])
        html = r.get_data(as_text=True)
        self.assertIn("/static/phone/host.js", html, "/host does not load the same host.js as the Host tab")
        js = c.get("/static/phone/host.js", environ_base=env)
        self.assertEqual(js.status_code, 200, "static/phone/host.js is missing")
        js.close()


# ─── each control works, from the host's phone and from the laptop ───────────

class TestReplay(_HostBase):

    def _works(self, who):
        r = self.post(who, "/host/replay", {"seq": SEQ})
        self.assertLess(r.status_code, 300, f"{who}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        got = self.keyed("host_replay")
        self.assertEqual(len(got), 1, f"expected one host_replay broadcast: {self.sent}")
        self.assertEqual(got[0].get("seq"), SEQ, got)

    def test_host_seat(self):
        self._works("host")

    def test_laptop(self):
        self._works("laptop")

    def test_tv_stream_gets_the_request(self):
        tv = self.open_stream("laptop")
        self.post("host", "/host/replay", {"seq": SEQ})
        self.assertIn(SEQ, [p.get("seq") for p in self.keyed("host_replay", self.items(tv))
                            if isinstance(p, dict)])

    def test_bad_seq_is_400(self):
        for body in ({}, {"seq": "seven"}, {"seq": None}, {"seq": [7]}):
            with self.subTest(body=body):
                r = self.post("host", "/host/replay", body)
                self.assertEqual(r.status_code, 400, f"{body}: {r.status_code}")
        self.assertEqual(self.keyed("host_replay"), [])


class TestPause(_HostBase):

    def _works(self, who):
        r = self.post(who, "/host/pause", {"paused": True})
        self.assertLess(r.status_code, 300, f"{who}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        self.assertEqual(self.keyed("narration_paused"), [True], self.sent)
        r = self.post(who, "/host/pause", {"paused": False})
        self.assertLess(r.status_code, 300)
        self.assertEqual(self.keyed("narration_paused"), [True, False], self.sent)

    def test_host_seat(self):
        self._works("host")

    def test_laptop(self):
        self._works("laptop")

    def test_stream_replays_paused_state_on_connect(self):
        self.post("host", "/host/pause", {"paused": True})
        tv = self.open_stream("laptop")
        self.assertIn(True, self.keyed("narration_paused", self.items(tv)),
                      f"a TV connecting while paused is not told: {self.items(tv)}")
        self.post("host", "/host/pause", {"paused": False})
        tv2 = self.open_stream("laptop")
        self.assertEqual(self.keyed("narration_paused", self.items(tv2))[-1:], [False],
                         f"/stream should replay narration_paused false: {self.items(tv2)}")


class TestCorrection(_HostBase):

    def _works(self, who):
        tv = self.open_stream("laptop")
        host_q = self.open_stream("host")
        mira_q = self.open_stream("player")
        r = self.post(who, "/host/correction", {"text": CORRECTION})
        self.assertEqual(r.status_code, 204, f"{who}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        self.assertEqual(self.hn.peek(self.rt), [HOST_PREFIX + CORRECTION])

        # Never on any screen: not broadcast, not sent to any stream.
        self.assertNotIn(CORRECTION, json.dumps(self.sent, ensure_ascii=False, default=str))
        for name, q in (("TV", tv), ("host phone", host_q), ("Mira's phone", mira_q)):
            self.assertNotIn(CORRECTION, json.dumps(self.items(q), ensure_ascii=False, default=str),
                             f"the correction reached the {name}'s stream")

        # It reaches the DM, in front of the next input, once.
        self.rt.mkdir(parents=True, exist_ok=True)
        pathlib.Path(self.app.QUEUE_FILE).write_text("[Mira]: I search the pews", encoding="utf-8")
        out = G._run("check_input.py")
        line = HOST_PREFIX + CORRECTION
        self.assertIn(line, out, out)
        self.assertLess(out.index(line), out.index("[Mira]: I search the pews"), out)
        self.assertEqual(self.hn.peek(self.rt), [], "the correction is read once")

    def test_host_seat(self):
        self._works("host")

    def test_laptop(self):
        self._works("laptop")

    def test_empty_correction_is_400(self):
        for body in ({}, {"text": ""}, {"text": "   "}):
            with self.subTest(body=body):
                self.assertEqual(self.post("host", "/host/correction", body).status_code, 400)
        self.assertEqual(self.hn.peek(self.rt), [])


class TestRemove(_HostBase):

    def _works(self, who):
        tv = self.open_stream("laptop")
        host_q = self.open_stream("host")
        mira_q = self.open_stream("player")
        r = self.post(who, f"/host/seats/{self.mira_id}/remove")
        self.assertLess(r.status_code, 300, f"{who}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        self.assertIsNone(self.seats.get(self.mira_id))

        # Mira's next stage call is refused as removed.
        st = self.stage(self.player, "Mira", ip=PLAYER_IP)
        self.assertEqual(st.status_code, 403, st.get_data(as_text=True)[:200])
        self.assertEqual((st.get_json(silent=True) or {}).get("seat"), "removed")

        # Her stream is told, with the way back in; nobody else's is.
        got = self.keyed("seat_removed", self.items(mira_q))
        self.assertEqual(len(got), 1, f"Mira's stream: {self.items(mira_q)}")
        self.assertEqual(got[0].get("seat"), self.mira_id, got)
        self.assertEqual(got[0].get("join"), JOIN, got)
        for name, q in (("TV", tv), ("host phone", host_q)):
            self.assertEqual(self.keyed("seat_removed", self.items(q)), [],
                             f"seat_removed reached the {name}")

        # Everyone gets the new seat list.
        lists = self.keyed("seats")
        self.assertTrue(lists, "no seat list broadcast after Remove")
        self.assertNotIn("Mira", [s.get("character") for s in lists[-1]], lists[-1])
        self.assertIn("Havoc", [s.get("character") for s in lists[-1]], lists[-1])

    def test_host_seat(self):
        self._works("host")

    def test_laptop(self):
        self._works("laptop")

    def test_removed_player_cannot_come_straight_back(self):
        """Phase 5 verify F1 (D40): a fresh ticket for the removed identity
        sends the phone to the join page marked removed, with no seat."""
        r = self.post("host", f"/host/seats/{self.mira_id}/remove")
        self.assertLess(r.status_code, 300)
        for character in ("Mira", "Brakka"):
            t = self.st.make_ticket(self.secret, {
                "jti": os.urandom(8).hex(), "campaign": self.camp_name, "code": CODE,
                "character": character, "identity": "guest:k2", "name": "Sam", "host": False})
            back = self.redeem(self.app.app.test_client(), t, PLAYER_IP)
            self.assertEqual(back.status_code, 302, back.get_data(as_text=True)[:200])
            self.assertEqual(back.headers["Location"], JOIN + "?removed=1")
            self.assertIsNone(self.seat_cookie(back), "a removed player got a seat cookie")
            self.assertIsNone(self.seats.for_character(character))
        # Someone else can still take the character.
        t = self.st.make_ticket(self.secret, {
            "jti": os.urandom(8).hex(), "campaign": self.camp_name, "code": CODE,
            "character": "Mira", "identity": "guest:k3", "name": "Robin", "host": False})
        ok = self.redeem(self.app.app.test_client(), t, 52)
        self.assertIn("char=Mira", ok.headers["Location"])

    def test_unknown_seat_is_404(self):
        r = self.post("host", "/host/seats/no-such-seat/remove")
        self.assertEqual(r.status_code, 404)
        self.assertIsNotNone(self.seats.get(self.mira_id))


class TestEnd(_HostBase):

    def _works(self, who):
        r = self.post(who, "/host/end")
        self.assertLess(r.status_code, 300, f"{who}: {r.status_code} {r.get_data(as_text=True)[:200]}")
        got = self.app.app.test_client().get("/session", environ_base=G._remote(78)).get_json()
        self.assertEqual(got, {"active": False, "code": None})
        self.assertIn(None, self.keyed("room"), f"no room:null broadcast: {self.sent}")
        self.assertTrue(self.keyed("session_ended"), f"no session_ended broadcast: {self.sent}")

    def test_host_seat(self):
        self._works("host")

    def test_laptop(self):
        self._works("laptop")


class TestRewindFromHostTab(_HostBase):
    """Rewind reuses /rewind: from the host's phone it does what the TV's ↶ does."""

    def setUp(self):
        super().setUp()
        a = self.app
        if a._rewind is None:
            self.skipTest("rewind.py is not importable")
        a._current_stats["players"] = [{"name": "Havoc"}, {"name": "Mira"}]
        before = {"log": [{"seq": 3, "text": "Before the door."}], "tail": [],
                  "stats": {"players": [{"name": "Havoc"}, {"name": "Mira"}]}}
        a._rewind.snapshot(self.rt, self.camp_name, self.camp, [("Havoc", "I kick the door")], before)
        self.addCleanup(shutil.rmtree, str(self.rt / "rewind" / self.camp_name), True)
        self.sent.clear()

    def test_rewind_from_host_phone(self):
        r = self.post("host", "/rewind")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:200])
        self.assertEqual((r.get_json() or {}).get("inputs"),
                         [{"character": "Havoc", "text": "I kick the door"}])
        rw = self.keyed("rewind")
        self.assertEqual(len(rw), 1, self.sent)
        self.assertEqual([e.get("seq") for e in rw[0].get("log", [])], [3])


# ─── the tab itself (is_host) ────────────────────────────────────────────────

class TestHostTabOnPhone(_HostBase):

    def page(self, who, char):
        c, env = self.caller(who)
        r = c.get(f"/phone?char={char}", environ_base=env)
        self.assertEqual(r.status_code, 200, f"{who}: {r.status_code}")
        return r.get_data(as_text=True)

    def test_host_seat_has_the_host_tab(self):
        html = self.page("host", "Havoc")
        self.assertIn('data-tab="host"', html)
        self.assertIn('id="pane-host"', html)
        self.assertIn("/static/phone/host.js", html)

    def test_other_seat_and_laptop_have_no_host_tab(self):
        for who, char in (("player", "Mira"), ("laptop", "Anony")):
            with self.subTest(who=who):
                html = self.page(who, char)
                self.assertNotIn('data-tab="host"', html)
                self.assertNotIn('id="pane-host"', html)


# ─── the TV's answer to a replay (builder's addition; plan gap decided) ──────

class TestReplayResult(_HostBase):
    """POST /host/replay/result {seq, ok, message}: the TV's busy/ok answer,
    token-gated like other TV writes, broadcast as host_replay_result."""

    def test_tv_answer_is_broadcast(self):
        r = self.post("laptop", "/host/replay/result",
                      {"seq": SEQ, "ok": False, "message": "the TV is busy, try again"})
        self.assertLess(r.status_code, 300, r.get_data(as_text=True)[:200])
        self.assertEqual(self.keyed("host_replay_result"),
                         [{"seq": SEQ, "ok": False, "message": "the TV is busy, try again"}])

    def test_needs_the_token(self):
        c, env = self.caller("laptop")
        r = c.post("/host/replay/result", json={"seq": SEQ, "ok": True}, environ_base=env)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.keyed("host_replay_result"), [])

    def test_bad_seq_is_400(self):
        r = self.post("laptop", "/host/replay/result", {"seq": "7", "ok": True})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.keyed("host_replay_result"), [])


if __name__ == "__main__":
    import unittest
    unittest.main()
