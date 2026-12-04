"""Web app plan step S17, the TV side: the host's replay and pause.

AC21 — The Host tab's replay and pause/resume controls work.
D39  — Replay any narration or NPC voice block; pause or resume narration.

Plan S17: "The TV plays a replay only when nothing live is speaking, the rule
at voice.js:157, and the Host tab says 'the TV is busy, try again'." Pause
"takes effect at the next sentence".

Contract this file assumes (plan Shape, "TV"):

  static/tv/voice.js  makeVoice(deps) gains
    pause()    the step now playing finishes (its audio is not cut and its
               text types out); no later step starts until resume(). Paused
               while idle: a block enqueued then waits too.
    resume()   the timeline carries on from the next step, in order. Calling
               it when not paused does nothing (no second pump).
  static/tv/voice.js  makeWebAudio() gains suspend() and resume(), which
               call the AudioContext's suspend() and resume().

  static/tv/feed.js   mount(el, model, {voice, onHostReplay})
    apply({"host_replay": {"seq": N}}) finds the feed block with seq N and
    calls voice.replay(block) with that block (the model's own block, so
    voice.replay sees its text, npc and voice). It then calls
        opts.onHostReplay({seq: N, ok: true})
    when voice.replay returned true, or
        opts.onHostReplay({seq: N, ok: false, message: "the TV is busy, try again"})
    when voice.replay refused because live voice is speaking. A seq the feed
    doesn't have: voice.replay is not called, and onHostReplay gets ok: false.
    How tv.js relays onHostReplay to the Host tab is not pinned here.

  static/tv/tv.js     on {"narration_paused": true} calls voice.pause(), on
                      {"narration_paused": false} voice.resume().

The real voice.js and feed.js run in node; audio, /tts and the DOM are fakes.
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

from tests.test_tv_voice import _PRELUDE as VOICE_PRELUDE

ROOT = pathlib.Path(__file__).resolve().parent.parent
TV_STATIC = ROOT / "skills" / "dnd" / "display" / "static" / "tv"
FEED_JS = TV_STATIC / "feed.js"
VOICE_JS = TV_STATIC / "voice.js"
TV_JS = TV_STATIC / "tv.js"
NODE = shutil.which("node")

S1 = "The bell tolls once over the chapel. "
S2 = "Water seeps between the old stones. "
S3 = "Something moves below the altar."
NARR3 = S1 + S2 + S3
BUSY = "the TV is busy, try again"

_VOICE_EXTRA = r"""
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(cond, ms) {
  const t0 = Date.now();
  while (!cond()) { if (Date.now() - t0 > ms) return false; await sleep(5); }
  return true;
}
function needPause() {
  if (typeof v.pause !== 'function' || typeof v.resume !== 'function') {
    throw new Error('makeVoice() has no pause()/resume()');
  }
}
"""

# A small fake DOM (what feed.mount() touches), the real model and feed.
_FEED_PRELUDE = r"""
function cls(el) {
  return {
    contains: (c) => el.className.split(/\s+/).includes(c),
    toggle(c, on) {
      const has = this.contains(c);
      if (on === undefined) on = !has;
      if (on && !has) el.className = (el.className + ' ' + c).trim();
      if (!on && has) el.className = el.className.split(/\s+/).filter((x) => x !== c).join(' ');
    },
    add(c) { this.toggle(c, true); },
    remove(c) { this.toggle(c, false); },
  };
}
function El(tag) {
  const el = {
    tagName: String(tag).toUpperCase(), children: [], className: '', dataset: {}, attrs: {},
    _html: '', _text: null, hidden: false, disabled: false, type: '', title: '',
    get innerHTML() { return this._html; },
    set innerHTML(v) { this._html = String(v); this._text = null; this.children = []; },
    get textContent() { return (this._text != null ? this._text : this._html) + this.children.map((c) => c.textContent).join(''); },
    set textContent(v) { this._text = String(v); this._html = ''; this.children = []; },
    get lastElementChild() { return this.children[this.children.length - 1] || null; },
    appendChild(c) { if (c && c.isFragment) { this.children.push(...c.children); return c; } this.children.push(c); return c; },
    replaceChildren(...cs) { this.children = []; cs.forEach((c) => this.appendChild(c)); },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener() {},
    all() { return this.children.flatMap((c) => [c, ...c.all()]); },
    querySelector(sel) {
      let m = /^\[data-key="([^"]+)"\]$/.exec(sel);
      if (m) return this.all().find((e) => e.dataset.key === m[1]) || null;
      m = /^\.([\w-]+)$/.exec(sel);
      if (m) return this.all().find((e) => e.classList.contains(m[1])) || null;
      return null;
    },
  };
  el.classList = cls(el);
  return el;
}
globalThis.document = {
  createElement: (t) => El(t),
  createDocumentFragment: () => Object.assign(El('#fragment'), { isFragment: true }),
};
const { makeFeedModel, mount } = require(%(feed)s);
const { makeVoice } = require(%(voice)s);
const out = (v) => console.log(JSON.stringify(v));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const reports = [];
const onHostReplay = (r) => reports.push(JSON.parse(JSON.stringify(r)));
"""


@unittest.skipUnless(NODE, "node is not installed")
class _NodeCase(unittest.TestCase):

    def run_js(self, script: str):
        missing = [p.name for p in (FEED_JS, VOICE_JS) if not p.exists()]
        if missing:
            self.fail("missing: static/tv/" + ", ".join(missing))
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(script)
            path = f.name
        try:
            r = subprocess.run([NODE, path], capture_output=True, text=True, encoding="utf-8", timeout=40)
        finally:
            pathlib.Path(path).unlink(missing_ok=True)
        if r.returncode != 0:
            self.fail("node failed:\n" + (r.stderr or r.stdout)[-1500:])
        lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
        self.assertTrue(lines, "scenario printed nothing: " + r.stdout[-500:])
        return json.loads(lines[-1])

    def voice(self, body: str):
        script = (VOICE_PRELUDE % {"voice": json.dumps(str(VOICE_JS))} + _VOICE_EXTRA
                  + "\n(async () => {\n" + body
                  + "\n})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });\n")
        return self.run_js(script)

    def feed(self, body: str):
        script = (_FEED_PRELUDE % {"feed": json.dumps(str(FEED_JS)), "voice": json.dumps(str(VOICE_JS))}
                  + "\n(async () => {\n" + body
                  + "\nprocess.exit(0);\n})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });\n")
        return self.run_js(script)


# ─── voice.pause() / resume() ────────────────────────────────────────────────

class TestVoicePause(_NodeCase):

    def test_pause_finishes_the_current_step_then_holds(self):
        res = self.voice(f"""
v = makeVoice(deps());
needPause();
v.enqueue({{ seq: 1, text: {json.dumps(NARR3)} }});
await until(() => ev.play.length >= 1, 3000);
v.pause();
const firstMs = ev.play[0].ms;
await sleep(firstMs + 900);           // well past the end of sentence one
const held = {{ plays: ev.play.length, ends: ev.end.length, types: ev.type.length, stops: ev.stops.length }};
v.resume();
const res = await Promise.race([v.idle().then(() => 'idle'), sleep(15000).then(() => 'stalled')]);
console.log(JSON.stringify({{ held, res, plays: ev.play.map((p) => p.text), ends: ev.end, play0: ev.play[0] }}));
process.exit(0);
""")
        held = res["held"]
        self.assertEqual(held["plays"], 1, f"a step started while paused: {res['plays']}")
        self.assertEqual(held["ends"], 1, "the step playing when paused did not finish")
        self.assertEqual(held["types"], 1, "the paused step's text did not type, or the next one did")
        self.assertEqual(held["stops"], 0, "pause cut the audio off")
        self.assertGreaterEqual(res["ends"][0]["t"] - res["play0"]["t"], res["play0"]["ms"] - 5,
                                "the current sentence was cut short")
        self.assertEqual(res["res"], "idle", "resume() did not carry on")
        self.assertEqual(res["plays"], [S1.strip(), S2.strip(), S3.strip()])

    def test_paused_while_idle_holds_the_next_block(self):
        res = self.voice(f"""
v = makeVoice(deps());
needPause();
v.pause();
v.enqueue({{ seq: 2, text: {json.dumps(S3)} }});
await sleep(700);
const held = {{ plays: ev.play.length, types: ev.type.length }};
v.resume();
const res = await Promise.race([v.idle().then(() => 'idle'), sleep(15000).then(() => 'stalled')]);
console.log(JSON.stringify({{ held, res, plays: ev.play.map((p) => p.text) }}));
process.exit(0);
""")
        self.assertEqual(res["held"], {"plays": 0, "types": 0})
        self.assertEqual(res["res"], "idle")
        self.assertEqual(res["plays"], [S3])

    def test_resume_when_not_paused_changes_nothing(self):
        res = self.voice(f"""
v = makeVoice(deps());
needPause();
v.enqueue({{ seq: 3, text: {json.dumps(NARR3)} }});
await until(() => ev.play.length >= 1, 3000);
v.resume();
v.resume();
const res = await Promise.race([v.idle().then(() => 'idle'), sleep(15000).then(() => 'stalled')]);
console.log(JSON.stringify({{ res, maxPlaying, plays: ev.play.map((p) => p.text) }}));
process.exit(0);
""")
        self.assertEqual(res["res"], "idle")
        self.assertEqual(res["maxPlaying"], 1, "resume() started a second pump: two clips at once")
        self.assertEqual(res["plays"], [S1.strip(), S2.strip(), S3.strip()])

    def test_web_audio_suspend_and_resume(self):
        res = self.voice("""
const calls = [];
globalThis.window.AudioContext = function () {
  this.state = 'running';
  this.currentTime = 0;
  this.destination = {};
  this.createGain = () => ({ gain: { value: 1, setTargetAtTime() {} }, connect() {} });
  this.suspend = () => { calls.push('suspend'); this.state = 'suspended'; return Promise.resolve(); };
  this.resume = () => { calls.push('resume'); this.state = 'running'; return Promise.resolve(); };
};
const audio = mod.makeWebAudio();
if (typeof audio.suspend !== 'function' || typeof audio.resume !== 'function') {
  throw new Error('makeWebAudio() has no suspend()/resume()');
}
audio.context();
await audio.suspend();
await audio.resume();
console.log(JSON.stringify({ calls }));
process.exit(0);
""")
        self.assertEqual(res["calls"], ["suspend", "resume"])


# ─── feed answers host_replay ────────────────────────────────────────────────

class TestFeedHostReplay(_NodeCase):

    def test_host_replay_calls_voice_replay_with_the_matching_block(self):
        res = self.feed("""
const replays = [];
const voice = {
  enqueue() {}, reset() {}, stopReplay() {}, replaying: () => null,
  replay(b) { replays.push({ seq: b && b.seq, text: b && b.text, npc: b && b.npc || null }); return true; },
};
const feed = mount(El('div'), makeFeedModel(), { voice, onHostReplay });
feed.apply({ hello: { epoch: 'E1' } });
feed.apply({ replay_batch: [
  { seq: 5, text: 'The bell tolls once over the chapel.' },
  { seq: 6, npc: 'Vesna', voice: 'af_kore', text: 'Mind the water, friend.' },
  { seq: 7, text: 'Havoc steps forward.', player: 'Havoc' },
] });
feed.apply({ host_replay: { seq: 6 } });
const afterSix = replays.slice();
feed.apply({ host_replay: { seq: 5 } });
out({ afterSix, replays, reports });
""")
        self.assertEqual(res["afterSix"], [{"seq": 6, "text": "Mind the water, friend.", "npc": "Vesna"}])
        self.assertEqual([r["seq"] for r in res["replays"]], [6, 5])
        self.assertEqual(res["replays"][1]["text"], "The bell tolls once over the chapel.")
        self.assertEqual([(r.get("seq"), r.get("ok")) for r in res["reports"]], [(6, True), (5, True)])

    def test_unknown_seq_does_not_replay(self):
        res = self.feed("""
const replays = [];
const voice = { enqueue() {}, reset() {}, stopReplay() {}, replaying: () => null,
                replay(b) { replays.push(b && b.seq); return true; } };
const feed = mount(El('div'), makeFeedModel(), { voice, onHostReplay });
feed.apply({ hello: { epoch: 'E1' } });
feed.apply({ replay_batch: [{ seq: 5, text: 'The bell tolls.' }] });
feed.apply({ host_replay: { seq: 99 } });
out({ replays, reports });
""")
        self.assertEqual(res["replays"], [])
        self.assertEqual(len(res["reports"]), 1, res)
        self.assertEqual(res["reports"][0].get("seq"), 99)
        self.assertIs(res["reports"][0].get("ok"), False)

    def test_tv_busy_with_live_voice_refuses(self):
        # The real voice: a live narration is speaking, so the replay is
        # refused (voice.js's rule) and the host is told the TV is busy.
        res = self.feed(f"""
let feed = null;
const playing = new Set();
const plays = [];
const voice = makeVoice({{
  fetchTts: (body) => new Promise((r) => setTimeout(() => r({{ ms: 15 * body.text.length, text: body.text }}), 10)),
  play(clip) {{ plays.push(clip.text); return new Promise((res) => {{ const fin = () => {{ playing.delete(fin); res(); }}; playing.add(fin); setTimeout(fin, clip.ms); }}); }},
  stop() {{ [...playing].forEach((f) => f()); }},
  type: (seg) => (feed ? feed.type(seg) : undefined),
  isUnlocked: () => true,
  onLocked() {{}},
  gateWait: {{ narration: 400, npc: 400 }},
}});
feed = mount(El('div'), makeFeedModel(), {{ voice, onHostReplay }});
feed.apply({{ hello: {{ epoch: 'E1' }} }});
feed.apply({{ replay_batch: [{{ seq: 5, text: 'The bell tolls once over the chapel.' }}] }});
feed.apply({{ seq: 8, text: {json.dumps(NARR3)} }});         // live
const t0 = Date.now();
while (!plays.length && Date.now() - t0 < 3000) await sleep(5);
feed.apply({{ host_replay: {{ seq: 5 }} }});
const busy = reports.slice();
await voice.idle();
await sleep(50);
feed.apply({{ host_replay: {{ seq: 5 }} }});
await sleep(100);
out({{ busy, reports, plays }});
""")
        self.assertEqual(len(res["busy"]), 1, res)
        self.assertEqual(res["busy"][0].get("seq"), 5)
        self.assertIs(res["busy"][0].get("ok"), False)
        self.assertEqual(res["busy"][0].get("message"), BUSY)
        # The replay block's text is the same as the live narration's first
        # sentence (S1), so "not in the first three plays" can never hold;
        # the first three plays being exactly the live sentences, in order,
        # is what shows the replay did not play over them.
        self.assertEqual(res["plays"][:3], [S1.strip(), S2.strip(), S3.strip()],
                         "the replay played over live narration")
        # Once the TV is quiet the same request plays.
        self.assertEqual(len(res["reports"]), 2, res)
        self.assertIs(res["reports"][1].get("ok"), True, res["reports"])


# ─── tv.js wiring ────────────────────────────────────────────────────────────

class TestTvWiring(unittest.TestCase):

    def test_tv_js_pauses_and_resumes_the_voice(self):
        src = TV_JS.read_text(encoding="utf-8")
        self.assertTrue("narration_paused" in src, "tv.js does not handle narration_paused")
        self.assertRegex(src, r"voice\.pause\(\s*\)", "tv.js never calls voice.pause()")
        self.assertRegex(src, r"voice\.resume\(\s*\)", "tv.js never calls voice.resume()")

    def test_tv_js_wires_host_replay_reports(self):
        src = TV_JS.read_text(encoding="utf-8")
        self.assertTrue(re.search(r"onHostReplay\s*[:(]", src),
                        "tv.js does not pass onHostReplay to feed.mount")


if __name__ == "__main__":
    unittest.main()
