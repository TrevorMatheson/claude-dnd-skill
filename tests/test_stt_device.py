"""Pass the mic S4: which device Whisper runs on, and the base.en fallback (AC9, D11).

A typical sentence should come back in about 2 s (AC9). The model starts on
the CPU; once Kokoro reports it runs on CUDA, a GPU model is loaded and
warmed up, and replaces the CPU one only if the warm-up works (a missing
cuDNN DLL shows up only when the first clip is transcribed). If clips are
still slow, small.en is swapped for base.en once, unless the user chose a
model with DND_STT_MODEL.

Interface the builder must match:

  stt.pick_device(env, kokoro_provider) -> "cpu" | "cuda"
      env is the DND_STT_DEVICE value (None or "" when unset); case and
      surrounding spaces are ignored. kokoro_provider is "cuda", "cpu", or
      ""/None when Kokoro has not answered.
  stt.load(device="cpu") loads on that device.
  stt.upgrade(device) -> bool   synchronous: load, warm up with ~1 s of
      audio (consuming the segment generator), swap in under _lock only on
      success. Returns True when swapped. The app runs it on a thread.
  stt.too_slow(timings) -> bool  timings are transcribe_full results
      ({seconds, audio_seconds, timed_out, ...}). True after 3+ clips when
      the median of seconds * 5 / audio_seconds is over 3.0, or after 2
      timeouts.
  stt.info() -> {model, device, timings}; timings keeps the last 20 clips.
  The base.en switch is started by transcribe_full itself (in the
  background) when too_slow() becomes true; it happens once.
  App: _kokoro_set(ok, {"provider": "cuda"}) starts one upgrade("cuda") when
  pick_device(DND_STT_DEVICE, "cuda") is "cuda"; /health has
  "stt": stt.info().

faster_whisper is replaced with a fake module; each test uses a private copy
of stt.py so state never leaks between tests.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
sys.path.insert(0, str(DISPLAY))

_n = [0]


def _fresh_stt():
    _n[0] += 1
    spec = importlib.util.spec_from_file_location(f"stt_device_copy_{_n[0]}", str(DISPLAY / "stt.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _import_app(name):
    spec = importlib.util.spec_from_file_location(name, str(DISPLAY / "dnd-display-app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Seg:
    def __init__(self, text, start=0.0, end=1.0):
        self.text, self.start, self.end = text, start, end


def _fake_faster_whisper(cuda_load_fails=False, cuda_warmup_fails=False, sleepy=False):
    """A stand-in faster_whisper module. Every WhisperModel made is recorded."""
    made = []

    class WhisperModel:
        def __init__(self, name, device="cpu", compute_type="default", **kw):
            if device == "cuda" and cuda_load_fails:
                raise RuntimeError("CUDA driver version is insufficient")
            self.name, self.device, self.compute_type = name, device, compute_type
            self.calls = 0
            made.append(self)

        def transcribe(self, samples, **kw):
            self.calls += 1
            dev = self.device

            def gen():
                if dev == "cuda" and cuda_warmup_fails:
                    raise RuntimeError("Could not locate cudnn_ops64_9.dll")
                yield _Seg(" I hide", 0.0, 1.0)
                if sleepy:
                    time.sleep(0.2)
                yield _Seg(" behind the crate.", 1.0, 2.0)
            return gen(), None

    return types.SimpleNamespace(WhisperModel=WhisperModel, made=made)


# ── the device rule ──────────────────────────────────────────────────────

class PickDeviceTests(unittest.TestCase):

    def test_the_table(self):
        stt = _fresh_stt()
        table = [
            ("cpu", "cuda", "cpu"), ("cpu", "cpu", "cpu"), ("cpu", "", "cpu"),
            ("cuda", "cuda", "cuda"), ("cuda", "cpu", "cuda"), ("cuda", "", "cuda"),
            ("auto", "cuda", "cuda"), ("auto", "cpu", "cpu"), ("auto", "", "cpu"),
            (None, "cuda", "cuda"), (None, "cpu", "cpu"), (None, None, "cpu"),
            ("", "cuda", "cuda"), ("", "", "cpu"),
            (" CPU ", "cuda", "cpu"), ("Auto", "cuda", "cuda"),
        ]
        for env, provider, want in table:
            with self.subTest(env=env, kokoro=provider):
                self.assertEqual(stt.pick_device(env, provider), want)


# ── load, upgrade, warm-up ───────────────────────────────────────────────

class UpgradeTests(unittest.TestCase):

    def setUp(self):
        self.stt = _fresh_stt()

    def _with(self, fake):
        p = mock.patch.dict(sys.modules, {"faster_whisper": fake})
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {}, clear=False)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("DND_STT_MODEL", None)
        os.environ.pop("DND_STT_DEVICE", None)

    def test_load_on_cpu(self):
        fake = _fake_faster_whisper()
        self._with(fake)
        st = self.stt.load(device="cpu")
        self.assertTrue(st["on"])
        self.assertEqual([m.device for m in fake.made], ["cpu"])
        info = self.stt.info()
        self.assertEqual(info["model"], "small.en")
        self.assertEqual(info["device"], "cpu")
        self.assertEqual(list(info["timings"]), [])

    def test_a_good_warm_up_swaps_in_the_gpu_model(self):
        fake = _fake_faster_whisper()
        self._with(fake)
        self.stt.load(device="cpu")
        self.assertTrue(self.stt.upgrade("cuda"))
        gpu = [m for m in fake.made if m.device == "cuda"]
        self.assertEqual(len(gpu), 1)
        self.assertIs(self.stt._model, gpu[0])
        self.assertGreaterEqual(gpu[0].calls, 1, "no warm-up transcription")
        self.assertEqual(self.stt.info()["device"], "cuda")
        self.assertTrue(self.stt.state()["on"])

    def test_a_failed_warm_up_keeps_the_cpu_model(self):
        fake = _fake_faster_whisper(cuda_warmup_fails=True)
        self._with(fake)
        self.stt.load(device="cpu")
        cpu = self.stt._model
        self.assertFalse(self.stt.upgrade("cuda"))
        self.assertIs(self.stt._model, cpu)
        self.assertEqual(self.stt.info()["device"], "cpu")
        self.assertTrue(self.stt.state()["on"])
        self.assertEqual(self.stt.state()["reason"], "")

    def test_load_on_a_gpu_that_fails_warm_up_falls_back_to_the_cpu(self):
        # cuBLAS missing: the CUDA model builds, then fails on its first clip
        # (QA: stt_timing.py died here). load() must warm it up and use the CPU.
        fake = _fake_faster_whisper(cuda_warmup_fails=True)
        self._with(fake)
        st = self.stt.load(device="cuda")
        self.assertTrue(st["on"])
        self.assertEqual(self.stt.info()["device"], "cpu")
        self.assertEqual(self.stt._model.device, "cpu")

    def test_swaps_take_turns(self):
        self.assertTrue(hasattr(self.stt, "_swap_lock"))
        fake = _fake_faster_whisper()
        self._with(fake)
        self.stt.load(device="cpu")
        # the fallback keeps the device in use; the upgrade keeps the model
        self.assertTrue(self.stt.upgrade("cuda"))
        self.assertTrue(self.stt._swap(self.stt.FALLBACK_MODEL, "__current__"))
        self.assertEqual(self.stt.info(), dict(self.stt.info(), model="base.en", device="cuda"))

    def test_a_gpu_model_that_will_not_load_keeps_the_cpu_model(self):
        fake = _fake_faster_whisper(cuda_load_fails=True)
        self._with(fake)
        self.stt.load(device="cpu")
        cpu = self.stt._model
        self.assertFalse(self.stt.upgrade("cuda"))
        self.assertIs(self.stt._model, cpu)
        self.assertTrue(self.stt.state()["on"])


# ── the slow-model rule ──────────────────────────────────────────────────

def _t(seconds, audio=5.0, timed_out=False):
    return {"text": "x", "confident": True, "seconds": seconds, "audio_seconds": audio, "timed_out": timed_out}


class TooSlowTests(unittest.TestCase):

    def setUp(self):
        self.stt = _fresh_stt()

    def test_two_slow_clips_are_not_enough(self):
        self.assertFalse(self.stt.too_slow([_t(5.0), _t(5.0)]))

    def test_three_slow_clips_are(self):
        self.assertTrue(self.stt.too_slow([_t(4.0), _t(4.5), _t(5.0)]))

    def test_three_fast_clips_are_fine(self):
        self.assertFalse(self.stt.too_slow([_t(1.0), _t(1.5), _t(2.0)]))

    def test_time_is_scaled_to_a_five_second_sentence(self):
        # 8 s for a 10 s clip is 4 s per 5 s sentence: slow
        self.assertTrue(self.stt.too_slow([_t(8.0, audio=10.0)] * 3))
        # 4 s for a 10 s clip is 2 s per 5 s sentence: fine
        self.assertFalse(self.stt.too_slow([_t(4.0, audio=10.0)] * 3))

    def test_short_clips_are_judged_by_their_own_time(self):
        # Whisper's fixed cost: a 2.3 s phrase back in 1.6 s met the target
        # (QA saw this switch a fast table to base.en).
        self.assertFalse(self.stt.too_slow([_t(1.6, audio=2.3)] * 3))
        self.assertFalse(self.stt.too_slow([_t(1.4, audio=1.0), _t(2.1, audio=3.0), _t(1.7, audio=2.0)]))
        # ...but a short phrase that takes over 3 s is still slow.
        self.assertTrue(self.stt.too_slow([_t(3.5, audio=2.0)] * 3))

    def test_the_median_not_the_worst(self):
        self.assertFalse(self.stt.too_slow([_t(1.0), _t(1.2), _t(9.0)]))

    def test_two_timeouts_are(self):
        self.assertTrue(self.stt.too_slow([_t(8.0, timed_out=True), _t(1.0), _t(8.0, timed_out=True)]))

    def test_one_timeout_is_not(self):
        self.assertFalse(self.stt.too_slow([_t(8.0, timed_out=True), _t(1.0)]))

    def test_nothing_yet(self):
        self.assertFalse(self.stt.too_slow([]))


class BaseEnFallbackTests(unittest.TestCase):

    def setUp(self):
        self.stt = _fresh_stt()
        self.fake = _fake_faster_whisper(sleepy=True)
        for p in (mock.patch.dict(sys.modules, {"faster_whisper": self.fake}),
                  mock.patch.dict(os.environ, {}, clear=False)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("DND_STT_DEVICE", None)
        os.environ.pop("DND_STT_MODEL", None)
        dec = mock.patch.object(self.stt, "_decode", return_value=[0.0] * 16000 * 2)
        dec.start()
        self.addCleanup(dec.stop)

    def _timeout(self):
        r = self.stt.transcribe_full(b"x", None, budget=0.05)
        self.assertTrue(r["timed_out"])
        time.sleep(0.25)            # let the sleepy worker let go of the lock

    def _wait_for(self, cond, limit=2.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.05)
        return cond()

    def _base_made(self):
        return [m for m in self.fake.made if m.name == "base.en"]

    def test_two_timeouts_switch_to_base_en_once(self):
        self.stt.load(device="cpu")
        self._timeout()
        self._timeout()
        self.assertTrue(self._wait_for(lambda: self.stt.info()["model"] == "base.en"),
                        "small.en was not swapped for base.en after two timeouts")
        self.assertIs(self.stt._model, self._base_made()[0])
        self._timeout()                # base.en is slow too: no second switch
        self._timeout()
        time.sleep(0.3)
        self.assertEqual(len(self._base_made()), 1)

    def test_never_when_the_user_chose_a_model(self):
        os.environ["DND_STT_MODEL"] = "small.en"
        self.stt.load(device="cpu")
        self._timeout()
        self._timeout()
        self._timeout()
        time.sleep(0.3)
        self.assertEqual(self._base_made(), [])
        self.assertEqual(self.stt.info()["model"], "small.en")

    def test_timings_keep_the_last_twenty_clips(self):
        fast = _fake_faster_whisper()
        with mock.patch.dict(sys.modules, {"faster_whisper": fast}):
            self.stt.load(device="cpu")
            for _ in range(25):
                self.stt.transcribe_full(b"x", None)
        timings = list(self.stt.info()["timings"])
        self.assertEqual(len(timings), 20)


# ── no heavy import at module load ───────────────────────────────────────

class ImportTests(unittest.TestCase):

    def test_importing_stt_loads_nothing_heavy(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import stt; "
                "print(','.join(m for m in ('faster_whisper', 'ctranslate2', 'av', 'numpy', 'torch') if m in sys.modules))")
        out = subprocess.run([sys.executable, "-c", code, str(DISPLAY)], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        self.assertEqual(out.stdout.strip(), "")
        self.assertTrue(hasattr(_fresh_stt(), "pick_device"), "stt.pick_device is missing")


# ── the app: /health and the upgrade trigger ─────────────────────────────

class AppDeviceTests(unittest.TestCase):

    def _app(self, name):
        app = _import_app(name)
        app._token_ok = lambda: True
        for p in (mock.patch.object(app, "_broadcast"),
                  mock.patch.dict(os.environ, {}, clear=False)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("DND_STT_DEVICE", None)
        os.environ.pop("DND_STT_MODEL", None)
        app._stt._state.update(on=True, reason="")
        app._stt._model = object()
        self.addCleanup(lambda: (setattr(app._stt, "_model", None),
                                 app._stt._state.update(on=False, reason="speech-to-text is loading…")))
        up = mock.patch.object(app._stt, "upgrade", create=True, return_value=True)
        self.upgrade = up.start()
        self.addCleanup(up.stop)
        return app

    def _wait_calls(self, n, limit=1.0):
        end = time.monotonic() + limit
        while time.monotonic() < end and self.upgrade.call_count < n:
            time.sleep(0.02)
        time.sleep(0.1)       # and nothing more arrives

    def test_health_reports_the_speech_model(self):
        app = self._app("dnd_display_app_stt_device_health")
        body = app.app.test_client().get("/health").get_json()
        self.assertIn("stt", body)
        for k in ("model", "device", "timings"):
            self.assertIn(k, body["stt"])

    def test_kokoro_on_cuda_starts_one_upgrade(self):
        app = self._app("dnd_display_app_stt_device_cuda")
        app._kokoro_set(True, {"provider": "cuda"})
        app._kokoro_set(True, {"provider": "cuda"})
        self._wait_calls(1)
        self.assertEqual(self.upgrade.call_count, 1)
        self.assertEqual(self.upgrade.call_args[0][0], "cuda")

    def test_kokoro_on_cpu_does_not(self):
        app = self._app("dnd_display_app_stt_device_kcpu")
        app._kokoro_set(True, {"provider": "cpu"})
        self._wait_calls(1, limit=0.3)
        self.assertEqual(self.upgrade.call_count, 0)

    def test_dnd_stt_device_cpu_is_respected(self):
        app = self._app("dnd_display_app_stt_device_envcpu")
        os.environ["DND_STT_DEVICE"] = "cpu"
        app._kokoro_set(True, {"provider": "cuda"})
        self._wait_calls(1, limit=0.3)
        self.assertEqual(self.upgrade.call_count, 0)


if __name__ == "__main__":
    unittest.main()
