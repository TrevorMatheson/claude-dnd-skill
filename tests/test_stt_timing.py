"""Pass the mic S5: the AC9 timing script, skills/dnd/display/stt_timing.py.

AC9 ("a typical 5-second sentence comes back in about 2 s on the user's PC")
can only be measured on the game PC, so the user runs `python stt_timing.py`
there. These tests check the script itself with a fake stt: it transcribes 3
times, prints each time and a pass/fail line against the 2 s target, stays on
this PC, and says plainly (exit 0) when faster-whisper or Kokoro is missing.

Interface the builder must match:
  stt_timing.main(argv: list[str]) -> int   (exit code; `if __name__ ==
      "__main__": sys.exit(main(sys.argv[1:]))`; nothing runs at import)
  stt_timing.stt                            the stt module it uses, as a
      module-level name, so a test can replace it
  stt_timing.pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes
      wraps 16-bit mono PCM (Kokoro's output) as a WAV, stdlib `wave`
  --clip PATH   transcribe that file instead of a Kokoro sentence
  The script uses the server's rule: stt.pick_device(DND_STT_DEVICE, Kokoro
  provider), then stt.load(device=...), then stt.transcribe_full (or
  stt.transcribe) 3 times.

Kokoro and the display are unreachable here: DND_KOKORO_URL and
DND_DISPLAY_URL point at the discard port, and the data root is the sandbox
from tests/__init__.py, so Kokoro is "not installed".
"""
import contextlib
import importlib.util
import io
import math
import os
import pathlib
import re
import struct
import sys
import tempfile
import threading
import unittest
import wave
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
SCRIPT = DISPLAY / "stt_timing.py"
sys.path.insert(0, str(DISPLAY))


def _load_script():
    if not SCRIPT.exists():
        raise AssertionError("skills/dnd/display/stt_timing.py does not exist yet")
    spec = importlib.util.spec_from_file_location("stt_timing_under_test", str(SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeStt:
    """Stands in for stt.py: instant, records what the script asked for."""

    BUDGET_S = 8.0
    MAX_SECONDS = 60
    MAX_CLIP_BYTES = 8 * 1024 * 1024
    DEFAULT_MODEL = "small.en"
    SAMPLE_RATE = 16000

    def __init__(self, on=True, reason=""):
        self._on, self._reason = on, reason
        self.loaded_with = []
        self.clips = []

    def model_name(self):
        return "small.en"

    def state(self):
        return {"on": self._on, "reason": self._reason}

    def load(self, device=None):
        self.loaded_with.append(device)
        return self.state()

    def pick_device(self, env, provider):
        return "cpu"

    def transcribe_full(self, audio, hint_words=None, budget=None):
        if not self._on:
            raise RuntimeError(self._reason)
        self.clips.append(audio)
        return {"text": "I hide behind the crate.", "confident": True, "timed_out": False,
                "seconds": 1.2, "audio_seconds": 5.0}

    def transcribe(self, audio, hint_words=None):
        return self.transcribe_full(audio, hint_words)["text"]

    def info(self):
        return {"model": "small.en", "device": "cpu", "timings": []}

    def upgrade(self, device):
        return False

    def too_slow(self, timings):
        return False


def _wav(path, seconds=5.0, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(i / 15)))
                               for i in range(int(seconds * rate))))


class SttTimingScriptTests(unittest.TestCase):

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="stt-timing-", dir=os.environ.get("DND_TEST_SANDBOX")))
        self.clip = self.tmp / "sentence.wav"
        _wav(self.clip)
        env = mock.patch.dict(os.environ, {"DND_KOKORO_URL": "http://127.0.0.1:9",
                                           "DND_DISPLAY_URL": "http://127.0.0.1:9"})
        env.start()
        self.addCleanup(env.stop)
        import tts
        k = mock.patch.object(tts, "KOKORO_URL", "http://127.0.0.1:9")
        k.start()
        self.addCleanup(k.stop)

    def _run(self, argv, fake):
        mod = _load_script()
        out = {}
        buf = io.StringIO()

        def go():
            try:
                with mock.patch.object(mod, "stt", fake), \
                        contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    out["code"] = mod.main(argv)
            except SystemExit as e:
                out["code"] = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            except BaseException as e:   # noqa: BLE001
                out["exc"] = e
        t = threading.Thread(target=go, daemon=True)
        t.start()
        t.join(15)
        self.assertFalse(t.is_alive(), "stt_timing.main hung")
        self.assertNotIn("exc", out, repr(out.get("exc")))
        return out.get("code"), buf.getvalue()

    def test_a_clip_is_timed_three_times_with_a_verdict(self):
        fake = _FakeStt()
        code, text = self._run(["--clip", str(self.clip)], fake)
        self.assertEqual(code, 0, text)
        self.assertEqual(len(fake.clips), 3, text)
        self.assertTrue(fake.loaded_with, "the model was never loaded")
        times = [ln for ln in text.splitlines() if re.search(r"\d+(\.\d+)?\s*s\b", ln)]
        self.assertGreaterEqual(len(times), 3, text)
        self.assertRegex(text.lower(), r"\bpass", text)
        self.assertIn("2", text)          # the target is shown

    def test_faster_whisper_missing_exits_zero_and_says_so(self):
        fake = _FakeStt(on=False, reason="speech-to-text isn't installed (pip install faster-whisper)")
        code, text = self._run(["--clip", str(self.clip)], fake)
        self.assertEqual(code, 0, text)
        self.assertIn("faster-whisper", text)
        self.assertEqual(fake.clips, [])

    def test_kokoro_missing_without_a_clip_exits_zero_and_says_so(self):
        fake = _FakeStt()
        code, text = self._run([], fake)
        self.assertEqual(code, 0, text)
        self.assertIn("kokoro", text.lower())
        self.assertIn("--clip", text)        # and how to time anyway
        self.assertEqual(fake.clips, [])

    def test_pcm_is_wrapped_as_24khz_mono_wav(self):
        mod = _load_script()
        pcm = b"".join(struct.pack("<h", v) for v in range(-1200, 1200, 3)) * 30
        data = mod.pcm_to_wav(pcm)
        self.assertEqual(data[:4], b"RIFF")
        with wave.open(io.BytesIO(data), "rb") as w:
            self.assertEqual(w.getnchannels(), 1)
            self.assertEqual(w.getframerate(), 24000)
            self.assertEqual(w.getsampwidth(), 2)
            self.assertEqual(w.getnframes(), len(pcm) // 2)
            self.assertEqual(w.readframes(w.getnframes()), pcm)


class SttTimingSourceTests(unittest.TestCase):

    def test_the_script_exists(self):
        self.assertTrue(SCRIPT.exists(), "skills/dnd/display/stt_timing.py does not exist yet")

    def test_it_only_talks_to_this_pc(self):
        self.assertTrue(SCRIPT.exists(), "skills/dnd/display/stt_timing.py does not exist yet")
        src = SCRIPT.read_text(encoding="utf-8")
        far = re.findall(r"https?://(?!127\.0\.0\.1|localhost|\[::1\])[^\s\"']+", src)
        self.assertEqual(far, [])

    def test_requirements_are_unchanged(self):
        req = (DISPLAY / "requirements.txt").read_text(encoding="utf-8")
        lines = {ln.strip().lower() for ln in req.splitlines() if ln.strip() and not ln.startswith("#")}
        self.assertEqual(lines, {"flask", "flask-cors", "pygame", "numpy", "pyyaml"})


if __name__ == "__main__":
    unittest.main()
