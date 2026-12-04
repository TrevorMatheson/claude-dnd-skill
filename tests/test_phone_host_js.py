"""Web app plan step S17, the phone side: the Host tab and being removed.

AC21 — The Host tab appears only on the owner's /phone. Remove sends that
       phone back to the join page.
D38  — A Host tab on /phone that only the owner sees (a fourth tab).
D40  — Remove replaces the TV's Deny card for players who joined by code.

Contract this file assumes (plan Shape, "Phone"):

  static/phone/layout.js
    tabsFor(layout, stats, caps) -> array
        As today (['play', 'sheet'], plus 'map' when allowed), plus 'host'
        last when caps.host is true, in both layouts. Without caps.host
        (missing, false, or no caps at all) there is never a 'host' tab.

  static/phone/net.js
    start(app) wires the page's net layer (as today) and also subscribes to
    the stream with app.on(fn). On a payload
        {"seat_removed": {"seat": <id>, "join": "<site>/join/<CODE>"}}
    the page goes to "<join>?removed=1" (window.location.replace(url),
    .assign(url) or .href = url).
    A write answered 403 {"seat": "removed", "join": "<site>/join/<CODE>"}
    (the seat gate, S13) goes to the same "<join>?removed=1".

The real files run in node with a fake window (location, fetch, document).
Skipped when node is not installed.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PHONE = ROOT / "skills" / "dnd" / "display" / "static" / "phone"
LAYOUT_JS = PHONE / "layout.js"
NET_JS = PHONE / "net.js"
NODE = shutil.which("node")

JOIN = "http://192.168.1.10:5000/join/ABCD"

_LAYOUT_PRELUDE = """
globalThis.window = { PH: {} };
const L = require(%(layout)s);
const out = (v) => console.log(JSON.stringify(v));
const FIGHT = { turn_order: { order: ['Mira', 'Goblin'], current: 'Mira', round: 1 }, map: { cols: 10, rows: 8, tokens: [] } };
"""

# A fake window for net.js: navigation is recorded, fetch is scripted.
_NET_PRELUDE = r"""
const nav = [];
let href = 'http://192.168.1.10:5001/phone?char=Mira';
const script = [];
const calls = [];
globalThis.window = {
  PH: {},
  document: { getElementById: () => null },
  location: {
    get href() { return href; },
    set href(v) { href = String(v); nav.push(String(v)); },
    replace(v) { href = String(v); nav.push(String(v)); },
    assign(v) { href = String(v); nav.push(String(v)); },
    search: '?char=Mira',
  },
  fetch(url, opts) {
    calls.push(url);
    const next = script.length ? script.shift() : { status: 204, body: {} };
    return Promise.resolve({ status: next.status, ok: next.status >= 200 && next.status < 300,
                             text: () => Promise.resolve(JSON.stringify(next.body || {})) });
  },
};
globalThis.location = window.location;
globalThis.fetch = window.fetch;
const net = require(%(net)s);
const listeners = [];
const app = {
  me: 'Mira',
  headers: () => ({ 'Content-Type': 'application/json' }),
  on(fn) { listeners.push(fn); },
  stats: {},
};
const emit = (p) => listeners.forEach((fn) => fn(p));
const flush = () => new Promise((r) => setTimeout(r, 20));
const out = (v) => console.log(JSON.stringify(v));
"""


@unittest.skipUnless(NODE, "node is not installed")
class _NodeCase(unittest.TestCase):

    def run_js(self, script: str):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write("(async () => {\n" + script + "\n})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });\n")
            path = f.name
        try:
            r = subprocess.run([NODE, path], capture_output=True, text=True, encoding="utf-8", timeout=30)
        finally:
            pathlib.Path(path).unlink(missing_ok=True)
        if r.returncode != 0:
            self.fail("node failed:\n" + (r.stderr or r.stdout)[-1500:])
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        self.assertTrue(lines, "scenario printed nothing")
        return json.loads(lines[-1])


class TestHostTab(_NodeCase):

    def layout(self, body):
        return self.run_js(_LAYOUT_PRELUDE % {"layout": json.dumps(str(LAYOUT_JS))} + body)

    def test_host_caps_add_the_host_tab_last(self):
        res = self.layout("""
out({
  phone: L.tabsFor('phone', {}, { host: true }),
  desktop: L.tabsFor('desktop', {}, { host: true }),
  fight: L.tabsFor('phone', FIGHT, { check: true, board: true, host: true }),
});
""")
        self.assertEqual(res["phone"], ["play", "sheet", "host"])
        self.assertEqual(res["desktop"], ["play", "sheet", "host"])
        self.assertEqual(res["fight"], ["play", "sheet", "map", "host"])

    def test_no_host_tab_without_host_caps(self):
        res = self.layout("""
out([
  L.tabsFor('phone', {}, {}),
  L.tabsFor('phone', {}, { host: false }),
  L.tabsFor('desktop', {}, undefined),
  L.tabsFor('phone', FIGHT, { check: true, board: true }),
]);
""")
        for tabs in res:
            self.assertNotIn("host", tabs, res)
        self.assertEqual(res[3], ["play", "sheet", "map"])


class TestRemovedPhone(_NodeCase):

    def net(self, body):
        return self.run_js(_NET_PRELUDE % {"net": json.dumps(str(NET_JS))} + body)

    def test_seat_removed_goes_to_the_join_page(self):
        res = self.net(f"""
net.start(app);
const subscribed = listeners.length;
emit({{ seat_removed: {{ seat: 's-mira', join: {json.dumps(JOIN)} }} }});
await flush();
out({{ subscribed, nav }});
""")
        self.assertGreaterEqual(res["subscribed"], 1, "net.start(app) did not subscribe with app.on()")
        self.assertEqual(res["nav"], [JOIN + "?removed=1"])

    def test_other_payloads_do_not_navigate(self):
        res = self.net("""
net.start(app);
emit({ seats: [] });
emit({ text: 'The bell tolls.', seq: 4 });
emit({ room: { code: 'ABCD', join_url: 'http://x/join/ABCD' } });
await flush();
out({ nav });
""")
        self.assertEqual(res["nav"], [])

    def test_403_seat_removed_on_a_write_goes_to_the_join_page(self):
        res = self.net(f"""
net.start(app);
script.push({{ status: 403, body: {{ seat: 'removed', join: {json.dumps(JOIN)} }} }});
const r = await net.send('action', '/player-input/stage', {{ character: 'Mira', text: 'I wave' }}, 'I wave');
await flush();
out({{ status: r.status, nav, calls }});
""")
        self.assertEqual(res["calls"], ["/player-input/stage"])
        self.assertEqual(res["status"], 403)
        self.assertEqual(res["nav"], [JOIN + "?removed=1"])


if __name__ == "__main__":
    unittest.main()
