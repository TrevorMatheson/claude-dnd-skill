"""Speech-to-text for "pass the mic", on this PC with faster-whisper.

A player holds the mic button on their phone, speaks and lets go; the phone
uploads the clip to /stt and this module turns it into text, with a verdict
on whether it may send itself (confident) or should wait in the player's
box. Nothing leaves the PC.

Like the narration voice, it works fully or stays off: if faster-whisper is
not installed or the model will not load, `state()` says so in plain words
and the phones show no mic button.

Setup: `pip install faster-whisper`. The first load downloads the model
(small.en is about 480 MB) to the Hugging Face cache; later starts reuse it.

Settings (environment variables):
  DND_STT_MODEL   tiny.en | base.en | small.en (default) | medium.en | …
                  Unset, small.en drops to base.en once if clips are slow.
  DND_STT_DEVICE  cpu | cuda | auto (unset = auto: the GPU when Kokoro runs on it)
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


_device = "cpu"                     # where the loaded model runs
_active = ""                        # model loaded now ("" = not yet)
_switched = False                   # small.en → base.en happens once


def model_name() -> str:
    """The model in use: DND_STT_MODEL when set, else what is loaded (small.en,
    or base.en after the slow-model switch)."""
    return (os.environ.get("DND_STT_MODEL") or _active or DEFAULT_MODEL).strip()


def state() -> dict:
    return dict(_state)


def info() -> dict:
    """For /health: {model, device, timings (last clips)}."""
    with _timings_lock:
        timings = [dict(t) for t in _timings]
    return {"model": model_name(), "device": _device, "timings": timings}


def pick_device(env, kokoro_provider) -> str:
    """D11: DND_STT_DEVICE=cpu|cuda wins; unset or auto follows Kokoro — the
    GPU when Kokoro runs on CUDA, else the CPU."""
    e = str(env or "").strip().lower()
    if e in ("cpu", "cuda"):
        return e
    return "cuda" if str(kokoro_provider or "").strip().lower() == "cuda" else "cpu"


def _ctype(device: str) -> str:
    return "float16" if device == "cuda" else "int8"


def load(device: Optional[str] = None) -> dict:
    """Load the model once. Safe to call from a background thread at start.

    `device` None follows DND_STT_DEVICE (cuda/auto try the GPU first, then
    the CPU); the display passes "cpu" and swaps in a GPU model later with
    upgrade(). Returns the resulting state ({"on": bool, "reason": str}).
    """
    global _model, _device, _active
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception:
        _state.update(on=False, reason="speech-to-text isn't installed (pip install faster-whisper)")
        return state()
    if device is None:
        env = (os.environ.get("DND_STT_DEVICE") or "cpu").strip().lower()
        tries = ["cuda", "cpu"] if env in ("cuda", "auto") else ["cpu"]
    else:
        tries = [device] if device == "cpu" else [device, "cpu"]
    name = model_name()
    last = ""
    for dev in tries:
        try:
            m = WhisperModel(name, device=dev, compute_type=_ctype(dev))
            if dev != "cpu":
                _warm_up(m)  # a GPU with missing CUDA DLLs fails only here
            with _lock:
                _model, _device, _active = m, dev, name
            _state.update(on=True, reason="")
            return state()
        except Exception as e:  # missing CUDA libraries, no disk space, no network on first run
            last = f"{type(e).__name__}: {str(e)[:120]}"
    _state.update(on=False, reason=f"the speech model didn't load ({last})")
    return state()


def _warm_up(model) -> None:
    """Transcribe a second of silence, consuming the segments: a GPU model
    with missing cuDNN DLLs loads fine and fails here."""
    try:
        import numpy as np
        silence = np.zeros(SAMPLE_RATE, dtype=np.float32)
    except Exception:
        silence = [0.0] * SAMPLE_RATE
    segments, _info = model.transcribe(silence, beam_size=1, vad_filter=False,
                                       condition_on_previous_text=False)
    for _seg in segments:
        pass


_swap_lock = threading.Lock()


def _swap(name: str, device: str) -> bool:
    """Load `name` on `device`, warm it up, and swap it in only if that worked.
    One swap at a time, so the GPU upgrade and the base.en fallback can't
    race; each keeps the other's choice (the fallback stays on the device in
    use, the upgrade keeps the model in use)."""
    with _swap_lock:
        if device == "__current__":
            device = _device or "cpu"
        if name == "__current__":
            name = model_name()
        if name == _active and device == _device and _model is not None:
            return True
        return _swap_locked(name, device)


def _swap_locked(name: str, device: str) -> bool:
    global _model, _device, _active
    try:
        from faster_whisper import WhisperModel  # type: ignore
        m = WhisperModel(name, device=device, compute_type=_ctype(device))
        _warm_up(m)
    except Exception:
        return False
    with _lock:
        _model, _device, _active = m, device, name
    _state.update(on=True, reason="")
    return True


def upgrade(device: str) -> bool:
    """Move the loaded model to `device` (the GPU, once Kokoro shows it works).
    Synchronous; the display runs it on a thread. True when swapped in; on any
    failure the current model stays."""
    if _model is None or not _state["on"] or device == _device:
        return False
    return _swap("__current__", device)


def too_slow(timings) -> bool:
    """True when clips are too slow for the table: after 3+ clips the median
    time per 5-second sentence is over 3 s, or 2 clips ran out of time.

    Whisper has about a second of fixed cost per clip, so a clip shorter than
    5 s is judged by its own time (a 2 s "yes, I attack" back in 1.5 s is
    fine), and only longer clips are scaled to "per 5 s"."""
    ts = [t for t in (timings or []) if isinstance(t, dict)]
    if sum(1 for t in ts if t.get("timed_out")) >= 2:
        return True

    def per5(t):
        secs, audio = float(t.get("seconds") or 0), float(t["audio_seconds"])
        return secs if audio < 5 else secs * 5 / audio
    per5 = sorted(per5(t) for t in ts if float(t.get("audio_seconds") or 0) > 0)
    if len(per5) < 3:
        return False
    n = len(per5)
    median = per5[n // 2] if n % 2 else (per5[n // 2 - 1] + per5[n // 2]) / 2
    return median > SLOW_PER_5S


SLOW_PER_5S = 3.0
FALLBACK_MODEL = "base.en"


def _maybe_fall_back() -> None:
    """Swap small.en for base.en once when clips are too slow, unless the
    user chose a model with DND_STT_MODEL."""
    global _switched
    if _switched or os.environ.get("DND_STT_MODEL") or model_name() != DEFAULT_MODEL:
        return
    with _timings_lock:
        timings = list(_timings)
    if not too_slow(timings):
        return
    _switched = True

    def go():
        if _swap(FALLBACK_MODEL, "__current__"):
            with _timings_lock:
                _timings.clear()
    threading.Thread(target=go, name="stt-fallback", daemon=True).start()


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

    lk = _lock                                       # the same lock in and out

    def work():
        if not lk.acquire(timeout=max(0.0, deadline - time.monotonic())):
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
            lk.release()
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
    _maybe_fall_back()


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
