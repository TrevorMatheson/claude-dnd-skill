"""The room code card on the TV (web-app plan S15; AC11 "code on the TV", D22).

During a code session the game server broadcasts `{"room": {"code", "join_url"}}`
on /stream (S13), `{"room": null}` when the session ends, and
`{"session_ended": true}`. The TV shows a corner card: the code large, a QR
code of the join URL and the short join URL. The card hides on `room: null`
or `session_ended`, and sits above #tv-devices without moving any panel.

Interface the builder must match.

static/tv/room.js attaches as window.TV.room like the other TV modules and
ends with `if (typeof module !== 'undefined') module.exports = api`:

  roomView(room) -> {show, code, url, href}
      room = the server's `room` payload {code, join_url}, or null/undefined.
      show  true only when room.code is non-empty
      code  room.code ('' when hidden)
      url   the short join URL: join_url without its "http://" or "https://"
            and without a trailing "/" ('' when hidden),
            e.g. "talecast.example/join/BKTV"
      href  the full join_url, which the QR encodes ('' when hidden)
  makeRoomModel() -> {apply(p), view()}
      apply(p) takes any /stream payload:
        'room' in p      -> the card follows p.room (null hides)
        p.session_ended  -> hides
        anything else    -> no change
      view() -> roomView of the current room (hidden at the start).
  qrMatrix(text) -> boolean[][]   square, true = dark module. Uses the vendored
      QR module through the global `qrcode` (window.qrcode in the page).
  mount(el) -> {apply(p)} draws the card into #tv-room and sets el.hidden.

static/vendor/qrcode.js is the MIT "qrcode-generator" (Kazuhiko Arase), licence
header kept. Its call, as used here:
      const qr = qrcode(0, 'M');   // 0 = pick the smallest version that fits
      qr.addData(text); qr.make();
      qr.getModuleCount() -> n;  qr.isDark(row, col) -> bool
  In node `require()` returns the `qrcode` function; in the page it is the
  global `qrcode`.

tv.html has <div id="tv-room" ...> outside #tv-layer, before #tv-devices, and
loads /static/vendor/qrcode.js, then /static/tv/room.js, both before
/static/tv/tv.js. tv.js mounts `TV.room.mount(document.getElementById('tv-room'))`
and passes every payload to it (`.apply(p)`). tv.css positions the card
absolutely, so no panel moves.

The 1920x1080 screenshot with no layout shift is a browser check for verify.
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
ROOM_JS = DISPLAY / "static" / "tv" / "room.js"
QR_JS = DISPLAY / "static" / "vendor" / "qrcode.js"
TV_JS = DISPLAY / "static" / "tv" / "tv.js"
TV_CSS = DISPLAY / "static" / "tv" / "tv.css"
TV_HTML = DISPLAY / "templates" / "tv.html"
NODE = shutil.which("node")

URL = "https://talecast.example/join/BKTV"
ROOM = {"code": "BKTV", "join_url": URL}
HIDDEN = {"show": False, "code": "", "url": "", "href": ""}


@unittest.skipIf(NODE is None, "node not installed")
class _RoomNode(unittest.TestCase):

    def run_js(self, body, need_room=True):
        if need_room:
            self.assertTrue(ROOM_JS.exists(), "not built yet: static/tv/room.js")
        self.assertTrue(QR_JS.exists(), "not built yet: static/vendor/qrcode.js")
        js = ("globalThis.window = globalThis.window || { TV: {} };\n"
              f"const qrcode = require({json.dumps(str(QR_JS))});\n"
              "globalThis.qrcode = qrcode; window.qrcode = qrcode;\n"
              + (f"const R = require({json.dumps(str(ROOM_JS))});\n" if need_room else "")
              + body)
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def call(self, fn, *args):
        return self.run_js(
            f"if (typeof R[{json.dumps(fn)}] !== 'function') throw new Error('room.js does not export {fn}()');\n"
            f"const a = {json.dumps(list(args))};\n"
            # JSON has no undefined: the sentinel "__undef__" stands for it.
            f"console.log(JSON.stringify(R[{json.dumps(fn)}](...a.map((x) => x === '__undef__' ? undefined : x))));")

    def model_after(self, *payloads):
        """view() of a fresh makeRoomModel() after applying the payloads in order."""
        return self.run_js(
            "if (typeof R.makeRoomModel !== 'function') throw new Error('room.js does not export makeRoomModel()');\n"
            "const m = R.makeRoomModel();\n"
            f"for (const p of {json.dumps(list(payloads))}) m.apply(p);\n"
            "console.log(JSON.stringify(m.view()));")


# ── roomView ──────────────────────────────────────────────────────────────

class RoomView(_RoomNode):

    def test_shows_code_and_short_url(self):
        self.assertEqual(self.call("roomView", ROOM),
                         {"show": True, "code": "BKTV", "url": "talecast.example/join/BKTV", "href": URL})

    def test_short_url_drops_http_and_trailing_slash(self):
        v = self.call("roomView", {"code": "QZRT", "join_url": "http://192.168.1.20:8000/join/QZRT/"})
        self.assertEqual(v["url"], "192.168.1.20:8000/join/QZRT")
        self.assertEqual(v["href"], "http://192.168.1.20:8000/join/QZRT/")

    def test_null_hides(self):
        for r in (None, "__undef__", {}, {"code": "", "join_url": ""}):
            self.assertEqual(self.call("roomView", r), HIDDEN, r)

    def test_attaches_to_window_tv_and_has_mount(self):
        r = self.run_js("console.log(JSON.stringify({ tv: !!(window.TV && window.TV.room"
                        " && typeof window.TV.room.roomView === 'function'), mount: typeof R.mount }));")
        self.assertTrue(r["tv"], "room.js must attach as window.TV.room")
        self.assertEqual(r["mount"], "function")


# ── makeRoomModel: room, room: null, session_ended ────────────────────────

class RoomModel(_RoomNode):

    def test_hidden_at_start(self):
        self.assertEqual(self.model_after(), HIDDEN)

    def test_room_payload_shows(self):
        v = self.model_after({"room": ROOM})
        self.assertTrue(v["show"])
        self.assertEqual(v["code"], "BKTV")
        self.assertEqual(v["url"], "talecast.example/join/BKTV")

    def test_room_null_hides(self):
        self.assertEqual(self.model_after({"room": ROOM}, {"room": None}), HIDDEN)

    def test_session_ended_hides(self):
        self.assertEqual(self.model_after({"room": ROOM}, {"session_ended": True}), HIDDEN)

    def test_other_payloads_leave_it(self):
        v = self.model_after({"room": ROOM}, {"text": "The door creaks.", "seq": 4},
                             {"hello": True}, {"seats": []}, {"session_ended": False})
        self.assertTrue(v["show"])
        self.assertEqual(v["code"], "BKTV")

    def test_new_session_replaces_the_code(self):
        v = self.model_after({"room": ROOM}, {"session_ended": True},
                             {"room": {"code": "QZRT", "join_url": "https://talecast.example/join/QZRT"}})
        self.assertEqual(v["code"], "QZRT")
        self.assertEqual(v["url"], "talecast.example/join/QZRT")


# ── The QR module ─────────────────────────────────────────────────────────

def _check_matrix(test, m):
    n = len(m)
    test.assertGreaterEqual(n, 21, "a QR code is at least 21 modules")
    test.assertEqual((n - 17) % 4, 0, f"{n} is not a QR size (21 + 4k)")
    test.assertTrue(all(len(row) == n for row in m), "the matrix is not square")
    flat = [c for row in m for c in row]
    test.assertTrue(all(isinstance(c, bool) for c in flat), "modules must be booleans")
    test.assertTrue(any(flat) and not all(flat))
    # Top-left finder pattern: a dark 7x7 ring, a light ring, a dark 3x3 centre.
    for i in range(7):
        for edge in (m[0][i], m[6][i], m[i][0], m[i][6]):
            test.assertTrue(edge, "no finder pattern in the top-left corner")
    for i in range(1, 6):
        test.assertFalse(m[1][i] or m[5][i] or m[i][1] or m[i][5], "finder pattern has no light ring")
    test.assertTrue(all(m[r][c] for r in range(2, 5) for c in range(2, 5)))


class QrModule(_RoomNode):

    def test_vendor_module_keeps_the_mit_licence(self):
        self.assertTrue(QR_JS.exists(), "not built yet: static/vendor/qrcode.js")
        head = QR_JS.read_text(encoding="utf-8")[:3000]
        self.assertRegex(head, r"MIT")

    def test_vendor_module_makes_a_matrix_for_the_url(self):
        m = self.run_js(
            "if (typeof qrcode !== 'function') throw new Error('qrcode.js must export the qrcode() function');\n"
            "const qr = qrcode(0, 'M');\n"
            f"qr.addData({json.dumps(URL)}); qr.make();\n"
            "const n = qr.getModuleCount(), m = [];\n"
            "for (let r = 0; r < n; r++) { const row = []; for (let c = 0; c < n; c++) row.push(!!qr.isDark(r, c)); m.push(row); }\n"
            "console.log(JSON.stringify(m));", need_room=False)
        _check_matrix(self, m)

    def test_room_qr_matrix_for_the_url(self):
        m = self.call("qrMatrix", URL)
        _check_matrix(self, m)

    def test_qr_matrix_depends_on_the_text(self):
        r = self.run_js(
            "if (typeof R.qrMatrix !== 'function') throw new Error('room.js does not export qrMatrix()');\n"
            f"const a = R.qrMatrix({json.dumps(URL)}), b = R.qrMatrix({json.dumps(URL)});\n"
            "const c = R.qrMatrix('https://talecast.example/join/QZRT');\n"
            "console.log(JSON.stringify({ same: JSON.stringify(a) === JSON.stringify(b),"
            " differ: JSON.stringify(a) !== JSON.stringify(c) }));")
        self.assertTrue(r["same"], "the same URL must give the same matrix")
        self.assertTrue(r["differ"], "a different URL must give a different matrix")


# ── Page wiring and placement (source checks) ─────────────────────────────

# The panels of #tv-layer as they are before S15; the card must not change them.
LAYER_IDS = ["tv-side-l", "scene-indicator", "tv-turnbar", "tv-map", "tv-party",
             "tv-feed", "tv-inputbar", "tv-side-r"]


def _layer_block(html):
    """The source of <div id="tv-layer" ...> up to its closing </div>."""
    start = html.index('id="tv-layer"')
    start = html.rindex("<div", 0, start)
    depth, i = 0, start
    for m in re.finditer(r"<(/?)div\b[^>]*>", html[start:]):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return html[start:start + m.end()]
    raise AssertionError("#tv-layer is not closed")


class TvPageWiring(unittest.TestCase):

    def assertRegex(self, text, pattern, msg=None):   # don't dump the whole file on a miss
        self.assertTrue(re.search(pattern, text), msg or f"no match for {pattern!r}")

    def html(self):
        return TV_HTML.read_text(encoding="utf-8")

    def test_tv_html_has_the_card(self):
        self.assertRegex(self.html(), r'id="tv-room"', "tv.html has no #tv-room card")

    def test_card_sits_before_devices_outside_the_layer(self):
        html = self.html()
        self.assertTrue('id="tv-room"' in html, "tv.html has no #tv-room card")
        self.assertLess(html.index('id="tv-room"'), html.index('id="tv-devices"'),
                        "#tv-room must come before #tv-devices")
        self.assertNotIn('id="tv-room"', _layer_block(html),
                         "#tv-room must not sit inside #tv-layer (it would move the panels)")

    def test_no_panel_moves(self):
        ids = re.findall(r'\bid="([^"]+)"', _layer_block(self.html()))
        self.assertEqual(ids[0], "tv-layer")
        self.assertEqual(ids[1:], LAYER_IDS, "the panels inside #tv-layer changed")

    def test_card_starts_hidden(self):
        tag = re.search(r'<[^>]*\bid="tv-room"[^>]*>', self.html())
        self.assertIsNotNone(tag, "tv.html has no #tv-room card")
        self.assertRegex(tag.group(0), r"\shidden\b", "#tv-room must start hidden")

    def test_qr_then_room_load_before_tv_js(self):
        srcs = re.findall(r'<script[^>]+src="([^"]+)"', self.html())
        self.assertIn("/static/vendor/qrcode.js", srcs)
        self.assertIn("/static/tv/room.js", srcs)
        self.assertLess(srcs.index("/static/vendor/qrcode.js"), srcs.index("/static/tv/room.js"))
        self.assertLess(srcs.index("/static/tv/room.js"), srcs.index("/static/tv/tv.js"))

    def test_tv_js_mounts_the_card(self):
        self.assertRegex(TV_JS.read_text(encoding="utf-8"),
                         r"TV\.room\.mount\(\s*document\.getElementById\(\s*['\"]tv-room['\"]\s*\)",
                         "tv.js does not mount TV.room on #tv-room")

    def test_tv_js_passes_payloads_to_the_card(self):
        src = TV_JS.read_text(encoding="utf-8")
        m = re.search(r"(?:const|let|var)\s+(\w+)\s*=\s*TV\.room\.mount\(", src)
        self.assertIsNotNone(m, "tv.js does not keep the mounted room card")
        self.assertRegex(src, rf"\b{re.escape(m.group(1))}\.apply\(\s*p\s*\)",
                         "tv.js does not pass payloads to the room card")

    def test_tv_css_positions_the_card_absolutely(self):
        css = TV_CSS.read_text(encoding="utf-8")
        rules = re.findall(r"([^{}]*(?:#tv-room|\.room-card|\.tv-room)[^{}]*)\{([^}]*)\}", css)
        self.assertTrue(rules, "tv.css has no rule for the room card (#tv-room, .tv-room or .room-card)")
        self.assertTrue(any(re.search(r"position\s*:\s*(absolute|fixed)", body) for _, body in rules),
                        "the room card must be positioned absolutely so no panel moves")


# ── the short URL never breaks inside the code (Phase 4 verify N2) ───────────

class UrlParts(_RoomNode):
    """urlParts(url) -> {base, code}: the URL up to and including its last "/",
    and the code after it. mount() draws the code in its own nowrap span after
    a <wbr>, so the line can only break before the code."""

    def test_splits_before_the_code(self):
        self.assertEqual(self.call("urlParts", "192.168.88.12:5532/join/JQCW"),
                         {"base": "192.168.88.12:5532/join/", "code": "JQCW"})

    def test_no_slash_is_all_code(self):
        self.assertEqual(self.call("urlParts", "JQCW"), {"base": "", "code": "JQCW"})

    def test_empty(self):
        self.assertEqual(self.call("urlParts", ""), {"base": "", "code": ""})


class UrlWrapStatic(unittest.TestCase):

    def test_mount_draws_the_code_in_its_own_span_after_a_wbr(self):
        src = ROOM_JS.read_text(encoding="utf-8")
        self.assertIn("room-url-code", src)
        self.assertIn("createElement('wbr')", src)

    def test_css_keeps_the_code_on_one_line(self):
        css = TV_CSS.read_text(encoding="utf-8")
        m = re.search(r"\.room-url-code\s*\{([^}]*)\}", css)
        self.assertIsNotNone(m, "tv.css has no .room-url-code rule")
        self.assertRegex(m.group(1), r"white-space\s*:\s*nowrap")


# ── the "Paused" badge keeps clear of the place title (Phase 5 verify N3) ────

class PausedBadgePlace(unittest.TestCase):
    """At 1920x1080 the badge sat top centre, on "— The Inn —". It now sits
    bottom right, just above the room card when the card is up (the card is
    the QR's height, 11.7rem, from 1.5rem off the bottom)."""

    def rule(self, selector_re):
        css = re.sub(r"/\*.*?\*/", "", TV_CSS.read_text(encoding="utf-8"), flags=re.S)
        hits = [body for sel, body in re.findall(r"([^{}]*)\{([^}]*)\}", css)
                if re.search(selector_re, sel)]
        return hits

    def test_badge_is_not_at_the_top(self):
        bodies = self.rule(r"^\s*\.tv-paused\s*$")
        self.assertTrue(bodies, "tv.css has no .tv-paused rule")
        body = " ".join(bodies)
        self.assertNotRegex(body, r"(^|[;\s])top\s*:", "the badge is still anchored to the top")
        self.assertRegex(body, r"bottom\s*:")
        self.assertRegex(body, r"right\s*:")

    def test_badge_moves_above_the_room_card(self):
        bodies = self.rule(r"#tv-room:not\(\[hidden\]\)\s*~\s*(#tv-paused|\.tv-paused)")
        self.assertTrue(bodies, "no rule lifts the badge above a showing room card")
        m = re.search(r"bottom\s*:\s*([\d.]+)rem", " ".join(bodies))
        self.assertIsNotNone(m)
        self.assertGreaterEqual(float(m.group(1)), 1.5 + 11.7, "the badge would overlap the room card")

    def test_badge_follows_the_room_card_in_the_page(self):
        html = TV_HTML.read_text(encoding="utf-8")
        self.assertLess(html.index('id="tv-room"'), html.index('id="tv-paused"'),
                        "the ~ selector needs #tv-paused after #tv-room")


if __name__ == "__main__":
    unittest.main()
