"""The narrator voice picker's data and previews (plan S10; spec D31, AC16).

GET /voices                 the local Kokoro voices (single voices only: no
                            blends, no Gemini NPC voices), default bm_lewis.
GET /voices/<id>/preview    the TV picker's preview line read in that voice,
                            as a WAV. Kokoro runs inside the game
                            (start_talecast.py), so when it isn't running the
                            answer is a 503 that says so.

Previews are cached per app in memory: a voice is synthesized once. A 503 is
never cached, so the voice plays as soon as the game is started.
"""
import struct
import threading

from flask import Blueprint, Response, current_app, jsonify
from flask_login import current_user

from . import game

bp = Blueprint("voices", __name__, url_prefix="/voices")

DOWN_TEXT = "Start the game (start_talecast.py) to hear voices."
RATE = 24000          # Kokoro's L16 PCM: 24 kHz, 16-bit, mono
BITS = 16
CHANNELS = 1

_lock = threading.Lock()


@bp.before_request
def _guard():
    if not current_user.is_authenticated:
        from .auth import login_manager
        return login_manager.unauthorized()
    return None


def wav_from_pcm(pcm: bytes, rate: int = RATE, bits: int = BITS, channels: int = CHANNELS) -> bytes:
    """A 44-byte PCM WAV header followed by the samples."""
    align = channels * bits // 8
    header = struct.pack("<4sI4s4sIHHIIHH4sI",
                         b"RIFF", 36 + len(pcm), b"WAVE",
                         b"fmt ", 16, 1, channels, rate, rate * align, align, bits,
                         b"data", len(pcm))
    return header + pcm


def _cache() -> dict:
    return current_app.extensions.setdefault("talecast_voice_previews", {})


@bp.get("")
def index():
    voices = game.kokoro_voices()
    return jsonify({"default": game.DEFAULT_NARRATOR,
                    "voices": [{"id": vid, "label": label} for vid, label in voices.items()]})


@bp.get("/<voice>/preview")
def preview(voice):
    if voice not in game.kokoro_voices():
        return Response("No such narrator voice.", status=404, mimetype="text/plain")
    cache = _cache()
    with _lock:
        wav = cache.get(voice)
    if wav is None:
        try:
            pcm = game.kokoro_synthesize(game.PREVIEW_LINE, voice)
        except game.tts_error():
            return Response(DOWN_TEXT, status=503, mimetype="text/plain")
        if not pcm:
            return Response(DOWN_TEXT, status=503, mimetype="text/plain")
        wav = wav_from_pcm(pcm)
        with _lock:
            cache[voice] = wav
    resp = Response(wav, mimetype="audio/wav")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp
