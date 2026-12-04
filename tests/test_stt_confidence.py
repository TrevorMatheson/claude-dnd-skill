"""Pass the mic S1: the confidence rule and the 8 s budget in stt.py (AC3, AC7, D4, D10).

A spoken action only sends by itself when Whisper was sure of it; an unsure or
empty result goes into the box for the player to check (AC3). A clip that takes
longer than the budget comes back with whatever text was ready, marked not
confident, so the phone can fall back to typing (AC7, D10).

Interface the builder must match (from the plan's Shape section, plus the
details the plan leaves open):

  stt.BUDGET_S = 8.0
  stt.confident(text, segments) -> bool
      `segments` are faster-whisper segment objects. Fields used, all optional
      (a missing field counts as fine): start, end, avg_logprob,
      no_speech_prob, compression_ratio. The logprob mean is weighted by
      segment duration (end - start).
  stt.transcribe_full(audio, hint_words=None, budget=None) -> dict
      {text, confident, timed_out, seconds, audio_seconds}.
      budget=None means "use stt.BUDGET_S, read at call time" (the tests patch
      BUDGET_S). Waiting for stt._lock counts against the budget. Raises
      RuntimeError when speech-to-text is off (as transcribe() does) and lets
      a model error propagate (the /stt route turns it into 422).
      audio_seconds = decoded samples / 16000.
  stt.transcribe(audio, hint_words=None) -> str   (unchanged; a wrapper)

No model is loaded: stt._model is a stub and stt._decode is patched. The tests
use a private copy of stt.py so module state does not leak between files.
"""
import importlib.util
import os
import pathlib
import sys
import threading
import time
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
sys.path.insert(0, str(DISPLAY))



def _fresh_stt():
    """A private copy of stt.py, so timings and timeouts recorded here never
    reach other test files (or start a background model switch there)."""
    spec = importlib.util.spec_from_file_location("stt_confidence_copy", str(DISPLAY / "stt.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stt = _fresh_stt()


class Seg:
    """A faster-whisper segment; only the fields given exist."""

    def __init__(self, text, start=0.0, end=None, **fields):
        self.text, self.start = text, start
        if end is not None:
            self.end = end
        for k, v in fields.items():
            setattr(self, k, v)


class _ListModel:
    def __init__(self, segs):
        self.segs = segs

    def transcribe(self, samples, **kw):
        return iter(self.segs), None


class _SleepyModel:
    """Yields one segment, then dawdles before each of the rest."""

    def __init__(self, pause=0.4):
        self.pause = pause
        self.reached = []          # segments the worker asked for

    def transcribe(self, samples, **kw):
        def gen():
            self.reached.append(1)
            yield Seg(" I draw my sword", 0.0, 2.0)
            time.sleep(self.pause)
            self.reached.append(2)
            yield Seg(" and charge", 2.0, 3.0)
            self.reached.append(3)
            yield Seg(" the ogre.", 3.0, 4.0)
        return gen(), None


class _RaisingModel:
    def transcribe(self, samples, **kw):
        def gen():
            raise ValueError("bad audio")
            yield  # pragma: no cover
        return gen(), None


# ── AC3: the rule ────────────────────────────────────────────────────────

class ConfidentRuleTests(unittest.TestCase):

    def test_budget_is_eight_seconds(self):
        self.assertEqual(stt.BUDGET_S, 8.0)

    def test_normal_segments_are_confident(self):
        segs = [Seg(" I swing my axe", 0.0, 1.5, avg_logprob=-0.25, no_speech_prob=0.05, compression_ratio=1.3),
                Seg(" at the goblin.", 1.5, 2.6, avg_logprob=-0.3, no_speech_prob=0.02, compression_ratio=1.2)]
        self.assertTrue(stt.confident("I swing my axe at the goblin.", segs))

    def test_fakes_without_the_score_fields_are_confident(self):
        # The existing test fakes carry only .text and .start: missing is fine.
        segs = [Seg(" I swing my axe"), Seg(" at the goblin.", 1.0)]
        self.assertTrue(stt.confident("I swing my axe at the goblin.", segs))

    def test_empty_text_is_not_confident(self):
        self.assertFalse(stt.confident("", [Seg("")]))
        self.assertFalse(stt.confident("   ", [Seg("   ")]))

    def test_text_with_no_letters_is_not_confident(self):
        self.assertFalse(stt.confident("...", [Seg("...")]))
        self.assertFalse(stt.confident("12 3", [Seg("12 3")]))

    def test_no_segments_is_not_confident(self):
        self.assertFalse(stt.confident("I swing my axe.", []))

    def test_low_avg_logprob_is_not_confident(self):
        segs = [Seg(" I swing my axe", 0.0, 2.0, avg_logprob=-1.2)]
        self.assertFalse(stt.confident("I swing my axe.", segs))

    def test_logprob_mean_is_weighted_by_duration(self):
        # 9 s at -0.2 and 1 s at -2.0 → weighted mean -0.38 (fine);
        # an unweighted mean would be -1.1 (unsure).
        segs = [Seg(" I search the long hallway for traps and hidden doors", 0.0, 9.0, avg_logprob=-0.2),
                Seg(" um", 9.0, 10.0, avg_logprob=-2.0)]
        self.assertTrue(stt.confident("I search the long hallway for traps and hidden doors um", segs))
        # and the other way round: mostly bad, a short good bit
        segs = [Seg(" mumble mumble", 0.0, 9.0, avg_logprob=-1.5),
                Seg(" yes", 9.0, 10.0, avg_logprob=-0.1)]
        self.assertFalse(stt.confident("mumble mumble yes", segs))

    def test_high_no_speech_prob_is_not_confident(self):
        segs = [Seg(" I swing my axe", 0.0, 1.5, avg_logprob=-0.2, no_speech_prob=0.1),
                Seg(" at the goblin.", 1.5, 2.6, avg_logprob=-0.2, no_speech_prob=0.75)]
        self.assertFalse(stt.confident("I swing my axe at the goblin.", segs))

    def test_repetition_is_not_confident(self):
        segs = [Seg(" the the the the the the the the", 0.0, 3.0, avg_logprob=-0.2, compression_ratio=3.1)]
        self.assertFalse(stt.confident("the the the the the the the the", segs))

    def test_whisper_fillers_alone_are_not_confident(self):
        for filler in ("Thank you.", "thank you", "Thanks for watching!", "you", "Bye.", " Thank you. "):
            with self.subTest(filler=filler):
                self.assertFalse(stt.confident(filler, [Seg(" " + filler.strip(), 0.0, 1.0, avg_logprob=-0.2)]))

    def test_a_filler_inside_a_real_sentence_is_fine(self):
        text = "Thank you, I take the key from the innkeeper."
        self.assertTrue(stt.confident(text, [Seg(" " + text, 0.0, 3.0, avg_logprob=-0.3)]))


# ── AC7 / D10: transcribe_full and the budget ────────────────────────────

class TranscribeFullTests(unittest.TestCase):

    def setUp(self):
        # Never let a timeout here start a real base.en download.
        self._p = [mock.patch.object(stt, "_decode", return_value=[0.0] * (16000 * 5)),
                   mock.patch.dict(os.environ, {"DND_STT_MODEL": "small.en"}),
                   mock.patch.dict(sys.modules, {"faster_whisper": None})]
        for p in self._p:
            p.start()
        stt._state.update(on=True, reason="")

    def tearDown(self):
        for p in self._p:
            p.stop()
        stt._model = None
        stt._state.update(on=False, reason="speech-to-text is loading…")
        if stt._lock.locked():        # a failed test must not wedge the others
            try:
                stt._lock.release()
            except RuntimeError:
                pass

    def _run(self, *args, timeout=3.0, **kw):
        """Call transcribe_full on a thread so a hang fails instead of freezing the suite."""
        out = {}

        def go():
            try:
                out["r"] = stt.transcribe_full(*args, **kw)
            except BaseException as e:      # noqa: BLE001
                out["e"] = e
        t = threading.Thread(target=go, daemon=True)
        t0 = time.monotonic()
        t.start()
        t.join(timeout)
        self.assertFalse(t.is_alive(), "transcribe_full hung")
        out["wall"] = time.monotonic() - t0
        return out

    def test_a_normal_clip_returns_every_field(self):
        stt._model = _ListModel([Seg(" I swing my axe", 0.0, 1.5), Seg(" at the goblin.", 1.5, 2.6)])
        out = self._run(b"x", ["Havoc"])
        self.assertNotIn("e", out, out.get("e"))
        r = out["r"]
        self.assertTrue(set(r) >= {"text", "confident", "timed_out", "seconds", "audio_seconds"}, r)
        self.assertEqual(r["text"], "I swing my axe at the goblin.")
        self.assertTrue(r["confident"])
        self.assertFalse(r["timed_out"])
        self.assertIsInstance(r["seconds"], float)
        self.assertGreaterEqual(r["seconds"], 0.0)
        self.assertAlmostEqual(r["audio_seconds"], 5.0, places=2)

    def test_an_unsure_clip_is_not_confident(self):
        stt._model = _ListModel([Seg(" Thank you.", 0.0, 1.0)])
        out = self._run(b"x")
        self.assertNotIn("e", out, out.get("e"))
        r = out["r"]
        self.assertEqual(r["text"], "Thank you.")
        self.assertFalse(r["confident"])
        self.assertFalse(r["timed_out"])

    def test_a_slow_clip_returns_the_partial_text_at_the_budget(self):
        model = _SleepyModel(pause=0.45)
        stt._model = model
        with mock.patch.object(stt, "BUDGET_S", 0.2):
            out = self._run(b"x")
        self.assertNotIn("e", out, out.get("e"))
        r = out["r"]
        self.assertEqual(r["text"], "I draw my sword")
        self.assertTrue(r["timed_out"])
        self.assertFalse(r["confident"])
        self.assertLess(out["wall"], 0.4, "did not stop at the budget")

    def test_an_explicit_budget_is_used(self):
        stt._model = _SleepyModel(pause=0.45)
        out = self._run(b"x", None, budget=0.2)
        self.assertTrue(out["r"]["timed_out"])
        self.assertLess(out["wall"], 0.4)

    def test_the_worker_stops_at_the_next_segment_once_cancelled(self):
        model = _SleepyModel(pause=0.3)
        stt._model = model
        out = self._run(b"x", None, budget=0.1)
        self.assertNotIn("e", out, out.get("e"))
        self.assertTrue(out["r"]["timed_out"])
        time.sleep(0.45)       # the worker wakes, hands over segment 2, sees the cancel
        self.assertNotIn(3, model.reached, "the worker kept transcribing after the budget ran out")
        self.assertFalse(stt._lock.locked(), "the cancelled worker still holds the lock")

    def test_a_second_call_while_the_first_holds_the_lock_times_out(self):
        stt._model = _ListModel([Seg(" hello there", 0.0, 1.0)])
        stt._lock.acquire()
        try:
            out = self._run(b"x", None, budget=0.2, timeout=2.0)
        finally:
            stt._lock.release()
        self.assertNotIn("e", out, out.get("e"))
        self.assertTrue(out["r"]["timed_out"])
        self.assertFalse(out["r"]["confident"])
        self.assertEqual(out["r"]["text"], "")
        self.assertLess(out["wall"], 0.5)

    def test_off_raises_runtime_error(self):
        stt._model = None
        stt._state.update(on=False, reason="speech-to-text isn't installed (pip install faster-whisper)")
        out = self._run(b"x")
        self.assertIsInstance(out.get("e"), RuntimeError)

    def test_a_model_error_propagates(self):
        stt._model = _RaisingModel()
        out = self._run(b"x")
        self.assertIsInstance(out.get("e"), ValueError)
        self.assertFalse(stt._lock.locked())

    def test_transcribe_is_still_a_plain_string_wrapper(self):
        stt._model = _ListModel([Seg(" I swing my axe"), Seg(" at the goblin.", 1.0)])
        self.assertEqual(stt.transcribe(b"x", ["Havoc"]), "I swing my axe at the goblin.")


if __name__ == "__main__":
    unittest.main()
