"""Web app plan step S16: the response rule outside combat (AC18, D34).

AC18 — Response rule: with "everyone" and 90 s, the DM carries on 90 s after
       the first player acts, and the "Waiting on…" banner counts down. With
       "at least 2", the second Send carries on. With no one acting, nothing
       carries on. Combat turns are unchanged.
D34  — Outside combat the host sets who has to act before the DM carries on
       (everyone, or at least N) and a time limit (off, or 30–300 s). Once at
       least one player has acted, the DM carries on when the time runs out.
       When the DM names one player outside combat (`awaiting`), that player is
       who it waits for, and the time limit still applies.

The rule is what the site sends in /session/start (web/talecast_web/campaigns/
routes.py `_rule`), stored by seats.start(..., rule) as session["rule"]:

    {"who": "everyone" | "at_least", "n": int, "limit": int seconds | None}

    "everyone" -> need = party size (_expected_count); "at_least" -> need = n.
    limit None -> no deadline.
    (The plan's Shape calls it `session.rule.need`; the site sends who/n, so
    the game server derives need from them.)

API this file assumes (dnd-display-app.py; the names are this file's choice):

    _response_clock() -> float
        Module-level clock in seconds, used for every response deadline
        (default something like time.monotonic). Tests replace it with
        mock.patch.object(app, "_response_clock", fake).
    _response_tick(now: float | None = None) -> None
        One pass of the deadline check; `now` defaults to _response_clock().
        When a running deadline has passed, the staged actions that are ready
        go to .input_queue (the same path _check_auto_trigger uses: queue file,
        queue_status, staged_inputs broadcasts), un-ready drafts stay staged,
        and {"response": null} is broadcast.
    _response_clear() -> None
        Cancel any running deadline (broadcasting {"response": null} when one
        was running). Called by /rewind and /clear. Tests also call it in setUp
        when it exists.
    `if __name__ == "__main__":` starts a daemon thread whose target is a
        `_response_*` function that calls _response_tick() about every 0.25–1 s.

Behaviour:
    * Outside combat (`_combat_on(turn_order)` false), with a session whose
      rule is set, _check_auto_trigger's threshold is `need` unless
      `_autorun_threshold` is set.
    * The first ready action, when that is not enough to carry on, starts the
      deadline at _response_clock() + limit and broadcasts
      {"response": {"remaining_ms": int, "limit_s": int}}. Later ready actions
      do not move the deadline.
    * Carrying on (enough ready, or the deadline) clears the deadline and
      broadcasts {"response": null}.
    * Combat never starts a deadline (and a fight that starts while one runs
      ends it). Limit None: no deadline. No session: nothing changes.
    * /stream replays the running deadline as {"response": {remaining_ms,
      limit_s}} with the time left now.

Everything goes through the real Flask app with the test client, broadcasts
captured, .input_queue redirected to a scratch file.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import sys
import unittest
import uuid
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
if str(DISPLAY) not in sys.path:
    sys.path.insert(0, str(DISPLAY))

APP_PY = DISPLAY / "dnd-display-app.py"
PARTY = ["Havoc", "Mira", "Anony"]
DEVICE = {"X-DND-Device": "qa-response-device"}

_APP = None


def _app():
    global _APP
    if _APP is None:
        spec = importlib.util.spec_from_file_location(
            f"dnd_display_app_response_{uuid.uuid4().hex[:6]}", str(APP_PY))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod._token_ok = lambda: True
        _APP = mod
    return _APP


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _rule(who="everyone", n=2, limit=90):
    return {"who": who, "n": n, "limit": limit}


class _Base(unittest.TestCase):
    """A party of three (Havoc, Mira, Anony), no combat, broadcasts captured,
    a scratch .input_queue, an injected clock at t=1000, no session."""

    def setUp(self):
        a = self.app = _app()
        self.client = a.app.test_client()
        self.seats = a.seats

        for attr, val in (("_expected_count", 3), ("_autorun_threshold", None), ("_awaiting", None)):
            self.addCleanup(setattr, a, attr, getattr(a, attr))
            setattr(a, attr, val)
        old_stats = json.loads(json.dumps(a._current_stats))
        self.addCleanup(lambda: (a._current_stats.clear(), a._current_stats.update(old_stats)))
        a._current_stats.clear()
        a._current_stats.update({"players": [{"name": n} for n in PARTY]})
        a._staged.clear()
        self.addCleanup(a._staged.clear)
        a._rate_buckets.clear()
        a._approved_devices.add(DEVICE["X-DND-Device"])
        self.addCleanup(a._approved_devices.discard, DEVICE["X-DND-Device"])

        self.qfile = pathlib.Path(a.QUEUE_FILE).parent / f".input_queue_resp_{uuid.uuid4().hex[:6]}"
        self.qfile.unlink(missing_ok=True)
        self.addCleanup(self.qfile.unlink, True)
        a._queue_status.clear()
        self.addCleanup(a._queue_status.clear)
        for p in (mock.patch.object(a, "QUEUE_FILE", str(self.qfile)),
                  mock.patch.object(a, "_read_actions_aloud", lambda inputs: None),
                  mock.patch.object(a, "_rewind_mark", lambda inputs: None)):
            p.start()
            self.addCleanup(p.stop)

        self.clock = _Clock()
        p = mock.patch.object(a, "_response_clock", self.clock, create=True)
        p.start()
        self.addCleanup(p.stop)

        self.sent = []
        p = mock.patch.object(a, "_broadcast", side_effect=self.sent.append)
        p.start()
        self.addCleanup(p.stop)

        self.seats.end()
        self.addCleanup(self.seats.end)
        self._clear_response()
        self.addCleanup(self._clear_response)
        self.sent.clear()

    def _clear_response(self):
        clear = getattr(self.app, "_response_clear", None)
        if clear is not None:
            clear()

    # ── helpers ──
    def start_session(self, rule):
        self.seats.start("BKTV", "qa-response", "http://192.168.1.10:5000", "user:1", rule)

    def send(self, who, text=None):
        """The phone's Send: stage and ready in one request."""
        r = self.client.post("/player-input/stage", headers=DEVICE,
                             json={"character": who, "text": text or f"{who} acts.", "ready": True})
        self.assertLess(r.status_code, 300, f"stage {who}: {r.status_code} {r.get_data(as_text=True)[:200]}")

    def draft(self, who, text=None):
        """Typed but not sent (staged, not ready)."""
        r = self.client.post("/player-input/stage", headers=DEVICE,
                             json={"character": who, "text": text or f"{who} drafts."})
        self.assertLess(r.status_code, 300)

    def at(self, t):
        """Move the clock to t seconds after setUp's start and run one tick."""
        self.clock.t = 1000.0 + t
        tick = getattr(self.app, "_response_tick", None)
        self.assertIsNotNone(tick, "not built: _response_tick(now) in dnd-display-app.py")
        tick(self.clock.t)

    def queued(self) -> str:
        try:
            return self.qfile.read_text(encoding="utf-8")
        except OSError:
            return ""

    def queued_names(self) -> list:
        return re.findall(r"^\[([^\]]+)\]:", self.queued(), re.M)

    def responses(self) -> list:
        return [b["response"] for b in self.sent if isinstance(b, dict) and "response" in b]

    def running(self) -> list:
        return [r for r in self.responses() if r is not None]


# ── "Everyone", 90 s ─────────────────────────────────────────────────────────

class Everyone90(_Base):

    def setUp(self):
        super().setUp()
        self.start_session(_rule("everyone", 2, 90))

    def test_one_send_carries_on_at_90_s_not_89(self):
        self.draft("Mira", "I think about it.")
        self.send("Havoc", "I open the door.")
        self.assertEqual(self.queued(), "", "one Send of three must not carry on at once")
        self.at(89)
        self.assertEqual(self.queued(), "", "carried on before the 90 s ran out")
        self.at(90)
        self.assertEqual(self.queued_names(), ["Havoc"],
                         f"at 90 s only the ready action goes to .input_queue: {self.queued()!r}")
        self.assertIn("I open the door.", self.queued())
        self.assertIn("Mira", self.app._staged, "an unsent draft stays staged")
        self.assertNotIn("Havoc", self.app._staged)

    def test_first_send_broadcasts_the_deadline(self):
        self.send("Havoc")
        run = self.running()
        self.assertEqual(len(run), 1, f"expected one {{'response': {{...}}}} broadcast: {self.responses()}")
        self.assertEqual(run[0].get("limit_s"), 90)
        self.assertTrue(89000 <= run[0].get("remaining_ms", -1) <= 90000, run[0])

    def test_carrying_on_broadcasts_null(self):
        self.send("Havoc")
        self.at(90)
        self.assertIsNone(self.responses()[-1], f"deadline not cleared: {self.responses()}")
        self.assertTrue(any("queue_status" in b and "Havoc" in (b["queue_status"] or [])
                            for b in self.sent), "queue_status not broadcast for the deadline")

    def test_later_send_does_not_move_the_deadline(self):
        self.send("Havoc")
        self.at(60)
        self.send("Mira")
        self.assertEqual(len(self.running()), 1, f"second Send restarted the clock: {self.responses()}")
        self.at(90)
        self.assertEqual(sorted(self.queued_names()), ["Havoc", "Mira"])

    def test_everyone_sending_carries_on_at_once(self):
        for n in PARTY:
            self.send(n)
        self.assertEqual(sorted(self.queued_names()), sorted(PARTY))
        self.assertIsNone(self.responses()[-1] if self.responses() else None)

    def test_nothing_twice(self):
        self.send("Havoc")
        self.at(90)
        self.at(300)
        self.assertEqual(self.queued_names(), ["Havoc"], "the deadline fired twice")

    def test_nobody_ready_nothing_after_300_s(self):
        self.draft("Mira")
        self.at(300)
        self.assertEqual(self.queued(), "")
        self.assertEqual(self.running(), [], "a draft (not sent) started the clock")

    def test_nobody_at_all_nothing_after_300_s(self):
        self.at(300)
        self.assertEqual(self.queued(), "")
        self.assertEqual(self.running(), [])

    def test_stream_replays_time_left(self):
        self.send("Havoc")
        self.clock.t = 1030.0
        items = _stream_burst(self.client)
        resp = [i["response"] for i in items if "response" in i]
        self.assertTrue(resp and resp[-1], f"/stream did not replay the running deadline: {items}")
        self.assertEqual(resp[-1].get("limit_s"), 90)
        self.assertTrue(59000 <= resp[-1].get("remaining_ms", -1) <= 60000, resp[-1])

    def test_stream_without_deadline_sends_no_timer(self):
        items = _stream_burst(self.client)
        self.assertEqual([i["response"] for i in items if i.get("response")], [])

    def test_autorun_threshold_still_wins(self):
        self.app._autorun_threshold = 1
        self.send("Havoc")
        self.assertEqual(self.queued_names(), ["Havoc"], "_autorun_threshold must override the rule")

    def test_awaited_player_alone_still_carries_on(self):
        self.client.post("/stats", json={"awaiting": ["Mira"]})
        self.send("Mira")
        self.assertEqual(self.queued_names(), ["Mira"])

    def test_awaited_player_time_limit_still_applies(self):
        # D34 (2026-11-30): the DM names Mira; the time limit still applies.
        self.client.post("/stats", json={"awaiting": ["Mira"]})
        self.send("Havoc")
        self.assertEqual(self.queued(), "")
        self.at(89)
        self.assertEqual(self.queued(), "")
        self.at(90)
        self.assertEqual(self.queued_names(), ["Havoc"])


# ── "At least 2" ────────────────────────────────────────────────────────────

class AtLeastTwo(_Base):

    def setUp(self):
        super().setUp()
        self.start_session(_rule("at_least", 2, 90))

    def test_second_send_carries_on_at_once(self):
        self.send("Havoc")
        self.assertEqual(self.queued(), "", "one Send is not 'at least 2'")
        self.at(10)
        self.send("Mira")
        self.assertEqual(sorted(self.queued_names()), ["Havoc", "Mira"])
        self.assertIsNone(self.responses()[-1], f"deadline not cleared: {self.responses()}")

    def test_one_send_still_carries_on_at_the_limit(self):
        self.send("Havoc")
        self.at(90)
        self.assertEqual(self.queued_names(), ["Havoc"])


# ── Limit off ───────────────────────────────────────────────────────────────

class LimitOff(_Base):

    def test_no_deadline(self):
        self.start_session(_rule("everyone", 2, None))
        self.send("Havoc")
        self.assertEqual(self.running(), [], "limit off must not start a deadline")
        self.at(10000)
        self.assertEqual(self.queued(), "")

    def test_need_still_applies(self):
        self.start_session(_rule("at_least", 2, None))
        self.send("Havoc")
        self.at(10000)
        self.assertEqual(self.queued(), "")
        self.send("Mira")
        self.assertEqual(sorted(self.queued_names()), ["Havoc", "Mira"])


# ── Combat ──────────────────────────────────────────────────────────────────

class Combat(_Base):

    def setUp(self):
        super().setUp()
        self.start_session(_rule("everyone", 2, 90))

    def fight(self, current):
        r = self.client.post("/stats", json={"turn_order": {
            "order": ["Havoc", "Goblin", "Mira", "Anony"], "current": current, "round": 1}})
        self.assertLess(r.status_code, 300)

    def test_no_deadline_and_current_send_alone_ends_the_turn(self):
        self.fight("Havoc")
        self.send("Mira", "I ready my bow.")
        self.assertEqual(self.running(), [], "combat must never start a deadline")
        self.at(300)
        self.assertEqual(self.queued(), "", "combat must not carry on on a timer")
        self.send("Havoc", "I swing.")
        self.assertIn("Havoc", self.queued_names(), "the current player's Send alone ends the turn")

    def test_monster_turn_no_deadline(self):
        self.fight("Goblin")
        self.send("Mira")
        self.assertEqual(self.running(), [])
        self.at(300)
        self.assertEqual(self.queued(), "")

    def test_fight_starting_ends_a_running_deadline(self):
        self.send("Mira")
        self.assertEqual(len(self.running()), 1, "precondition: the deadline started outside combat")
        self.fight("Havoc")
        self.at(90)
        self.assertEqual(self.queued(), "", "a fight started: the old deadline must not carry on")

    def end_fight(self):
        r = self.client.post("/stats", json={"turn_order": None})
        self.assertLess(r.status_code, 300)

    def test_fight_ending_gives_a_held_action_its_deadline_back(self):
        """Phase 5 verify F3: an action held through a fight gets a new
        deadline when the fight ends, and carries on when it runs out."""
        self.send("Mira")
        self.fight("Goblin")
        self.at(31)
        self.assertEqual(self.responses()[-1], None, "precondition: the fight ended the deadline")
        self.end_fight()
        self.assertIsNotNone(self.responses()[-1], f"no new deadline after the fight: {self.responses()}")
        self.assertEqual(self.responses()[-1].get("limit_s"), 90)
        self.at(31 + 89)
        self.assertEqual(self.queued(), "", "carried on before the new deadline ran out")
        self.at(31 + 90)
        self.assertEqual(self.queued_names(), ["Mira"], self.queued())

    def test_fight_ending_carries_on_when_the_rule_is_met(self):
        self.start_session(_rule("at_least", 2, 90))
        self.fight("Goblin")
        self.send("Havoc")
        self.send("Mira")
        self.assertEqual(self.queued(), "", "precondition: on the goblin's turn nobody carries on")
        self.end_fight()
        self.assertEqual(sorted(self.queued_names()), ["Havoc", "Mira"], self.queued())


# ── No session ──────────────────────────────────────────────────────────────

class NoSession(_Base):

    def test_unchanged(self):
        self.send("Havoc")
        self.assertEqual(self.running(), [])
        self.at(300)
        self.assertEqual(self.queued(), "", "with no session nothing carries on on a timer")
        self.send("Mira")
        self.assertEqual(self.queued(), "")
        self.send("Anony")
        self.assertEqual(sorted(self.queued_names()), sorted(PARTY), "the whole party still carries on")

    def test_session_without_rule_is_unchanged(self):
        self.start_session({})
        self.send("Havoc")
        self.assertEqual(self.running(), [])
        self.at(300)
        self.assertEqual(self.queued(), "")


# ── Cleared on /rewind and /clear ───────────────────────────────────────────

class Cleared(_Base):

    def setUp(self):
        super().setUp()
        self.start_session(_rule("everyone", 2, 90))
        self.send("Havoc")
        self.assertEqual(len(self.running()), 1, "precondition: the deadline started")
        self.sent.clear()

    def test_rewind_clears(self):
        rw = mock.MagicMock()
        rw.latest.return_value = ({"id": "snap"}, {"inputs": []})
        rw.restore.return_value = {"log": [], "tail": [], "stats": {"players": [{"name": n} for n in PARTY]}}
        rw.dm_note.return_value = "rewound"
        a = self.app
        with mock.patch.object(a, "_rewind", rw), \
                mock.patch.object(a, "_active_campaign_name", lambda: "qa-response"), \
                mock.patch.object(a, "_find_campaign", lambda name: str(self.qfile.parent)), \
                mock.patch.object(a, "_persist_log", lambda: None), \
                mock.patch.object(a, "_persist_tail", lambda: None), \
                mock.patch.object(a, "_persist_stats", lambda: None):
            r = self.client.post("/rewind")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:200])
        self.assertIn(None, self.responses(), f"/rewind must broadcast {{'response': null}}: {self.sent}")
        self.at(90)
        self.assertEqual(self.queued(), "", "the rewound deadline still carried on")

    def test_clear_clears(self):
        a = self.app
        with mock.patch.object(a, "LOG_FILE", str(self.qfile) + ".log"), \
                mock.patch.object(a, "STATS_FILE", str(self.qfile) + ".stats"):
            r = self.client.post("/clear")
        self.assertLess(r.status_code, 300)
        self.assertIn(None, self.responses(), f"/clear must broadcast {{'response': null}}: {self.sent}")
        self.at(90)
        self.assertEqual(self.queued(), "", "the cleared deadline still carried on")


# ── The thread ──────────────────────────────────────────────────────────────

class TickThread(unittest.TestCase):

    def test_main_starts_the_response_thread(self):
        src = APP_PY.read_text(encoding="utf-8")
        main = src[src.index('if __name__ == "__main__":'):]
        self.assertTrue(re.search(r"threading\.Thread\(\s*target\s*=\s*_response_\w+", main),
                        "__main__ must start a _response_* tick thread")


def _stream_burst(client, limit=60) -> list:
    """Open /stream and read what is queued on connect (to the first keepalive)."""
    resp = client.get("/stream")
    out, buf = [], b""
    it = resp.response if hasattr(resp, "response") else resp.iter_encoded()
    try:
        for piece in it:
            buf += piece if isinstance(piece, bytes) else piece.encode("utf-8")
            done = False
            while b"\n\n" in buf:
                frame, buf = buf.split(b"\n\n", 1)
                line = frame.decode("utf-8")
                if not line.startswith("data: "):
                    done = True
                    break
                out.append(json.loads(line[len("data: "):]))
                if len(out) >= limit:
                    done = True
                    break
            if done:
                break
    finally:
        resp.close()
    return out


if __name__ == "__main__":
    unittest.main()
