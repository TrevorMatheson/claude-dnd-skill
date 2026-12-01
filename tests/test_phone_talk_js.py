"""Hold to talk on /phone (Pass the mic spec, plan steps S6 and S7).

AC1 — the text box and Send work in every mic state (buttonView never touches
      the box; talk.js never disables it).
AC2 — hold records, let go stops, swipe up locks, a tap ends it (makeGesture).
AC3 — a confident result shows with Edit/Cancel and sends after ~3 s; Edit
      moves it to the box; Cancel drops it; unsure/empty never sends
      (makeUndo, outcome).
AC4 — "<name> is talking", queued "you're 2nd", "Your turn — hold to talk"
      (buttonView); claims queue (source check); the buzz is guarded.
AC7 — off / slow / failed → the one-line message, partial text in the box
      (outcome).
AC8 — not https, permission denied, no mic → the fix text (micProblem).

Interface the builder must match (static/phone/talk.js, `module.exports`,
also on `PH.talk`; loading the file under node, where `window` is undefined,
must not throw):

makeGesture({lockPx = 60, minMs = 300}) -> {down(y, t), move(y, t), up(y, t),
    cancel()}. `y` is the pointer's clientY in px (smaller is higher up the
    screen), `t` a time in ms. EVERY method returns an array of event-name
    strings, empty when nothing happens. Names: 'start', 'lock', 'stop',
    'tooShort'.
      idle    down          -> ['start']            (now holding)
      holding move          -> ['lock'] once the finger is >= lockPx above
                               where it went down (now locked); else []
      holding up            -> ['tooShort'] when t - downT < minMs, else
                               ['stop'] (t - downT == minMs is a stop); idle
      holding cancel()      -> ['stop'] (pointercancel keeps what was said)
      locked  up            -> []  (the finger that locked it lifting)
      locked  a tap         -> down + up together give exactly ['stop'];
                               the builder picks which of the two returns it
      locked  cancel()      -> []
      idle    up/move/cancel-> []
    After 'stop' or 'tooShort' it is idle again, so the next down -> ['start'].

buttonView(mic, me, local) -> {label, cls, disabled, note} and NO other keys
    (nothing in it can touch the text box, AC1).
    mic   = the server's `mic` payload {holder, on, reason, talking, queue}
            or null/undefined before the first payload.
    me    = this phone's character name (compared case-insensitively).
    local = {secure, blocked, waiting, recording, locked, sending, seconds,
             note}. Missing keys count as false / '' / 0, so `secure` must be
             passed as true on an https page.
              secure    window.isSecureContext and getUserMedia exist
              blocked   '' or the fix text (from micProblem) after
                        getUserMedia failed
              waiting   pressed: claim and getUserMedia in flight
              recording recording now (holding)
              locked    recording, locked on by a swipe up
              sending   clip uploaded, waiting for /stt
              seconds   seconds recorded so far (for the label)
              note      an extra one-line note shown when the state has none
                        of its own (e.g. "Mic allowed — now hold to talk")
    Precedence (first match wins) and the fixed values tests rely on:
      1. mic missing or !mic.on:
           reason contains "loading" -> cls 'loading', disabled true
           else                      -> cls 'off', disabled true,
                                        note contains mic.reason
      2. !local.secure  -> cls 'insecure', disabled true,
                           note === micProblem(null, false)
      3. local.blocked  -> cls 'blocked', disabled false (a press retries),
                           note === local.blocked
      4. local.sending  -> cls 'sending', disabled true
      5. local.locked   -> cls 'locked', disabled false, label mentions "tap"
      6. local.recording-> cls 'recording', disabled false,
                           label starts with "Listening"
      7. local.waiting  -> cls 'waiting', disabled false
      8. mic.holder is me and !mic.talking
                        -> cls 'turn', label exactly "Your turn — hold to talk"
      9. mic.holder is someone else:
           me in mic.queue at position n (1-based)
                        -> cls 'queued', label "<holder> is talking · you're
                           <ordinal n>" (1st, 2nd, 3rd, 4th…; straight
                           apostrophe, " · " middle dot), disabled false
           else         -> cls 'taken', label exactly "<holder> is talking",
                           disabled false (holding it queues you, D5)
     10. otherwise      -> cls 'idle', label "Hold to talk", disabled false
    `note` is '' when there is nothing to say.

makeUndo({ms = 3000, send(text), onText(text), setTimeout, clearTimeout})
    -> {show(text), edit(), cancel()}. Uses ONLY the injected timers (a
    countdown may tick with them). show() starts the countdown; send(text)
    is called exactly once when ms have passed. edit() before that calls
    onText(text) once and never sends; cancel() calls neither. edit() or
    cancel() after the send do nothing. The DOM for the card is the
    builder's; extra optional callbacks are allowed.

outcome(status, body) -> {kind, text, message}
    kind 'undo'     status 200, body.confident true, fallback '' and the
                    trimmed text non-empty
    kind 'box'      status 200, not confident (or confident missing) or
                    empty text, fallback ''; message non-empty (body.message
                    or a default such as "Check it and press Send")
    kind 'fallback' body.fallback 'slow' (text = trimmed partial text), or
                    any non-200 status (text ''); message = body.message when
                    given, else a non-empty default
    text is always trimmed.

micProblem(err, secure) -> string
    secure false            -> mentions https and that typing still works
    err.name NotAllowedError-> how to allow the mic in the browser's settings
    err.name NotFoundError  -> no microphone found
    other err               -> a non-empty generic line
    err null, secure true   -> ''
    The three named texts differ from each other.

S7 source facts: talk.js is the only file under static/phone/ that mentions
/mic/ or /stt; it never mentions send-btn nor disables send-text; the claim
body carries `queue: true`; navigator.vibrate([200,100,200]) is guarded;
MAX_MS = 55000; pointer events with setPointerCapture; the talk button's CSS
has touch-action: none and -webkit-touch-callout: none.

Skipped (node parts) when node is not installed.
"""
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PHONE = ROOT / "skills" / "dnd" / "display" / "static" / "phone"
TALK_JS = PHONE / "talk.js"
PHONE_CSS = PHONE / "phone.css"
NODE = shutil.which("node")

_FAKE_CLOCK = r"""
const clock = { now: 0, timers: [], id: 0 };
function fakeSetTimeout(fn, ms) {
  const id = ++clock.id;
  clock.timers.push({ id, at: clock.now + (Number(ms) || 0), fn });
  return id;
}
function fakeClearTimeout(id) { clock.timers = clock.timers.filter((t) => t.id !== id); }
function advance(ms) {
  const end = clock.now + ms;
  for (;;) {
    clock.timers.sort((a, b) => a.at - b.at || a.id - b.id);
    const t = clock.timers[0];
    if (!t || t.at > end) break;
    clock.timers.shift();
    clock.now = t.at;
    t.fn();
  }
  clock.now = end;
}
"""


@unittest.skipIf(NODE is None, "node not installed")
class _Node(unittest.TestCase):

    def run_js(self, body):
        self.assertTrue(TALK_JS.exists(), "static/phone/talk.js is missing")
        script = (f"const T = require({json.dumps(str(TALK_JS))});\n" + _FAKE_CLOCK + body)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(script)
            path = f.name
        try:
            r = subprocess.run([NODE, path], capture_output=True, text=True, encoding="utf-8", timeout=30)
        finally:
            pathlib.Path(path).unlink(missing_ok=True)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        self.assertTrue(lines, "script printed nothing")
        return json.loads(lines[-1])

    def call(self, fn, *args):
        return self.run_js(
            f"if (typeof T[{json.dumps(fn)}] !== 'function') throw new Error('talk.js does not export {fn}()');\n"
            f"console.log(JSON.stringify(T[{json.dumps(fn)}](...{json.dumps(list(args))})));")


# ── makeGesture (AC2) ─────────────────────────────────────────────────────

class Gesture(_Node):

    def steps(self, opts, calls):
        """calls: list of [method, args]; returns the event list of each call."""
        return self.run_js(f"""
if (typeof T.makeGesture !== 'function') throw new Error('talk.js does not export makeGesture()');
const g = T.makeGesture({json.dumps(opts)});
const out = {json.dumps(calls)}.map(([m, a]) => {{
  const r = g[m](...a);
  if (!Array.isArray(r)) throw new Error(m + ' did not return an array: ' + JSON.stringify(r));
  return r;
}});
console.log(JSON.stringify(out));
""")

    O = {"lockPx": 60, "minMs": 300}

    def test_hold_then_let_go_starts_and_stops(self):
        self.assertEqual(self.steps(self.O, [["down", [500, 0]], ["up", [500, 1000]]]),
                         [["start"], ["stop"]])

    def test_a_short_press_is_too_short(self):
        self.assertEqual(self.steps(self.O, [["down", [500, 0]], ["up", [500, 200]]]),
                         [["start"], ["tooShort"]])

    def test_min_ms_boundary(self):
        self.assertEqual(self.steps(self.O, [["down", [500, 0]], ["up", [500, 299]]])[1], ["tooShort"])
        self.assertEqual(self.steps(self.O, [["down", [500, 0]], ["up", [500, 300]]])[1], ["stop"])

    def test_swipe_up_locks_then_lifting_does_nothing_and_a_tap_stops(self):
        ev = self.steps(self.O, [["down", [500, 0]], ["move", [470, 100]], ["move", [430, 200]],
                                 ["move", [400, 250]], ["up", [400, 400]],
                                 ["down", [500, 3000]], ["up", [500, 3080]]])
        self.assertEqual(ev[0], ["start"])
        self.assertEqual(ev[1], [], "30 px up is not a lock yet")
        self.assertEqual(ev[2], ["lock"], "70 px up locks")
        self.assertEqual(ev[3], [], "lock is emitted once")
        self.assertEqual(ev[4], [], "lifting the finger that locked it does nothing")
        self.assertEqual(ev[5] + ev[6], ["stop"], "a tap while locked stops, once")

    def test_moving_down_or_sideways_never_locks(self):
        ev = self.steps(self.O, [["down", [500, 0]], ["move", [600, 100]], ["move", [540, 200]],
                                 ["up", [540, 900]]])
        self.assertEqual(ev, [["start"], [], [], ["stop"]])

    def test_cancel_while_holding_stops(self):
        self.assertEqual(self.steps(self.O, [["down", [500, 0]], ["cancel", []]]),
                         [["start"], ["stop"]])

    def test_cancel_while_locked_does_nothing(self):
        ev = self.steps(self.O, [["down", [500, 0]], ["move", [420, 100]], ["cancel", []]])
        self.assertEqual(ev, [["start"], ["lock"], []])

    def test_idle_moves_and_ups_do_nothing(self):
        self.assertEqual(self.steps(self.O, [["move", [100, 0]], ["up", [100, 10]], ["cancel", []]]),
                         [[], [], []])

    def test_idle_again_after_stop_and_too_short(self):
        ev = self.steps(self.O, [["down", [500, 0]], ["up", [500, 100]],
                                 ["down", [500, 1000]], ["up", [500, 2000]],
                                 ["down", [500, 3000]]])
        self.assertEqual(ev, [["start"], ["tooShort"], ["start"], ["stop"], ["start"]])

    def test_defaults_are_60px_and_300ms(self):
        ev = self.steps({}, [["down", [500, 0]], ["move", [441, 50]], ["move", [440, 60]],
                             ["up", [440, 70]]])
        self.assertEqual(ev[1], [], "59 px is under the default lock distance")
        self.assertEqual(ev[2], ["lock"])
        ev = self.steps({}, [["down", [500, 0]], ["up", [500, 250]]])
        self.assertEqual(ev[1], ["tooShort"], "250 ms is under the default 300 ms")


# ── buttonView (AC1, AC4, AC8) ────────────────────────────────────────────

FREE = {"holder": "", "on": True, "reason": "", "talking": False, "queue": []}
OK = {"secure": True, "blocked": "", "waiting": False, "recording": False,
      "locked": False, "sending": False, "seconds": 0, "note": ""}


def mic(**k):
    d = dict(FREE)
    d.update(k)
    return d


def loc(**k):
    d = dict(OK)
    d.update(k)
    return d


class ButtonView(_Node):

    def view(self, m, me, l):
        return self.call("buttonView", m, me, l)

    def test_only_the_four_fields(self):
        # AC1: nothing in the view can disable or hide the text box.
        for m, l in ((FREE, OK), (mic(on=False, reason="x"), OK), (FREE, loc(secure=False)),
                     (mic(holder="Mira", talking=True), OK),
                     (mic(holder="Mira", talking=True, queue=["Havoc"]), OK),
                     (FREE, loc(blocked="fix it")), (FREE, loc(recording=True))):
            self.assertEqual(set(self.view(m, "Havoc", l)), {"label", "cls", "disabled", "note"})

    def test_idle(self):
        v = self.view(FREE, "Havoc", OK)
        self.assertEqual(v["cls"], "idle")
        self.assertEqual(v["label"], "Hold to talk")
        self.assertFalse(v["disabled"])
        self.assertEqual(v["note"], "")

    def test_someone_else_talking(self):
        v = self.view(mic(holder="Mira", talking=True), "Havoc", OK)
        self.assertEqual(v["label"], "Mira is talking")
        self.assertEqual(v["cls"], "taken")
        self.assertFalse(v["disabled"], "holding it anyway must queue you (D5)")

    def test_queued_second(self):
        v = self.view(mic(holder="Mira", talking=True, queue=["Anony", "Havoc"]), "Havoc", OK)
        self.assertEqual(v["label"], "Mira is talking · you're 2nd")
        self.assertEqual(v["cls"], "queued")
        self.assertFalse(v["disabled"])

    def test_queued_first_and_case_insensitive(self):
        v = self.view(mic(holder="Mira", talking=True, queue=["Havoc"]), "havoc", OK)
        self.assertEqual(v["label"], "Mira is talking · you're 1st")
        self.assertEqual(v["cls"], "queued")

    def test_queued_third_and_fourth(self):
        q = ["A", "B", "Havoc", "D"]
        self.assertTrue(self.view(mic(holder="Mira", talking=True, queue=q), "Havoc", OK)["label"]
                        .endswith("you're 3rd"))
        self.assertTrue(self.view(mic(holder="Mira", talking=True, queue=q), "D", OK)["label"]
                        .endswith("you're 4th"))

    def test_your_turn(self):
        v = self.view(mic(holder="Havoc", talking=False, queue=["Anony"]), "Havoc", OK)
        self.assertEqual(v["label"], "Your turn — hold to talk")
        self.assertEqual(v["cls"], "turn")
        self.assertFalse(v["disabled"])

    def test_off_shows_the_reason(self):
        reason = "speech-to-text isn't installed (pip install faster-whisper)"
        v = self.view(mic(on=False, reason=reason), "Havoc", OK)
        self.assertEqual(v["cls"], "off")
        self.assertTrue(v["disabled"])
        self.assertIn("speech-to-text isn't installed", v["note"])

    def test_off_note_is_one_short_line(self):
        # AC7/D10: QA saw a raw exception wrap to six lines on a 375 px phone.
        reason = ("the speech model didn't load (ValueError: Invalid model size 'bogus-model', "
                  "expected one of: tiny.en, tiny, base.en, base, small.en, small, medium.en, medium, lar)")
        v = self.view(mic(on=False, reason=reason), "Havoc", OK)
        self.assertIn("didn't load", v["note"])
        self.assertNotIn("ValueError", v["note"])
        self.assertLessEqual(len(v["note"]), 80)

    def test_short_reason(self):
        self.assertEqual(self.call("shortReason", "speech-to-text isn't installed (pip install faster-whisper)"),
                         "speech-to-text isn't installed")
        self.assertLessEqual(len(self.call("shortReason", "x " * 80)), 61)

    def test_a_recording_can_still_be_ended_when_speech_goes_off(self):
        v = self.view(mic(on=False, reason="the speech model didn't load"), "Havoc", loc(recording=True, seconds=4))
        self.assertEqual(v["cls"], "recording")
        self.assertFalse(v["disabled"])
        v = self.view(mic(on=False, reason="x"), "Havoc", loc(recording=True, locked=True, seconds=4))
        self.assertEqual(v["cls"], "locked")
        self.assertFalse(v["disabled"])

    def test_loading(self):
        v = self.view(mic(on=False, reason="speech-to-text is loading…"), "Havoc", OK)
        self.assertEqual(v["cls"], "loading")
        self.assertTrue(v["disabled"])

    def test_no_payload_yet(self):
        v = self.view(None, "Havoc", OK)
        self.assertTrue(v["disabled"])
        self.assertIn(v["cls"], ("loading", "off"))

    def test_off_wins_over_insecure(self):
        self.assertEqual(self.view(mic(on=False, reason="x"), "Havoc", loc(secure=False))["cls"], "off")

    def test_insecure_gives_the_https_fix(self):
        r = self.run_js(f"""
console.log(JSON.stringify({{ v: T.buttonView({json.dumps(FREE)}, 'Havoc', {json.dumps(loc(secure=False))}),
                             fix: T.micProblem(null, false) }}));""")
        self.assertEqual(r["v"]["cls"], "insecure")
        self.assertTrue(r["v"]["disabled"])
        self.assertEqual(r["v"]["note"], r["fix"])
        self.assertIn("https", r["v"]["note"])

    def test_missing_secure_counts_as_insecure(self):
        self.assertEqual(self.view(FREE, "Havoc", {})["cls"], "insecure")

    def test_blocked_gives_the_fix_text(self):
        v = self.view(FREE, "Havoc", loc(blocked="Allow the mic in this site's settings."))
        self.assertEqual(v["cls"], "blocked")
        self.assertEqual(v["note"], "Allow the mic in this site's settings.")
        self.assertFalse(v["disabled"], "a press retries asking for the mic")

    def test_recording_says_listening(self):
        v = self.view(mic(holder="Havoc", talking=True), "Havoc", loc(recording=True, seconds=5))
        self.assertEqual(v["cls"], "recording")
        self.assertTrue(v["label"].startswith("Listening"), v["label"])
        self.assertFalse(v["disabled"])

    def test_locked_says_tap(self):
        v = self.view(mic(holder="Havoc", talking=True), "Havoc", loc(recording=True, locked=True, seconds=12))
        self.assertEqual(v["cls"], "locked")
        self.assertIn("tap", v["label"].lower())
        self.assertFalse(v["disabled"])

    def test_sending(self):
        v = self.view(FREE, "Havoc", loc(sending=True))
        self.assertEqual(v["cls"], "sending")
        self.assertTrue(v["disabled"])

    def test_waiting_after_press(self):
        v = self.view(FREE, "Havoc", loc(waiting=True))
        self.assertEqual(v["cls"], "waiting")
        self.assertFalse(v["disabled"])

    def test_extra_note_passes_through_when_idle(self):
        v = self.view(FREE, "Havoc", loc(note="Mic allowed — now hold to talk"))
        self.assertEqual(v["cls"], "idle")
        self.assertEqual(v["note"], "Mic allowed — now hold to talk")


# ── makeUndo (AC3) ────────────────────────────────────────────────────────

class Undo(_Node):

    def scenario(self, body, opts="{}"):
        return self.run_js(f"""
if (typeof T.makeUndo !== 'function') throw new Error('talk.js does not export makeUndo()');
const ev = {{ send: [], text: [] }};
const u = T.makeUndo(Object.assign({{
  send: (t) => {{ ev.send.push({{ t: clock.now, text: t }}); }},
  onText: (t) => {{ ev.text.push({{ t: clock.now, text: t }}); }},
  setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
}}, {opts}));
{body}
console.log(JSON.stringify(ev));
""")

    def test_sends_once_after_3000_ms(self):
        ev = self.run_js("""
const ev = { send: [], text: [], at2999: -1 };
const u = T.makeUndo({ ms: 3000, send: (t) => ev.send.push({ t: clock.now, text: t }),
  onText: (t) => ev.text.push(t), setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout });
u.show('I creep up to the door and listen.');
advance(2999); ev.at2999 = ev.send.length;
advance(1); advance(10000);
console.log(JSON.stringify(ev));
""")
        self.assertEqual(ev["at2999"], 0, "sent before 3 s")
        self.assertEqual(ev["send"], [{"t": 3000, "text": "I creep up to the door and listen."}])
        self.assertEqual(ev["text"], [])

    def test_default_is_3000_ms(self):
        ev = self.scenario("u.show('hi there'); advance(2999); ev.mid = ev.send.length; advance(1);")
        self.assertEqual(ev["mid"], 0)
        self.assertEqual(len(ev["send"]), 1)

    def test_edit_moves_it_to_the_box_and_never_sends(self):
        ev = self.scenario("u.show('I listen'); advance(1000); u.edit(); advance(20000);")
        self.assertEqual(ev["send"], [])
        self.assertEqual([x["text"] for x in ev["text"]], ["I listen"])

    def test_cancel_drops_it(self):
        ev = self.scenario("u.show('I listen'); advance(1000); u.cancel(); advance(20000);")
        self.assertEqual(ev["send"], [])
        self.assertEqual(ev["text"], [])

    def test_edit_or_cancel_after_the_send_do_nothing(self):
        ev = self.scenario("u.show('I listen'); advance(3000); u.edit(); u.cancel(); advance(5000);")
        self.assertEqual(len(ev["send"]), 1)
        self.assertEqual(ev["text"], [])

    def test_a_second_card_sends_the_first_one_first(self):
        # Reviewer S3: a new transcript while a card counts down must not drop it.
        ev = self.scenario("u.show('first'); advance(1000); u.flush(); u.show('second'); advance(3000);")
        self.assertEqual([x["text"] for x in ev["send"]], ["first", "second"])

    def test_flush_with_nothing_live_does_nothing(self):
        ev = self.scenario("u.flush(); u.show('a'); advance(3000); u.flush(); advance(5000);")
        self.assertEqual([x["text"] for x in ev["send"]], ["a"])

    def test_uses_the_injected_timers_only(self):
        # A real setTimeout would fire after the script printed: no send at 3 s.
        ev = self.scenario("u.show('x y'); advance(3000);")
        self.assertEqual(len(ev["send"]), 1)


# ── outcome (AC3, AC7) ────────────────────────────────────────────────────

class Outcome(_Node):

    def out(self, status, body):
        return self.call("outcome", status, body)

    def test_confident_is_undo(self):
        o = self.out(200, {"text": " I listen at the door. ", "confident": True, "fallback": "", "message": ""})
        self.assertEqual(o["kind"], "undo")
        self.assertEqual(o["text"], "I listen at the door.")

    def test_unsure_goes_to_the_box_with_a_note(self):
        o = self.out(200, {"text": "uh the door", "confident": False, "fallback": "",
                           "message": "Check it and press Send."})
        self.assertEqual(o["kind"], "box")
        self.assertEqual(o["text"], "uh the door")
        self.assertTrue(o["message"])

    def test_confident_missing_is_unsure(self):
        o = self.out(200, {"text": "I listen"})
        self.assertEqual(o["kind"], "box")
        self.assertTrue(o["message"], "a default note when the server gave none")

    def test_empty_never_auto_sends(self):
        for t in ("", "   "):
            o = self.out(200, {"text": t, "confident": True, "fallback": "", "message": ""})
            self.assertEqual(o["kind"], "box", repr(t))
            self.assertEqual(o["text"], "")

    def test_slow_is_fallback_with_partial_text(self):
        msg = "Couldn't hear that — type it instead"
        o = self.out(200, {"text": " I creep ", "confident": False, "fallback": "slow", "message": msg})
        self.assertEqual(o, {"kind": "fallback", "text": "I creep", "message": msg})

    def test_slow_never_auto_sends_even_if_marked_confident(self):
        o = self.out(200, {"text": "I creep", "confident": True, "fallback": "slow", "message": "m"})
        self.assertEqual(o["kind"], "fallback")

    def test_off_and_failed_are_fallback_with_an_empty_box(self):
        msg = "Couldn't hear that — type it instead"
        for status, fb in ((503, "off"), (422, "failed"), (413, "failed"), (400, "failed")):
            o = self.out(status, {"error": "e", "fallback": fb, "message": msg})
            self.assertEqual(o, {"kind": "fallback", "text": "", "message": msg}, status)

    def test_other_errors_are_fallback_with_a_default_message(self):
        for status in (0, 409, 500):
            o = self.out(status, {})
            self.assertEqual(o["kind"], "fallback", status)
            self.assertEqual(o["text"], "")
            self.assertTrue(o["message"], status)


# ── micProblem (AC8) ──────────────────────────────────────────────────────

class MicProblem(_Node):

    def test_insecure(self):
        t = self.call("micProblem", None, False)
        self.assertIn("https", t)
        self.assertRegex(t.lower(), r"typ")

    def test_insecure_wins_over_any_error(self):
        self.assertEqual(self.call("micProblem", {"name": "NotAllowedError"}, False),
                         self.call("micProblem", None, False))

    def test_permission_denied(self):
        t = self.call("micProblem", {"name": "NotAllowedError"}, True)
        self.assertRegex(t.lower(), r"allow")
        self.assertRegex(t.lower(), r"setting")

    def test_no_mic_found(self):
        t = self.call("micProblem", {"name": "NotFoundError"}, True)
        self.assertRegex(t.lower(), r"no (mic|microphone)|found")

    def test_other_error_is_generic(self):
        self.assertTrue(self.call("micProblem", {"name": "NotReadableError"}, True))

    def test_no_problem(self):
        self.assertEqual(self.call("micProblem", None, True), "")

    def test_the_three_texts_differ(self):
        texts = {self.call("micProblem", None, False),
                 self.call("micProblem", {"name": "NotAllowedError"}, True),
                 self.call("micProblem", {"name": "NotFoundError"}, True)}
        self.assertEqual(len(texts), 3)


class Exports(_Node):

    def test_mount_still_exported(self):
        self.assertTrue(self.run_js("console.log(JSON.stringify(typeof T.mount === 'function'));"))


# ── S7: source checks on the wiring ───────────────────────────────────────

class TalkSource(unittest.TestCase):

    def assertRegex(self, text, pattern, msg=None):   # don't dump the whole file on a miss
        self.assertTrue(re.search(pattern, text), msg or f"no match for {pattern!r}")

    @classmethod
    def setUpClass(cls):
        cls.src = TALK_JS.read_text(encoding="utf-8")

    def test_only_talk_js_touches_mic_and_stt(self):
        for f in PHONE.rglob("*.js"):
            if f.name == "talk.js":
                continue
            s = f.read_text(encoding="utf-8")
            self.assertNotIn("/mic/", s, f.name)
            self.assertNotRegex(s, r"['\"`]/stt\b", f.name)
        self.assertIn("/mic/claim", self.src)
        self.assertIn("/mic/release", self.src)
        self.assertIn("/stt", self.src)

    def test_never_touches_send_button_or_disables_the_box(self):
        self.assertNotIn("send-btn", self.src)
        self.assertNotRegex(self.src, r"send-text[\s\S]{0,120}\.disabled\s*=\s*true")

    def test_claim_asks_to_queue(self):
        i = self.src.find("/mic/claim")
        self.assertNotEqual(i, -1)
        window = self.src[max(0, i - 400): i + 400]
        self.assertRegex(window, r"queue\s*:\s*true", "the claim body must carry queue: true")

    def test_buzz_is_guarded(self):
        self.assertRegex(self.src, r"vibrate\??\.?\(\s*\[\s*200\s*,\s*100\s*,\s*200\s*\]\s*\)")
        guard = (r"typeof\s+[\w.]*vibrate\s*={2,3}\s*['\"]function['\"]"
                 r"|[\w.]*\.vibrate\s*&&"
                 r"|if\s*\([^)]*\.vibrate\s*\)"
                 r"|\.vibrate\?\.\(")
        self.assertRegex(self.src, guard, "navigator.vibrate must be guarded (iOS has none)")

    def test_release_survives_the_page_closing(self):
        # QA defect 1: a plain fetch on pagehide is cancelled; the mic stayed held 60 s.
        self.assertIn("keepalive: true", self.src)

    def test_a_blocked_mic_leaves_the_line(self):
        # QA defect 2: a queued phone with no mic must not be offered the turn.
        self.assertRegex(self.src, r"c\.status === 200 \|\| c\.status === 409\) releaseQuiet\(\)")

    def test_an_earlier_card_is_flushed(self):
        self.assertIn("undo.flush()", self.src)

    def test_clip_cap_is_55_s(self):
        self.assertRegex(self.src, r"\bMAX_MS\s*=\s*55_?000\b")
        self.assertNotRegex(self.src, r"\bMAX_MS\s*=\s*45_?000\b")

    def test_pointer_events_with_capture(self):
        for ev in ("pointerdown", "pointermove", "pointerup", "pointercancel"):
            self.assertIn(ev, self.src)
        self.assertIn("setPointerCapture", self.src)

    def test_mount_takes_on_send(self):
        self.assertIn("onSend", self.src)
        self.assertIn("onText", self.src)


class TalkCss(unittest.TestCase):

    def rules(self):
        css = re.sub(r"/\*[\s\S]*?\*/", "", PHONE_CSS.read_text(encoding="utf-8"))
        return [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]

    def test_talk_button_has_no_touch_scroll_or_callout(self):
        bodies = " ".join(b for s, b in self.rules() if "talk-btn" in s)
        self.assertTrue(bodies, "no CSS rule for the talk button")
        self.assertRegex(bodies, r"touch-action\s*:\s*none")
        self.assertRegex(bodies, r"-webkit-touch-callout\s*:\s*none")


if __name__ == "__main__":
    unittest.main()
