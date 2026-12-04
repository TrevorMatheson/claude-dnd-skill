"""S10: narrator voice picker with a preview (AC16 picker + preview, D31).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S10. AC16's "the chosen
voice narrates the session" is S14; "Browser: the play button plays" is a
verify-mode browser check, not a unit test.

PROPOSED INTERFACE (the builder follows it)
===========================================

--- talecast_web/game.py (the only place the site touches game code) -------------

    kokoro_voices() -> dict          tts.KOKORO_VOICES (id -> label), in its
                                     order. Single Kokoro voices only: no
                                     blends, no Gemini (NPC) voices.
    DEFAULT_NARRATOR                 tts.DEFAULT_NARRATOR ("bm_lewis").
    kokoro_synthesize(text, voice)   calls tts.kokoro_synthesize(text, voice)
                                     and returns its raw L16 PCM (24 kHz,
                                     16-bit, mono). Raises tts.TtsError when
                                     Kokoro is down. The routes call it as
                                     game.kokoro_synthesize(...) at request
                                     time (module attribute lookup), so tests
                                     replace it with monkeypatch.
    PREVIEW_LINE                     the preview line from
                                     skills/dnd/display/static/layout/voices.js
                                     (const PREVIEW_LINE = '...'), the same
                                     words the TV's own picker previews.

--- routes (S10; the plan puts them in campaigns/routes.py) ------------------

Sign-in required: signed out, GET gives 302 to /signin (or 401), and
Kokoro is never called.

    GET /voices
        200 JSON {"default": "bm_lewis",
                  "voices": [{"id": str, "label": str}, ...]}
        One entry per tts.KOKORO_VOICES item, same order, label from it.
    GET /voices/<id>/preview
        <id> not a key of KOKORO_VOICES (unknown, a Gemini name, a blend
        "a+b") -> 404, Kokoro not called.
        Kokoro up -> 200, Content-Type audio/wav (audio/x-wav accepted),
        body = a 44-byte PCM WAV header (RIFF, WAVE, fmt chunk size 16,
        format 1, 1 channel, 24000 Hz, byte rate 48000, block align 2,
        16 bits, "data" + length) followed by exactly the PCM bytes.
        The WAV is cached: a second request for the same voice does not
        call kokoro_synthesize again.
        Kokoro down (kokoro_synthesize raises tts.TtsError) -> 503 whose
        body contains "Start the game (start_talecast.py) to hear voices".
        A 503 is never cached: once Kokoro is up, the same voice plays.

--- static ------------------------------------------------------------------

    web/static/site/settings.js fetches /voices/<id>/preview for the play
    button (browser check plays it in verify mode).

Run from the worktree root:
    python -m pytest web/tests/test_voice_picker.py -q
"""
import itertools
import re
import struct

import pytest

from conftest import REPO_ROOT, WEB_DIR, signup

PASSWORD = "correct horse battery staple"
VOICES_JS = REPO_ROOT / "skills" / "dnd" / "display" / "static" / "layout" / "voices.js"
SETTINGS_JS = WEB_DIR / "static" / "site" / "settings.js"
DOWN_TEXT = "Start the game (start_talecast.py) to hear voices"

_n = itertools.count()


def _tts():
    from talecast_web import game  # noqa: F401  (puts skills/dnd/display on sys.path)
    import tts
    return tts


def _preview_line():
    m = re.search(r"const PREVIEW_LINE = '([^']+)';", VOICES_JS.read_text(encoding="utf-8"))
    assert m, "voices.js has no PREVIEW_LINE"
    return m.group(1)


class FakeKokoro:
    """Stands in for game.kokoro_synthesize; records every call."""

    def __init__(self, pcm=None, down=False):
        self.pcm = pcm if pcm is not None else bytes(range(256)) * 9 + b"\x01\x02"
        self.down = down
        self.calls = []

    def __call__(self, text, voice=None, *a, **kw):
        if voice is None:
            voice = kw.get("voice")
        self.calls.append((text, voice))
        if self.down:
            raise _tts().TtsError("kokoro unavailable: connection refused")
        return self.pcm


@pytest.fixture
def signed_in(app):
    client = app.test_client()
    resp = signup(client, f"voices{next(_n)}@example.com", PASSWORD)
    assert resp.status_code in (302, 303), f"sign-up gave {resp.status_code}"
    return app, client


@pytest.fixture
def kokoro(monkeypatch):
    from talecast_web import game
    fake = FakeKokoro()
    monkeypatch.setattr(game, "kokoro_synthesize", fake, raising=False)
    return fake


def _voice_ids():
    return list(_tts().KOKORO_VOICES)


def _parse_wav(body):
    assert len(body) >= 44, f"a WAV is at least 44 bytes, got {len(body)}"
    riff, size, wave = struct.unpack("<4sI4s", body[:12])
    fmt, fmt_size, audio_fmt, channels, rate, byte_rate, align, bits = struct.unpack(
        "<4sIHHIIHH", body[12:36])
    data, data_len = struct.unpack("<4sI", body[36:44])
    return dict(riff=riff, size=size, wave=wave, fmt=fmt, fmt_size=fmt_size,
                audio_fmt=audio_fmt, channels=channels, rate=rate, byte_rate=byte_rate,
                align=align, bits=bits, data=data, data_len=data_len, pcm=body[44:])


# ── game.py wrappers ─────────────────────────────────────────────────────────

def test_game_exposes_the_kokoro_voices_and_default():
    from talecast_web import game
    tts = _tts()
    assert callable(getattr(game, "kokoro_voices", None)), "game.kokoro_voices() is missing"
    assert dict(game.kokoro_voices()) == dict(tts.KOKORO_VOICES)
    assert list(game.kokoro_voices()) == list(tts.KOKORO_VOICES), "keep KOKORO_VOICES' order"
    assert getattr(game, "DEFAULT_NARRATOR", None) == "bm_lewis"


def test_game_kokoro_synthesize_wraps_tts(monkeypatch):
    from talecast_web import game
    tts = _tts()
    assert callable(getattr(game, "kokoro_synthesize", None)), \
        "game.kokoro_synthesize(text, voice) is missing"
    seen = []

    def fake(text, voice="bm_lewis", *a, **kw):
        seen.append((text, voice))
        return b"\x00\x01"

    monkeypatch.setattr(tts, "kokoro_synthesize", fake)
    assert game.kokoro_synthesize("Hello there.", "bf_emma") == b"\x00\x01"
    assert seen == [("Hello there.", "bf_emma")]


def test_game_preview_line_is_the_tv_pickers_line():
    from talecast_web import game
    assert getattr(game, "PREVIEW_LINE", None) == _preview_line()


# ── GET /voices ──────────────────────────────────────────────────────────────

def test_voices_lists_every_kokoro_voice_with_bm_lewis_default(signed_in, kokoro):
    _, client = signed_in
    resp = client.get("/voices")
    assert resp.status_code == 200, f"GET /voices gave {resp.status_code}"
    body = resp.get_json()
    assert body["default"] == "bm_lewis"
    tts = _tts()
    assert [v["id"] for v in body["voices"]] == list(tts.KOKORO_VOICES)
    assert all(v["label"] == tts.KOKORO_VOICES[v["id"]] for v in body["voices"])
    assert "bm_lewis" in [v["id"] for v in body["voices"]]
    assert kokoro.calls == [], "listing voices must not synthesize anything"


def test_voices_offers_no_npc_or_blend_voices(signed_in, kokoro):
    _, client = signed_in
    ids = [v["id"] for v in client.get("/voices").get_json()["voices"]]
    tts = _tts()
    gemini = set(getattr(tts, "VALID_VOICES", ())) - set(tts.KOKORO_VOICES)
    assert not (set(ids) & gemini), "Gemini (NPC) voices are not offered (D31)"
    assert not any("+" in i for i in ids), "blends are not offered"


# ── GET /voices/<id>/preview ────────────────────────────────────────────────

def test_preview_is_a_valid_wav_of_the_pcm(signed_in, kokoro):
    _, client = signed_in
    resp = client.get("/voices/bm_george/preview")
    assert resp.status_code == 200, f"preview gave {resp.status_code}"
    assert resp.mimetype in ("audio/wav", "audio/x-wav", "audio/wave")
    w = _parse_wav(resp.get_data())
    pcm = kokoro.pcm
    assert w["riff"] == b"RIFF" and w["wave"] == b"WAVE"
    assert w["size"] == 36 + len(pcm), "RIFF size is 36 + data length"
    assert w["fmt"] == b"fmt " and w["fmt_size"] == 16 and w["audio_fmt"] == 1
    assert w["channels"] == 1, "mono"
    assert w["rate"] == 24000, "24 kHz"
    assert w["bits"] == 16 and w["align"] == 2 and w["byte_rate"] == 48000
    assert w["data"] == b"data" and w["data_len"] == len(pcm)
    assert w["pcm"] == pcm, "the body after the header is exactly the PCM"


def test_preview_reads_the_preview_line_in_that_voice(signed_in, kokoro):
    _, client = signed_in
    assert client.get("/voices/bf_lily/preview").status_code == 200
    assert kokoro.calls == [(_preview_line(), "bf_lily")]


def test_preview_is_cached(signed_in, kokoro):
    _, client = signed_in
    first = client.get("/voices/am_echo/preview")
    second = client.get("/voices/am_echo/preview")
    assert first.status_code == second.status_code == 200
    assert first.get_data() == second.get_data()
    assert len(kokoro.calls) == 1, f"the second preview re-synthesized: {kokoro.calls}"


def test_kokoro_down_is_a_503_with_the_start_the_game_text(signed_in, monkeypatch):
    from talecast_web import game
    fake = FakeKokoro(down=True)
    monkeypatch.setattr(game, "kokoro_synthesize", fake, raising=False)
    _, client = signed_in
    resp = client.get("/voices/af_kore/preview")
    assert resp.status_code == 503, f"Kokoro down gave {resp.status_code}"
    assert DOWN_TEXT in resp.get_data(as_text=True)
    assert fake.calls, "the preview never tried Kokoro"


def test_a_503_is_not_cached(signed_in, monkeypatch):
    from talecast_web import game
    _, client = signed_in
    monkeypatch.setattr(game, "kokoro_synthesize", FakeKokoro(down=True), raising=False)
    assert client.get("/voices/af_river/preview").status_code == 503
    up = FakeKokoro()
    monkeypatch.setattr(game, "kokoro_synthesize", up, raising=False)
    resp = client.get("/voices/af_river/preview")
    assert resp.status_code == 200, "once Kokoro is up the voice plays (no cached 503)"
    assert len(up.calls) == 1


@pytest.mark.parametrize("voice", ["nobody", "Charon", "am_onyx+am_adam", "BM_LEWIS", "..%2Fx"])
def test_unknown_voice_is_404_and_kokoro_not_called(signed_in, kokoro, voice):
    _, client = signed_in
    resp = client.get(f"/voices/{voice}/preview")
    assert resp.status_code == 404, f"{voice!r} gave {resp.status_code}"
    assert kokoro.calls == []


# ── sign-in ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/voices", "/voices/bm_lewis/preview"])
def test_signed_out_is_refused(app, kokoro, path):
    resp = app.test_client().get(path)
    assert resp.status_code in (302, 401), f"signed-out {path} gave {resp.status_code}"
    if resp.status_code == 302:
        assert "/signin" in resp.headers["Location"]
    assert kokoro.calls == []


# ── the page's play button (the browser check plays it) ─────────────────────

def test_settings_js_fetches_the_preview():
    assert SETTINGS_JS.is_file(), "web/static/site/settings.js is missing (S9)"
    js = SETTINGS_JS.read_text(encoding="utf-8")
    assert "/voices/" in js and "/preview" in js, \
        "settings.js doesn't fetch /voices/<id>/preview for the play button"
