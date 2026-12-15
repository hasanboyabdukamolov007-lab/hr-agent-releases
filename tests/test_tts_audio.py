"""Ovozli javob: Gemini TTS qaytargan WAV fayl to'g'ri o'qiladi (sarlavha va oxiridagi metadata shovqin bo'lmaydi).

Gemini 3.x TTS to'liq WAV (audio/wav) qaytaradi: boshida sarlavha, oxirida metadata bloki. Ilgari butun fayl
xom PCM deb o'qilgani uchun ovoz oxirida qattiq "shovqin" eshitilardi.
"""
from __future__ import annotations

import io
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import media  # noqa: E402

RATE = 24000


def _speech(sec: float = 1.0) -> bytes:
    t = np.arange(int(RATE * sec)) / RATE
    return (np.sin(2 * np.pi * 220 * t) * 8000 * np.exp(-((t - sec / 2) ** 2) / 0.05)).astype("<i2").tobytes()


def _wav(pcm: bytes, rate: int = RATE, meta: bool = True) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    data = buf.getvalue()
    if meta:
        junk = bytes(np.random.default_rng(7).integers(0, 256, 396, dtype=np.uint8))
        data += b"LIST" + (400).to_bytes(4, "little") + b"INFO" + junk
    return data


def _tail(pcm: bytes, ms: int = 60) -> float:
    a = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], "<i2").astype(np.float32) / 32768
    return float(np.abs(a[-int(RATE * ms / 1000):]).max())


def test_wav_header_and_metadata_are_not_played():
    speech = _speech()
    pcm, rate = media.decode_audio(_wav(speech), "audio/wav")
    assert rate == RATE and pcm == speech


def test_wav_rate_is_taken_from_header():
    pcm, rate = media.decode_audio(_wav(_speech(0.3), rate=16000, meta=False), "audio/wav")
    assert rate == 16000 and len(pcm) == int(RATE * 0.3) * 2


def test_raw_l16_still_supported():
    speech = _speech(0.5)
    assert media.decode_audio(speech, "audio/L16;codec=pcm;rate=24000") == (speech, 24000)


def test_voice_note_ends_clean():
    pcm, rate = media.decode_audio(_wav(_speech()), "audio/wav")
    out = media.polish_pcm(pcm, rate)
    assert _tail(out) == 0.0
    ogg = media.pcm_to_ogg_opus(out, rate)
    dec = media._ffmpeg(["-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"], ogg)
    assert _tail(dec, 100) < 0.01


def test_polish_trims_long_silence():
    pcm = _speech(0.4) + b"\0" * (RATE * 2 * 3)          # 3 s jimlik
    out = media.polish_pcm(pcm, RATE)
    assert len(out) / 2 / RATE < 0.4 + 0.25 + 0.15 + 0.01
