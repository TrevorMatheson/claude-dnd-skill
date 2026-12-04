"""How fast does pass the mic hear a sentence on this PC? (Pass the mic AC9)

The target is about 2 s for a typical 5-second sentence. Run it on the game
PC, with the display stopped or running (it doesn't matter):

    python stt_timing.py                 # a sentence read by the local Kokoro voice
    python stt_timing.py --clip my.webm  # or a clip you recorded (phone voice memo, …)

It loads the speech model the way the display does (same model, same device
rule: the GPU when Kokoro runs on it, otherwise the CPU), transcribes the
sentence three times and prints each time against the target. If a display is
running, it also prints the timings of the last real clips from its /health.
Nothing leaves this PC.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import urllib.request
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import stt  # noqa: E402

TARGET_S = 2.0
RUNS = 3
SENTENCE = ("I creep up to the door, press my ear against the wood, "
            "and listen for anyone moving inside.")


def pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    """Wrap 16-bit mono PCM (what Kokoro returns) as a WAV file."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _get_json(url: str, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _kokoro_url() -> str:
    try:
        import tts
        return tts.KOKORO_URL
    except Exception:
        return os.environ.get("DND_KOKORO_URL", "http://127.0.0.1:5002")


def _kokoro_provider() -> str:
    h = _get_json(_kokoro_url().rstrip("/") + "/health") or {}
    return str(h.get("provider") or "")


def _kokoro_clip():
    """A sentence read by the local Kokoro helper, as WAV; None when Kokoro is down."""
    try:
        import tts
        return pcm_to_wav(tts.kokoro_synthesize(SENTENCE, timeout=20.0, use_cache=False))
    except Exception:
        return None


def _display_timings() -> None:
    url = os.environ.get("DND_DISPLAY_URL") or "http://127.0.0.1:5001"
    h = _get_json(url.rstrip("/") + "/health") or {}
    info = h.get("stt") if isinstance(h, dict) else None
    if not isinstance(info, dict) or not info.get("timings"):
        return
    print(f"Real clips at the running display ({info.get('model')}, {info.get('device')}):")
    for t in info["timings"][-5:]:
        a = t.get("audio_seconds") or 0
        per5 = t.get("seconds", 0) * 5 / a if a else 0
        late = "  (ran out of time)" if t.get("timed_out") else ""
        print(f"  {t.get('seconds', 0):.1f} s for {a:.1f} s of speech ≈ {per5:.1f} s per 5 s sentence{late}")


def main(argv) -> int:
    ap = argparse.ArgumentParser(description="Time pass-the-mic speech-to-text on this PC (target about 2 s).")
    ap.add_argument("--clip", help="an audio file to transcribe instead of a Kokoro sentence")
    args = ap.parse_args(argv)

    if args.clip:
        try:
            with open(args.clip, "rb") as f:
                audio = f.read()
        except OSError as e:
            print(f"Couldn't read {args.clip}: {e}")
            return 0
    else:
        audio = _kokoro_clip()
        if audio is None:
            print("The local Kokoro voice isn't running, so there's no sentence to time.")
            print("Record a 5-second sentence (a phone voice memo works) and run:")
            print("    python stt_timing.py --clip my-sentence.m4a")
            return 0

    device = stt.pick_device(os.environ.get("DND_STT_DEVICE"), _kokoro_provider())
    print(f"Loading {stt.model_name()} on the {device.upper()}…")
    st = stt.load(device=device)
    if not st.get("on"):
        print(f"Speech-to-text is off: {st.get('reason') or 'it did not load'}")
        print("Install it with: pip install faster-whisper")
        return 0
    used = getattr(stt, "_device", None) or device
    if used != device:
        print(f"The {device.upper()} didn't work here, so this times the {used.upper()} "
              "(the display does the same).")

    full = getattr(stt, "transcribe_full", None)
    times, said = [], ""
    for i in range(RUNS):
        t0 = time.monotonic()
        try:
            if full:
                r = full(audio, None, budget=60.0)
            else:
                r = {"text": stt.transcribe(audio), "seconds": time.monotonic() - t0, "audio_seconds": 0}
        except Exception as e:
            print(f"Transcription failed: {type(e).__name__}: {e}")
            return 0
        secs = float(r.get("seconds") or (time.monotonic() - t0))
        a = float(r.get("audio_seconds") or 0)
        # Like the display's slow rule: a clip under 5 s counts as it is
        # (Whisper's fixed cost would make scaling it up look too slow).
        per5 = secs * 5 / a if a >= 5 else secs
        times.append(per5)
        said = r.get("text", "")
        extra = f" for {a:.1f} s of speech ≈ {per5:.1f} s per 5 s sentence" if a >= 5 else (
            f" for {a:.1f} s of speech" if a else "")
        print(f"  run {i + 1}: {secs:.2f} s{extra}")
    best = sorted(times)[len(times) // 2]
    print(f'Heard: "{said}"')
    verdict = "PASS" if best <= TARGET_S * 1.25 else "FAIL"
    print(f"{verdict}: median {best:.1f} s per 5 s sentence (target about {TARGET_S:.0f} s)")
    if verdict == "FAIL":
        if used == "cuda":
            print("Try DND_STT_MODEL=base.en (faster, a little less accurate).")
        elif used != device:
            print("Try DND_STT_MODEL=base.en (faster, a little less accurate). The GPU needs the "
                  "CUDA 12 libraries (cuBLAS, cuDNN) installed to help.")
        else:
            print("Try DND_STT_MODEL=base.en (faster, a little less accurate), or a GPU with DND_STT_DEVICE=cuda.")
    _display_timings()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
