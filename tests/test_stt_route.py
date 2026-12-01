"""Pass the mic S3: /stt frees the mic on arrival and answers with confidence and fallback (AC3, AC7, D4, D9, D10).

When the player lets go, the clip arrives and the mic is free at once: the TV
returns to full volume and the next player is not kept waiting on Whisper
(D6). The answer says whether the text can auto-send (AC3) or why to type
instead (AC7):

  200 {text, confident, fallback: "", message}         success
  200 {text, confident: false, fallback: "slow", message}  budget ran out;
       message contains "type it" ("Couldn't hear that — type it instead")
  503 {error, fallback: "off", message}               speech-to-text off
  422 {error, fallback: "failed", message}            the clip failed

Interface the builder must match:
  The route calls _stt.transcribe_full(audio, hints, budget=<seconds>) with
  budget equal to _stt.BUDGET_S (8.0). A stand-in _stt without
  transcribe_full falls back to transcribe() with confident = bool(text).
  _stt_said records any non-empty text, partial included (D9).

No model is loaded: the real stt module gets a stub model, or _stt is replaced
with a SimpleNamespace stand-in.
"""
import importlib.util
import io
import os
import pathlib
import sys
import time
import types
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
sys.path.insert(0, str(DISPLAY))


def _import_app():
    spec = importlib.util.spec_from_file_location("dnd_display_app_stt_route", str(DISPLAY / "dnd-display-app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Seg:
    def __init__(self, text, start=0.0):
        self.text, self.start = text, start


class _SpyModel:
    """Records what the mic looked like at the moment Whisper was asked."""

    def __init__(self, app, sent, segs=None, exc=None):
        self.app, self.sent, self.segs, self.exc = app, sent, segs, exc
        self.holder_at_call = None
        self.broadcast_free_before = None

    def transcribe(self, samples, **kw):
        self.holder_at_call = self.app._mic_payload()["holder"]
        self.broadcast_free_before = any(
            isinstance(p, dict) and "mic" in p and p.get("mic").get("holder") == "" for p in self.sent)
        if self.exc:
            raise self.exc
        return iter(self.segs or [_Seg(" I swing my axe"), _Seg(" at the goblin.", 1.0)]), None


class SttRouteTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = _import_app()
        cls.app._token_ok = lambda: True
        cls.client = cls.app.app.test_client()

    def setUp(self):
        a = self.app
        a._rate_buckets.clear()
        a._mic.update(holder="", device="", since=0.0)
        for k, v in (("talking", False), ("queue", []), ("offered", 0.0)):
            if k in a._mic:
                a._mic[k] = v
        a._stt_said.clear()
        a._current_stats = {"players": [{"name": "Havoc"}, {"name": "Anony"}]}
        self.sent = []
        self._p = [mock.patch.object(a, "_broadcast", side_effect=self.sent.append),
                   mock.patch.object(a, "_device_ok", return_value="approved"),
                   mock.patch.object(a._stt, "_decode", return_value=[0.0] * 16000 * 3),
                   # a slow-model switch must never load a real model from a test
                   mock.patch.dict(os.environ, {"DND_STT_MODEL": "small.en"}),
                   mock.patch.dict(sys.modules, {"faster_whisper": None})]
        for p in self._p:
            p.start()
        a._stt._state.update(on=True, reason="")

    def tearDown(self):
        for p in self._p:
            p.stop()
        self.app._stt._model = None
        self.app._stt._state.update(on=False, reason="speech-to-text is loading…")

    def hold(self, who="Havoc"):
        self.app._mic.update(holder=who, device="", since=time.time())
        if "talking" in self.app._mic:
            self.app._mic["talking"] = True

    def upload(self, who="Havoc"):
        return self.client.post("/stt", data={"character": who, "audio": (io.BytesIO(b"\x1a\x45\xdf\xa3fake"), "clip.webm")},
                                content_type="multipart/form-data")

    # ── D6: free on arrival ─────────────────────────────────────────────

    def test_the_mic_is_free_before_whisper_runs(self):
        spy = _SpyModel(self.app, self.sent)
        self.app._stt._model = spy
        self.hold()
        r = self.upload()
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:300])
        self.assertEqual(spy.holder_at_call, "", "the mic was still held while transcribing")
        self.assertTrue(spy.broadcast_free_before, "the screens were not told before transcribing")

    # ── AC3: confidence in the answer ───────────────────────────────────

    def test_a_clear_clip_is_confident(self):
        self.app._stt._model = _SpyModel(self.app, self.sent)
        self.hold()
        body = self.upload().get_json()
        self.assertEqual(body.get("text"), "I swing my axe at the goblin.")
        self.assertIs(body.get("confident"), True)
        self.assertEqual(body.get("fallback"), "")
        self.assertIn("message", body)

    def test_a_filler_clip_is_not_confident(self):
        self.app._stt._model = _SpyModel(self.app, self.sent, segs=[_Seg(" Thank you.")])
        self.hold()
        r = self.upload()
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertIs(body.get("confident"), False)
        self.assertEqual(body.get("fallback"), "")

    def test_the_budget_passed_is_eight_seconds(self):
        seen = {}

        def full(audio, hints=None, budget=None):
            seen["budget"] = budget
            return {"text": "I hide", "confident": True, "timed_out": False, "seconds": 1.0, "audio_seconds": 2.0}
        stand_in = self._stand_in(transcribe_full=full)
        self.hold()
        with mock.patch.object(self.app, "_stt", stand_in):
            r = self.upload()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(seen.get("budget"), 8.0)

    # ── AC7 / D10: slow, off, failed ────────────────────────────────────

    def _stand_in(self, **kw):
        base = dict(MAX_CLIP_BYTES=8 * 1024 * 1024, BUDGET_S=8.0,
                    state=lambda: {"on": True, "reason": ""}, load=lambda: None,
                    transcribe=lambda audio, hints=None: "unused")
        base.update(kw)
        return types.SimpleNamespace(**base)

    def _slow(self):
        return self._stand_in(transcribe_full=lambda audio, hints=None, budget=None: {
            "text": "I draw my sword", "confident": False, "timed_out": True,
            "seconds": 8.0, "audio_seconds": 5.0})

    def test_a_slow_clip_answers_with_the_partial_text(self):
        self.hold()
        with mock.patch.object(self.app, "_stt", self._slow()):
            r = self.upload()
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body.get("text"), "I draw my sword")
        self.assertIs(body.get("confident"), False)
        self.assertEqual(body.get("fallback"), "slow")
        self.assertIn("type it", body.get("message").lower())
        self.assertEqual(self.app._mic_payload()["holder"], "")

    def test_partial_text_is_remembered_so_it_is_not_read_back(self):
        self.hold()
        with mock.patch.object(self.app, "_stt", self._slow()):
            self.upload()
        said = self.app._stt_said.get("havoc")
        self.assertIsNotNone(said)
        self.assertEqual(said[0], "I draw my sword")

    def test_off_answers_503_with_fallback_off(self):
        self.app._stt._model = None
        self.app._stt._state.update(on=False, reason="speech-to-text isn't installed (pip install faster-whisper)")
        self.hold()
        r = self.upload()
        self.assertEqual(r.status_code, 503)
        body = r.get_json()
        self.assertEqual(body.get("fallback"), "off")
        self.assertTrue(body.get("error"))
        self.assertTrue(body.get("message"))
        self.assertEqual(self.app._mic_payload()["holder"], "")

    def test_a_failed_clip_answers_422_and_frees_the_mic(self):
        self.app._stt._model = _SpyModel(self.app, self.sent, exc=ValueError("bad audio"))
        self.hold()
        r = self.upload()
        self.assertEqual(r.status_code, 422)
        body = r.get_json()
        self.assertEqual(body.get("fallback"), "failed")
        self.assertTrue(body.get("error"))
        self.assertTrue(body.get("message"))
        self.assertEqual(self.app._mic_payload()["holder"], "")

    # ── a stand-in with only transcribe() (tests/test_pc_voices.py) ─────

    def test_a_stand_in_without_transcribe_full_still_works(self):
        stand_in = self._stand_in(transcribe=lambda audio, hints=None: "I open the door")
        self.hold()
        with mock.patch.object(self.app, "_stt", stand_in):
            r = self.upload()
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body.get("text"), "I open the door")
        self.assertIs(body.get("confident"), True)
        self.assertEqual(body.get("fallback"), "")

    def test_a_stand_in_with_empty_text_is_not_confident(self):
        stand_in = self._stand_in(transcribe=lambda audio, hints=None: "")
        self.hold()
        with mock.patch.object(self.app, "_stt", stand_in):
            body = self.upload().get_json()
        self.assertIs(body.get("confident"), False)

    def test_only_the_holder_can_upload(self):
        self.app._stt._model = _SpyModel(self.app, self.sent)
        self.hold("Havoc")
        self.assertEqual(self.upload("Anony").status_code, 409)
        self.assertEqual(self.app._mic_payload()["holder"], "Havoc")


if __name__ == "__main__":
    unittest.main()
