"""Web app plan step S16: the "Waiting on…" countdown (AC18, D34).

AC18 — with "everyone" and 90 s ... the "Waiting on…" banner counts down.
D34  — The "Waiting on…" banner shows the time left.

The game server broadcasts {"response": {"remaining_ms", "limit_s"}} when a
deadline starts (and replays it on /stream with the time left), and
{"response": null} when it is cleared. The phone and the TV count down from
their own clock, so a skewed phone clock doesn't matter.

Interface pinned (static/tv/panels.js, run through node as
tests/test_tv_party_temp.py does):

  makeWaitModel(opts)
      opts.now  () -> ms, the model's clock (default Date.now). Read when a
                `response` payload arrives (deadline = now() + remaining_ms)
                and on every view().
      apply({response: {remaining_ms, limit_s}})  starts / replaces the count
      apply({response: null})                     stops it
  view() -> {text, cls, names, timer}
      timer  "m:ss" of the time left, seconds rounded up, never below "0:00";
             "" when no response is running or the DM is responding.
      text   while waiting and counting: "Waiting on Bree · 0:45"
             (the existing text, " · ", then timer). Unchanged otherwise.
  mount({bar}).render(resolved, stats, wait)  the TV bar shows the timer too.

play.js and tv.js redraw once a second while counting (a 1000 ms interval or
timeout); the browser check in verify watches it tick.
Skipped when node is not installed.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "skills" / "dnd" / "display" / "static"
PANELS_JS = STATIC / "tv" / "panels.js"
PLAY_JS = STATIC / "phone" / "play.js"
TV_JS = STATIC / "tv" / "tv.js"
NODE = shutil.which("node")

_PRELUDE = """
globalThis.window = globalThis.window || { TV: {} };
const P = require(%(panels)s);
const out = (v) => console.log(JSON.stringify(v));
let T = 1000000;
const w = P.makeWaitModel({ now: () => T, setTimeout: () => 0, clearTimeout: () => {} });
w.apply({ stats: { players: [{ name: 'Ash' }, { name: 'Bree' }] } });
w.apply({ staged_inputs: { Ash: { text: 'I look.', ready: true } } });
"""


@unittest.skipUnless(NODE, "node is not installed")
class _NodeCase(unittest.TestCase):

    def run_js(self, body: str):
        script = _PRELUDE % {"panels": json.dumps(str(PANELS_JS))} + body
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(script)
            path = f.name
        try:
            r = subprocess.run([NODE, path], capture_output=True, text=True,
                               encoding="utf-8", timeout=30)
        finally:
            pathlib.Path(path).unlink(missing_ok=True)
        if r.returncode != 0:
            self.fail("node failed:\n" + (r.stderr or r.stdout)[-1500:])
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        self.assertTrue(lines, "scenario printed nothing")
        return json.loads(lines[-1])


class Countdown(_NodeCase):

    def test_no_timer_without_response(self):
        v = self.run_js("out(w.view());")
        self.assertEqual(v["text"], "Waiting on Bree")
        self.assertFalse(v.get("timer"), v)

    def test_banner_shows_time_left(self):
        v = self.run_js("w.apply({ response: { remaining_ms: 45000, limit_s: 90 } }); out(w.view());")
        self.assertEqual(v["text"], "Waiting on Bree · 0:45")
        self.assertEqual(v.get("timer"), "0:45")
        self.assertEqual(v["names"], ["Bree"])

    def test_counts_down_on_its_own_clock(self):
        res = self.run_js(
            "w.apply({ response: { remaining_ms: 45000, limit_s: 90 } });"
            "const seen = [];"
            "for (const dt of [0, 1000, 15000, 44000]) { T = 1000000 + dt; seen.push(w.view().text); }"
            "out(seen);")
        self.assertEqual(res, ["Waiting on Bree · 0:45", "Waiting on Bree · 0:44",
                               "Waiting on Bree · 0:30", "Waiting on Bree · 0:01"])

    def test_minutes(self):
        v = self.run_js("w.apply({ response: { remaining_ms: 90000, limit_s: 90 } }); out(w.view());")
        self.assertEqual(v["text"], "Waiting on Bree · 1:30")

    def test_never_negative(self):
        v = self.run_js("w.apply({ response: { remaining_ms: 5000, limit_s: 90 } });"
                        "T += 9000; out(w.view());")
        self.assertEqual(v.get("timer"), "0:00")
        self.assertNotIn("-", v["text"])

    def test_null_clears(self):
        v = self.run_js("w.apply({ response: { remaining_ms: 45000, limit_s: 90 } });"
                        "w.apply({ response: null }); out(w.view());")
        self.assertEqual(v["text"], "Waiting on Bree")
        self.assertFalse(v.get("timer"), v)

    def test_replay_replaces_the_count(self):
        # A reconnect replays the time left from the server, not a stale one.
        v = self.run_js("w.apply({ response: { remaining_ms: 90000, limit_s: 90 } });"
                        "T += 5000;"
                        "w.apply({ response: { remaining_ms: 30000, limit_s: 90 } }); out(w.view());")
        self.assertEqual(v.get("timer"), "0:30")

    def test_other_payloads_keep_the_count(self):
        v = self.run_js("w.apply({ response: { remaining_ms: 45000, limit_s: 90 } });"
                        "T += 10000;"
                        "w.apply({ staged_inputs: { Ash: { text: 'I look.', ready: true } } });"
                        "w.apply({ awaiting: null });"
                        "out(w.view());")
        self.assertEqual(v["text"], "Waiting on Bree · 0:35")

    def test_no_timer_while_dm_responds(self):
        v = self.run_js("w.apply({ response: { remaining_ms: 45000, limit_s: 90 } });"
                        "w.apply({ queue_status: ['Ash'] }); out(w.view());")
        self.assertEqual(v["text"], "The DM is responding…")
        self.assertFalse(v.get("timer"), v)

    def test_tv_bar_shows_the_timer(self):
        html = self.run_js(
            "w.apply({ response: { remaining_ms: 45000, limit_s: 90 } });"
            "const bar = { innerHTML: '' };"
            "P.mount({ bar }).render({ mode: 'story', left: [], right: [] },"
            "  { players: [{ name: 'Ash' }, { name: 'Bree' }] }, w);"
            "out(bar.innerHTML);")
        self.assertIn("Bree", html)
        self.assertIn("0:45", html, f"the TV bar has no countdown: {html}")

    def test_tv_bar_no_timer_without_response(self):
        html = self.run_js(
            "const bar = { innerHTML: '' };"
            "P.mount({ bar }).render({ mode: 'story', left: [], right: [] },"
            "  { players: [{ name: 'Ash' }, { name: 'Bree' }] }, w);"
            "out(bar.innerHTML);")
        self.assertIn("Bree", html)
        self.assertNotRegex(html, r"\d:\d\d")


class RedrawEverySecond(unittest.TestCase):
    """The banner text only changes when something redraws it: play.js and
    tv.js tick once a second while a countdown runs."""

    PATTERN = re.compile(r"set(Interval|Timeout)\([^;]{0,200}?,\s*1000\s*\)")

    def test_phone_redraws(self):
        self.assertTrue(self.PATTERN.search(PLAY_JS.read_text(encoding="utf-8")),
                        "play.js has no 1 s redraw for the countdown")

    def test_tv_redraws(self):
        self.assertTrue(self.PATTERN.search(TV_JS.read_text(encoding="utf-8")),
                        "tv.js has no 1 s redraw for the countdown")


if __name__ == "__main__":
    unittest.main()
