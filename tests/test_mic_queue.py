"""Pass the mic S2: the queue, the turn offer, the 60 s release and the ticker (AC4, AC6, D5, D7).

One mic. A second player who holds their button joins a line and is told
their place; when the mic frees, the head of the line is offered it ("your
turn", talking=False) and has _MIC_TURN_WAIT seconds to take it. A held mic is
released after 60 s. A ticker moves the timed steps along and tells every
screen, once per change (AC6: the TV shows it within 1 s).

Interface the builder must match:

  _MIC_HOLD_MAX = 60.0, _MIC_TURN_WAIT = 10.0
  _mic keys: holder, device, since, talking (bool), queue (list of
      {name, device, since}), offered (time the turn was offered)
  _mic_advance_locked(now)  every timed move; caller holds _mic_lock
  _mic_advance(now=None)    takes _mic_lock and calls _mic_advance_locked;
                            now=None means _time.time()
  _mic_broadcast()          broadcasts {"mic": _mic_payload()} only when the
                            payload differs from the last one it sent
  The ticker thread is named "mic-tick" and started in __main__; each tick is
  _mic_advance() then _mic_broadcast(). Tests drive those two directly and
  pass `now` explicitly instead of waiting.
  _mic_payload() -> {holder, on, reason, talking, queue: [names]}
  POST /mic/claim {character, queue?}:
      taken + queue:true  → 409 {holder, queue: [names], position: 1-based}
      taken, no queue     → 409 {holder} (no position) and no line
      holder or offered   → 200, talking=True
  POST /mic/release removes the caller from the line too.
  An offer not taken in time passes to the next person; the passed-over
  player leaves the line (they hold again to rejoin).

State is in memory only; the app is imported under its own module name and
the data root is the sandbox from tests/__init__.py.
"""
import importlib.util
import pathlib
import sys
import time
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
sys.path.insert(0, str(DISPLAY))


def _import_app():
    spec = importlib.util.spec_from_file_location("dnd_display_app_mic_queue", str(DISPLAY / "dnd-display-app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class MicQueueTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = _import_app()
        cls.app._token_ok = lambda: True
        cls.client = cls.app.app.test_client()

    def setUp(self):
        a = self.app
        a._rate_buckets.clear()
        a._mic.update(holder="", device="", since=0.0, talking=False, queue=[], offered=0.0)
        a._current_stats = {"players": [{"name": "Havoc"}, {"name": "Anony"}, {"name": "Mira"}]}
        self.sent = []
        self._p = [mock.patch.object(a, "_broadcast", side_effect=self.sent.append),
                   mock.patch.object(a, "_device_ok", return_value="approved"),
                   mock.patch.object(a._stt, "state", return_value={"on": True, "reason": ""})]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        self.app._mic.update(holder="", device="", since=0.0, talking=False, queue=[], offered=0.0)

    # helpers
    def claim(self, who, queue=True):
        body = {"character": who}
        if queue:
            body["queue"] = True
        return self.client.post("/mic/claim", json=body)

    def release(self, who):
        return self.client.post("/mic/release", json={"character": who})

    def payload(self):
        return self.app._mic_payload()

    def mic_sends(self):
        return [p.get("mic") for p in self.sent if isinstance(p, dict) and "mic" in p]

    # ── constants and payload ────────────────────────────────────────────

    def test_hold_max_is_sixty_seconds_and_turn_wait_ten(self):
        self.assertEqual(self.app._MIC_HOLD_MAX, 60.0)
        self.assertEqual(self.app._MIC_TURN_WAIT, 10.0)

    def test_payload_has_talking_and_queue(self):
        p = self.payload()
        for k in ("holder", "on", "reason", "talking", "queue"):
            self.assertIn(k, p)
        self.assertEqual(p.get("holder"), "")
        self.assertFalse(p.get("talking"))
        self.assertEqual(p.get("queue"), [])

    def test_a_free_mic_is_claimed_and_talking(self):
        r = self.claim("Havoc")
        self.assertEqual(r.status_code, 200)
        p = self.payload()
        self.assertEqual(p.get("holder"), "Havoc")
        self.assertTrue(p.get("talking"))

    # ── AC4: the line ───────────────────────────────────────────────────

    def test_a_second_player_joins_the_line(self):
        self.assertEqual(self.claim("Havoc").status_code, 200)
        r = self.claim("Anony")
        self.assertEqual(r.status_code, 409)
        body = r.get_json()
        self.assertEqual(body.get("holder"), "Havoc")
        self.assertEqual(body.get("position"), 1)
        self.assertEqual(body.get("queue"), ["Anony"])
        self.assertEqual(self.payload().get("queue"), ["Anony"])
        self.assertEqual(self.mic_sends()[-1].get("queue"), ["Anony"])   # the screens hear about the line

    def test_claiming_again_while_queued_is_not_a_duplicate(self):
        self.claim("Havoc")
        self.claim("Anony")
        r = self.claim("Anony")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json().get("position"), 1)
        self.assertEqual(self.payload().get("queue"), ["Anony"])

    def test_positions_count_up(self):
        self.claim("Havoc")
        self.claim("Anony")
        r = self.claim("Mira")
        self.assertEqual(r.get_json().get("position"), 2)
        self.assertEqual(self.payload().get("queue"), ["Anony", "Mira"])

    def test_release_offers_the_mic_to_the_head_of_the_line(self):
        self.claim("Havoc")
        self.claim("Anony")
        self.assertEqual(self.release("Havoc").status_code, 204)
        p = self.payload()
        self.assertEqual(p.get("holder"), "Anony")
        self.assertFalse(p.get("talking"))
        self.assertEqual(p.get("queue"), [])
        self.assertEqual(self.mic_sends()[-1].get("holder"), "Anony")

    def test_taking_the_offer_starts_talking(self):
        self.claim("Havoc")
        self.claim("Anony")
        self.release("Havoc")
        r = self.claim("Anony")
        self.assertEqual(r.status_code, 200)
        p = self.payload()
        self.assertEqual(p.get("holder"), "Anony")
        self.assertTrue(p.get("talking"))

    def test_the_holder_claiming_again_is_fine(self):
        self.claim("Havoc")
        self.assertEqual(self.claim("Havoc").status_code, 200)
        self.assertTrue(self.payload().get("talking"))
        self.assertEqual(self.payload().get("queue"), [])

    def test_someone_else_cannot_take_an_offered_turn(self):
        self.claim("Havoc")
        self.claim("Anony")
        self.release("Havoc")
        r = self.claim("Mira")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json().get("holder"), "Anony")
        self.assertEqual(self.payload().get("holder"), "Anony")

    def test_a_claim_without_queue_is_refused_as_before(self):
        self.claim("Havoc")
        r = self.claim("Anony", queue=False)
        self.assertEqual(r.status_code, 409)
        body = r.get_json()
        self.assertEqual(body.get("holder"), "Havoc")
        self.assertNotIn("position", body)
        self.assertEqual(self.payload().get("queue"), [])

    def test_a_queued_player_releasing_leaves_the_line(self):
        self.claim("Havoc")
        self.claim("Anony")
        self.claim("Mira")
        self.assertEqual(self.release("Anony").status_code, 204)
        p = self.payload()
        self.assertEqual(p.get("holder"), "Havoc")
        self.assertEqual(p.get("queue"), ["Mira"])

    # ── AC4: 60 s release, the turn wait ─────────────────────────────────

    def test_a_held_mic_is_released_after_sixty_seconds_to_the_next(self):
        self.claim("Havoc")
        self.claim("Anony")
        self.app._mic["since"] -= 61
        self.app._mic_advance(time.time())
        p = self.payload()
        self.assertEqual(p.get("holder"), "Anony")
        self.assertFalse(p.get("talking"))

    def test_a_held_mic_with_nobody_waiting_frees(self):
        self.claim("Havoc")
        self.app._mic["since"] -= 61
        self.app._mic_advance(time.time())
        self.assertEqual(self.payload().get("holder"), "")

    def test_fifty_nine_seconds_is_still_held(self):
        self.claim("Havoc")
        self.app._mic_advance(time.time() + 59)
        self.assertEqual(self.payload().get("holder"), "Havoc")

    def test_an_offer_not_taken_passes_on_and_the_last_one_frees(self):
        self.claim("Havoc")
        self.claim("Anony")
        self.claim("Mira")
        self.release("Havoc")
        t0 = time.time()
        self.assertEqual(self.payload().get("holder"), "Anony")
        self.app._mic_advance(t0 + 5)                  # still within the wait
        self.assertEqual(self.payload().get("holder"), "Anony")
        self.app._mic_advance(t0 + 11)
        p = self.payload()
        self.assertEqual(p.get("holder"), "Mira")
        self.assertFalse(p.get("talking"))
        self.assertNotIn("Anony", p.get("queue"))
        self.app._mic_advance(t0 + 22)
        p = self.payload()
        self.assertEqual(p.get("holder"), "")
        self.assertEqual(p.get("queue"), [])

    def test_advance_locked_takes_now(self):
        self.claim("Havoc")
        with self.app._mic_lock:
            self.app._mic_advance_locked(time.time() + 61)
        self.assertEqual(self.payload().get("holder"), "")

    # ── AC6: the ticker tells the screens once per change ────────────────

    def test_the_ticker_broadcasts_once_per_change(self):
        self.claim("Havoc")
        self.app._mic_broadcast()            # prime: whatever was last sent
        self.sent.clear()
        self.app._mic_advance(time.time())
        self.app._mic_broadcast()
        self.assertEqual(self.mic_sends(), [], "broadcast with nothing changed")
        self.app._mic["since"] -= 61         # Havoc's phone went quiet
        self.app._mic_advance(time.time())
        self.app._mic_broadcast()
        self.app._mic_advance(time.time())
        self.app._mic_broadcast()
        sends = self.mic_sends()
        self.assertEqual(len(sends), 1, sends)
        self.assertEqual(sends[0].get("holder"), "")

    def test_the_ticker_thread_starts_with_the_display(self):
        src = (DISPLAY / "dnd-display-app.py").read_text(encoding="utf-8")
        main = src[src.index('if __name__ == "__main__":'):]
        self.assertTrue('name="mic-tick"' in main, 'no mic-tick thread started in __main__')

    # ── hold to talk: every press is a claim ────────────────────────────

    def test_thirty_claims_do_not_rate_limit_actions(self):
        for _ in range(30):
            self.claim("Havoc")
            self.release("Havoc")
        r = self.client.post("/player-input/stage", json={"character": "Havoc", "text": "I look around"})
        self.assertNotEqual(r.status_code, 429)


if __name__ == "__main__":
    unittest.main()
