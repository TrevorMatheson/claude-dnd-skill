"""The TV's talking badge, line and ducking rule (Pass the mic, plan S8, S9).

AC6 — the TV shows "🎙 <name>" while someone holds the mic, with the line
      under it (micView; the 1 s timing is a browser check).
AC5 — narration drops to about 30% while someone talks and comes back to
      full when they let go (duckLevel; the audio side is in
      tests/test_tv_voice.py, TestWebAudioDuck).

Interface the builder must match (static/tv/mic.js; attaches as window.TV.mic
like the other TV modules and ends with
`if (typeof module !== 'undefined') module.exports = api`):

  micView(mic) -> {show, name, talking, queue}
      mic = the server's `mic` payload {holder, on, reason, talking, queue},
      or null/undefined.
      show    true only when mic.holder is non-empty
      name    mic.holder ('' when none)
      talking mic.talking as a bool (false = the turn is offered, waiting for
              them to press: drawn as waiting)
      queue   mic.queue names in order, with the holder left out
              (case-insensitive); [] when none
  duckLevel(mic) -> 0.3 when mic.holder is set and mic.talking is true;
      1 otherwise (offered, free, null, undefined, {}).
  mount(el) -> {apply(mic)} draws the badge and the line into #tv-mic.

tv.html has #tv-mic and loads /static/tv/mic.js before /static/tv/tv.js.
tv.js on a payload with p.mic: `<badge>.apply(p.mic)` and
`audio.duck(TV.mic.duckLevel(p.mic))`, and exposes
`TV.audioLevel = () => audio.level()`.

Node parts are skipped when node is not installed.
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = ROOT / "skills" / "dnd" / "display"
MIC_JS = DISPLAY / "static" / "tv" / "mic.js"
TV_JS = DISPLAY / "static" / "tv" / "tv.js"
TV_CSS = DISPLAY / "static" / "tv" / "tv.css"
TV_HTML = DISPLAY / "templates" / "tv.html"
NODE = shutil.which("node")


@unittest.skipIf(NODE is None, "node not installed")
class _MicNode(unittest.TestCase):

    def run_js(self, body):
        self.assertTrue(MIC_JS.exists(), "not built yet: static/tv/mic.js")
        js = ("globalThis.window = globalThis.window || { TV: {} };\n"
              f"const M = require({json.dumps(str(MIC_JS))});\n" + body)
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def call(self, fn, *args):
        return self.run_js(
            f"if (typeof M[{json.dumps(fn)}] !== 'function') throw new Error('mic.js does not export {fn}()');\n"
            f"const a = {json.dumps(list(args))};\n"
            # JSON has no undefined: the sentinel "__undef__" stands for it.
            f"console.log(JSON.stringify(M[{json.dumps(fn)}](...a.map((x) => x === '__undef__' ? undefined : x))));")


def mic(holder="", talking=False, queue=None, on=True):
    return {"holder": holder, "on": on, "reason": "", "talking": talking, "queue": queue or []}


# ── S8: micView (AC6) ─────────────────────────────────────────────────────

class MicView(_MicNode):

    def test_hidden_with_no_holder(self):
        v = self.call("micView", mic())
        self.assertFalse(v["show"])
        self.assertEqual(v["name"], "")
        self.assertEqual(v["queue"], [])

    def test_hidden_with_no_payload(self):
        for m in (None, "__undef__", {}):
            v = self.call("micView", m)
            self.assertEqual(v, {"show": False, "name": "", "talking": False, "queue": []}, m)

    def test_shows_the_talker(self):
        v = self.call("micView", mic("Mira", True))
        self.assertEqual(v, {"show": True, "name": "Mira", "talking": True, "queue": []})

    def test_line_in_order(self):
        v = self.call("micView", mic("Mira", True, ["Havoc", "Anony"]))
        self.assertEqual(v["queue"], ["Havoc", "Anony"])

    def test_line_leaves_out_the_holder(self):
        v = self.call("micView", mic("Mira", True, ["mira", "Havoc"]))
        self.assertEqual(v["queue"], ["Havoc"])

    def test_offered_turn_is_waiting(self):
        v = self.call("micView", mic("Havoc", False, ["Anony"]))
        self.assertTrue(v["show"])
        self.assertEqual(v["name"], "Havoc")
        self.assertFalse(v["talking"])
        self.assertEqual(v["queue"], ["Anony"])

    def test_attaches_to_window_tv_and_has_mount(self):
        r = self.run_js("console.log(JSON.stringify({ tv: !!(window.TV && window.TV.mic"
                        " && typeof window.TV.mic.micView === 'function'), mount: typeof M.mount }));")
        self.assertTrue(r["tv"], "mic.js must attach as window.TV.mic")
        self.assertEqual(r["mount"], "function")


# ── S9: duckLevel (AC5) ───────────────────────────────────────────────────

class DuckLevel(_MicNode):

    def test_ducks_to_30_percent_while_talking(self):
        self.assertAlmostEqual(self.call("duckLevel", mic("Mira", True)), 0.3)
        self.assertAlmostEqual(self.call("duckLevel", mic("Mira", True, ["Havoc"])), 0.3)

    def test_full_when_offered(self):
        self.assertEqual(self.call("duckLevel", mic("Havoc", False, ["Anony"])), 1)

    def test_full_when_free(self):
        self.assertEqual(self.call("duckLevel", mic()), 1)

    def test_full_with_no_mic_data(self):
        for m in (None, "__undef__", {}):
            self.assertEqual(self.call("duckLevel", m), 1, m)


# ── S8 / S9: page wiring (source checks) ─────────────────────────────────

class TvPageWiring(unittest.TestCase):

    def assertRegex(self, text, pattern, msg=None):   # don't dump the whole file on a miss
        self.assertTrue(re.search(pattern, text), msg or f"no match for {pattern!r}")

    def test_tv_html_has_the_badge_slot(self):
        self.assertRegex(TV_HTML.read_text(encoding="utf-8"), r'id="tv-mic"')

    def test_mic_js_loads_before_tv_js(self):
        srcs = re.findall(r'<script[^>]+src="([^"]+)"', TV_HTML.read_text(encoding="utf-8"))
        self.assertIn("/static/tv/mic.js", srcs)
        self.assertLess(srcs.index("/static/tv/mic.js"), srcs.index("/static/tv/tv.js"))

    def test_tv_js_mounts_the_badge(self):
        src = TV_JS.read_text(encoding="utf-8")
        self.assertRegex(src, r"TV\.mic\.mount\(\s*document\.getElementById\(\s*['\"]tv-mic['\"]\s*\)")

    def test_tv_js_applies_p_mic(self):
        self.assertRegex(TV_JS.read_text(encoding="utf-8"), r"\.apply\(\s*p\.mic\s*\)")

    def test_tv_css_styles_the_badge(self):
        self.assertIn("tv-mic", TV_CSS.read_text(encoding="utf-8"))

    # S9
    def test_tv_js_ducks_on_p_mic(self):
        self.assertRegex(TV_JS.read_text(encoding="utf-8"),
                         r"audio\.duck\(\s*TV\.mic\.duckLevel\(\s*p\.mic\s*\)\s*\)")

    def test_tv_js_exposes_audio_level(self):
        self.assertRegex(TV_JS.read_text(encoding="utf-8"),
                         r"TV\.audioLevel\s*=\s*\(\s*\)\s*=>\s*audio\.level\(\s*\)")


if __name__ == "__main__":
    unittest.main()
