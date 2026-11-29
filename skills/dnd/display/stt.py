"""Speech-to-text for "pass the mic", on this PC with faster-whisper.

A player taps the mic on their phone, speaks, and taps again; the phone
uploads the clip to /stt and this module turns it into text, which lands in
the player's action box for them to check and send. Nothing leaves the PC.

Like the narration voice, it works fully or stays off: if faster-whisper is
not installed or the model will not load, `state()` says so in plain words
and the phones show no mic button.

Setup: `pip install faster-whisper`. The first load downloads the model
(small.en is about 480 MB) to the Hugging Face cache; later starts reuse it.

Settings (environment variables):
  DND_STT_MODEL   tiny.en | base.en | small.en (default) | medium.en | …
  DND_STT_DEVICE  cpu (default) | cuda | auto
"""

from __future__ import annotations

import io
import os
import re
import threading
import time
from typing import Iterable, Optional

DEFAULT_MODEL = "small.en"
MAX_CLIP_BYTES = 8 * 1024 * 1024     # ~8 MB: far more than 60 s of opus/aac
MAX_SECONDS = 60

_lock = threading.Lock()             # one transcription at a time (one mic)
_model = None
_state = {"on": False, "reason": "speech-to-text is loading…"}
TIMINGS_KEPT = 20
_timings: list = []               # last clips: {seconds, audio_seconds, timed_out}
_timings_lock = threading.Lock()


def model_name() -> str:
    return (os.environ.get("DND_STT_MODEL") or DEFAULT_MODEL).strip()


def state() -> dict:
    return dict(_state)


def load() -> dict:
    """Load the model once. Safe to call from a background thread at start.

    Returns the resulting state ({"on": bool, "reason": str}).
    """
    global _model
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception:
        _state.update(on=False, reason="speech-to-text isn't installed (pip install faster-whisper)")
        return state()
    device = (os.environ.get("DND_STT_DEVICE") or "cpu").strip().lower()
    tries = [("cuda", "float16"), ("cpu", "int8")] if device in ("cuda", "auto") else [("cpu", "int8")]
    last = ""
    for dev, ctype in tries:
        try:
            _model = WhisperModel(model_name(), device=dev, compute_type=ctype)
            _state.update(on=True, reason="")
            return state()
        except Exception as e:  # missing CUDA libraries, no disk space, no network on first run
            last = f"{type(e).__name__}: {str(e)[:120]}"
    _state.update(on=False, reason=f"the speech model didn't load ({last})")
    return state()


SAMPLE_RATE = 16000


def _decode(audio: bytes):
    """Decode a clip to 16 kHz mono float32 samples, as Whisper wants them.

    Done here rather than by faster-whisper's own decode_audio, which passes
    an option PyAV 15+ no longer accepts (and Python 3.13 has no prebuilt
    PyAV old enough), so a fresh `pip install faster-whisper` could load the
    model and then fail every clip.
    """
    import av        # type: ignore  (installed with faster-whisper)
    import numpy as np

    chunks = []
    with av.open(io.BytesIO(audio), mode="r") as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
            if sum(len(c) for c in chunks) > SAMPLE_RATE * (MAX_SECONDS + 5):
                break
        for out in resampler.resample(None):       # flush
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return None
    return np.concatenate(chunks).astype(np.float32) / 32768.0


# ── Is this transcript safe to send by itself? (D4, AC3) ─────────────────
# Whisper scores each segment. A spoken action only sends by itself when the
# words are real and Whisper was sure of them; anything else waits in the box.
MIN_AVG_LOGPROB = -0.8        # duration-weighted mean over the clip
MAX_NO_SPEECH = 0.6           # any segment more likely silence than speech
MAX_COMPRESSION = 2.4         # "the the the the …": Whisper looping
FILLERS = {"thank you", "thanks", "thanks for watching", "thank you for watching",
           "you", "bye", "bye bye"}   # what Whisper "hears" in near silence

BUDGET_S = 8.0                # a clip slower than this falls back to typing (D10)


def _num(seg, name):
    v = getattr(seg, name, None)
    return v if isinstance(v, (int, float)) else None


def confident(text: str, segments) -> bool:
    """True when `text` may send itself; False for empty, unsure or filler.

    `segments` are faster-whisper segments; any score field may be missing,
    and a missing one counts as fine.
    """
    t = (text or "").strip()
    if not t or not any(c.isalpha() for c in t):
        return False
    segs = list(segments or [])
    if not segs:
        return False
    if re.sub(r"[^a-z ]", "", t.lower()).strip() in FILLERS:
        return False
    total = weighted = 0.0
    for seg in segs:
        nsp, comp, lp = _num(seg, "no_speech_prob"), _num(seg, "compression_ratio"), _num(seg, "avg_logprob")
        if nsp is not None and nsp > MAX_NO_SPEECH:
            return False
        if comp is not None and comp > MAX_COMPRESSION:
            return False
        if lp is not None:
            start, end = _num(seg, "start"), _num(seg, "end")
            w = (end - start) if (start is not None and end is not None and end > start) else 1.0
            total += w
            weighted += w * lp
    if total and weighted / total < MIN_AVG_LOGPROB:
        return False
    return True


def _hint_prompt(hint_words):
    words = [w for w in (hint_words or []) if w]
    if not words:
        return None
    return "Names at this table: " + ", ".join(dict.fromkeys(words)) + "."


def transcribe_full(audio: bytes, hint_words: Optional[Iterable[str]] = None,
                    budget: Optional[float] = None) -> dict:
    """Transcribe one clip within `budget` seconds (default BUDGET_S).

    Returns {text, confident, timed_out, seconds, audio_seconds}. When the
    budget runs out (including time spent waiting for another clip), the
    text so far comes back with timed_out True and confident False, and the
    worker stops at its next segment. Raises RuntimeError when speech-to-text
    is off; a model error is raised to the caller.
    """
    if _model is None or not _state["on"]:
        raise RuntimeError(_state["reason"] or "speech-to-text is off")
    budget = BUDGET_S if budget is None else float(budget)
    t0 = time.monotonic()
    deadline = t0 + budget
    samples = _decode(audio) if audio else None
    n = len(samples) if samples is not None else 0
    audio_seconds = n / SAMPLE_RATE
    if not n:
        return {"text": "", "confident": False, "timed_out": False,
                "seconds": time.monotonic() - t0, "audio_seconds": audio_seconds}
    model, prompt = _model, _hint_prompt(hint_words)
    got, segs = [], []
    guard = threading.Lock()
    done, cancel = threading.Event(), threading.Event()
    err = []

    def work():
        if not _lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            return                                   # still busy with another clip
        try:
            if cancel.is_set():
                return
            segments, _info = model.transcribe(
                samples,
                language="en" if model_name().endswith(".en") else None,
                beam_size=5,
                vad_filter=True,                     # drop the silence before and after
                initial_prompt=prompt,
                condition_on_previous_text=False,
            )
            for seg in segments:
                if cancel.is_set() or (_num(seg, "start") or 0) > MAX_SECONDS:
                    break
                with guard:
                    segs.append(seg)
                    got.append(seg.text)
                if cancel.is_set():
                    break
        except BaseException as e:                   # noqa: BLE001 — handed to the caller
            err.append(e)
        finally:
            _lock.release()
            done.set()

    threading.Thread(target=work, name="stt-clip", daemon=True).start()
    finished = done.wait(max(0.0, deadline - time.monotonic()))
    if not finished:
        cancel.set()
    if err:
        raise err[0]
    with guard:
        text = " ".join(p.strip() for p in got).strip()
        seen = list(segs)
    result = {"text": text,
              "confident": bool(finished) and confident(text, seen),
              "timed_out": not finished,
              "seconds": float(time.monotonic() - t0),
              "audio_seconds": audio_seconds}
    _record(result)
    return result


def _record(result: dict) -> None:
    """Keep the last few clip timings (for /health and the slow-model rule)."""
    with _timings_lock:
        _timings.append({k: result[k] for k in ("seconds", "audio_seconds", "timed_out")})
        del _timings[:-TIMINGS_KEPT]


def transcribe(audio: bytes, hint_words: Optional[Iterable[str]] = None) -> str:
    """Turn one recorded clip (webm/opus, mp4/aac, wav, …) into text.

    `hint_words` (party and NPC names) go in the prompt so Whisper spells
    "Anony" and "Vac'uum" the table's way rather than as common words.
    Raises RuntimeError when speech-to-text is off. A wrapper over
    transcribe_full that returns only the text.
    """
    if _model is None or not _state["on"]:
        raise RuntimeError(_state["reason"] or "speech-to-text is off")
    if not audio:
        return ""
    return transcribe_full(audio, hint_words)["text"]
