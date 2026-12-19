"""Ovoz: nutqni matnga (STT) va matnni nutqqa (TTS) aylantirish; nomzod yuborgan fayllarni (rezyume) o'qish."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from . import prompts
from .llm import LLM, LLMError
from .llm_errors import owner_paused
from .schemas import FileDigest
from .settings import Settings

log = logging.getLogger("recruiter.media")

AUDIO_MIME = {".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".mp3": "audio/mpeg",
              ".m4a": "audio/mp4", ".wav": "audio/wav", ".mp4": "video/mp4", ".webm": "video/webm"}
IMAGE_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
              ".gif": "image/gif"}
MAX_FILE_BYTES = 15 * 1024 * 1024

_whisper_model = None

# 2.5.0: bir xil fayl/ovoz qayta kelsa (nomzod rezyumeni ikki marta yuborsa, xabar qayta ishlansa) — AI'ga qayta
# yubormaymiz, avvalgi natijani olamiz. Kalit — fayl mazmunining sha256 xeshi.
CACHE_PREFIX = "mcache:"


def file_hash(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _cache_get(db, kind: str, digest: str | None):
    if db is None or not digest:
        return None
    try:
        return db.kv_get(f"{CACHE_PREFIX}{kind}:{digest}")
    except Exception:  # noqa: BLE001
        return None


def _cache_set(db, kind: str, digest: str | None, value: str) -> None:
    if db is None or not digest or not value:
        return
    try:
        db.kv_set(f"{CACHE_PREFIX}{kind}:{digest}", value)
    except Exception:  # noqa: BLE001
        log.debug("Kesh yozilmadi", exc_info=True)


def transcriber_mode(settings: Settings) -> str:
    # "auto": Gemini kaliti bo'lsa — gemini (o'zbek nutqini eng yaxshi taniydi), aks holda — none.
    # Lokal Whisper faqat aniq tanlanganda (TRANSCRIBER=whisper): u modelni diskka yuklaydi va o'zbekchada sifati o'rtacha.
    mode = settings.transcriber
    if mode != "auto":
        return mode
    return "gemini" if (settings.gemini_api_key or settings.refresh_gemini_key()) else "none"


# Gemini to'g'ridan-to'g'ri qabul qiladigan audio turlari; qolganlari (brauzerdagi webm va h.k.) WAV ga o'giriladi
GEMINI_AUDIO = {".ogg", ".oga", ".opus", ".mp3", ".wav", ".flac", ".aac", ".m4a"}


def ffmpeg_exe() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _ffmpeg(args: list[str], data: bytes | None = None) -> bytes:
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args],
                       input=data, capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg: {r.stderr.decode(errors='ignore')[:300]}")
    return r.stdout


def to_wav16k(path: Path) -> bytes:
    """Istalgan audio/video faylni 16 kHz mono WAV ga o'giradi (nutqni tanish uchun yetarli, hajmi kichik)."""
    return _ffmpeg(["-i", str(path), "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"])


def _record(db, model: str, purpose: str, data: dict, seconds: float = 0) -> None:
    """Xarajat hisobiga yozadi (panelda: AI xarajati → ovoz). Yozilmasa ham ish to'xtamaydi."""
    if db is None:
        return
    try:
        from .pricing import usage_parts
        u = usage_parts(data.get("usageMetadata"))
        db.add_usage(model, purpose, u["inp"], u["out"], u["cached"], 0, audio_in=u["audio_in"],
                     audio_out=u["audio_out"], seconds=round(seconds))
    except Exception:  # noqa: BLE001
        log.warning("%s xarajati yozilmadi", purpose, exc_info=True)


def over_budget(settings: Settings, db) -> bool:
    """Kunlik AI xarajati chegarasi to'lganmi (Sozlamalar → AI). To'lsa — Gemini ovoz so'rovlari yuborilmaydi."""
    limit = float(getattr(settings, "daily_budget_usd", 0) or 0)
    if limit <= 0 or db is None:
        return False
    try:
        from .budget import spent_on, utc_day
        return spent_on(db, utc_day()) >= limit
    except Exception:  # noqa: BLE001
        return False


async def transcribe(settings: Settings, path: Path, db=None) -> str | None:
    """Ovozni matnga o'giradi. Imkon bo'lmasa None qaytaradi (agent nomzoddan yozib yuborishni so'raydi).
    db — berilsa, Gemini xarajati hisobga yoziladi."""
    if owner_paused(db):   # 2.6.5: AI pauzada — ovoz matnga o'girilmaydi (fayl saqlanadi)
        log.info("Ovoz matnga o'girilmadi: AI pauzada")
        return None
    mode = transcriber_mode(settings)
    digest = file_hash(path) if db is not None else None
    cached = _cache_get(db, "stt", digest)
    if cached:
        return cached
    if mode == "gemini" and over_budget(settings, db):
        log.warning("Ovoz matnga o'girilmadi: kunlik AI xarajati chegarasi to'lgan")
        return None
    text = None
    try:
        if mode == "gemini":
            text = await _gemini(settings, path, db)
        elif mode == "whisper":
            text = await asyncio.to_thread(_whisper, settings.whisper_model, path)
    except Exception:  # noqa: BLE001
        log.exception("Transkripsiya xatosi (%s)", mode)
        return None
    _cache_set(db, "stt", digest, text or "")
    return text


async def _gemini(settings: Settings, path: Path, db=None) -> str | None:
    import httpx

    if path.suffix.lower() in GEMINI_AUDIO:
        mime, raw = AUDIO_MIME.get(path.suffix.lower(), "audio/ogg"), path.read_bytes()
    else:
        mime, raw = "audio/wav", await asyncio.to_thread(to_wav16k, path)
    body = {"contents": [{"parts": [
        {"inline_data": {"mime_type": mime, "data": base64.b64encode(raw).decode()}},
        {"text": "Bu audio yozuvni so'zma-so'z, asl tilida (o'zbek yoki rus) matnga aylantir. "
                 "O'zbek nutqini lotin yozuvida yoz. Faqat matnni qaytar, izohsiz. "
                 "Agar audioda nutq bo'lmasa yoki tushunarsiz bo'lsa, faqat [nutq yo'q] deb yoz."}]}],
        "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}}}
    key = settings.gemini_api_key or settings.refresh_gemini_key() or ""
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
    async with httpx.AsyncClient(timeout=120) as client:
        for model in dict.fromkeys([settings.gemini_model, settings.fast_model, settings.model]):
            r = await client.post(url.format(model), json=body, headers={"x-goog-api-key": key})
            if r.status_code == 400 and "think" in r.text.lower():
                body.pop("generationConfig", None)
                r = await client.post(url.format(model), json=body, headers={"x-goog-api-key": key})
            if r.status_code == 200:
                break
            log.error("Gemini STT %s (%s): %s", r.status_code, model, r.text[:300])
            if r.status_code not in (404, 429, 500, 502, 503, 504):
                return None
        else:
            return None
    data = r.json()
    _record(db, model, "stt", data)
    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    text = " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text or "[nutq yo'q]" in text.lower():
        return None
    return text


# ============================================================ matn → nutq (TTS)
TTS_FALLBACKS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-2.5-flash-preview-tts")
# Gemini TTS ovozlari: (jins, uslub). Panel tilga o'giradi. Uslub — Google hujjatidagi tavsif.
VOICES: dict[str, tuple[str, str]] = {
    "Kore": ("f", "firm"), "Sulafat": ("f", "warm"), "Aoede": ("f", "breezy"), "Despina": ("f", "smooth"),
    "Erinome": ("f", "clear"), "Leda": ("f", "youthful"), "Zephyr": ("f", "bright"), "Autonoe": ("f", "bright"),
    "Callirrhoe": ("f", "easy"), "Laomedeia": ("f", "upbeat"), "Achernar": ("f", "soft"), "Gacrux": ("f", "mature"),
    "Pulcherrima": ("f", "forward"), "Vindemiatrix": ("f", "gentle"),
    "Charon": ("m", "informative"), "Achird": ("m", "friendly"), "Puck": ("m", "upbeat"), "Orus": ("m", "firm"),
    "Iapetus": ("m", "clear"), "Algieba": ("m", "smooth"), "Schedar": ("m", "even"), "Alnilam": ("m", "firm"),
    "Rasalgethi": ("m", "informative"), "Sadaltager": ("m", "knowledgeable"), "Umbriel": ("m", "easy"),
    "Zubenelgenubi": ("m", "casual"), "Sadachbia": ("m", "lively"), "Fenrir": ("m", "excitable"),
    "Enceladus": ("m", "breathy"), "Algenib": ("m", "gravelly"),
}
MAX_TTS_CHARS = 1500
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
# Bepul tarifda TTS limiti kichik: limiti tugagan model bir muddat chetlab o'tiladi (har safar urinib vaqt yo'qotmaslik)
_tts_cooldown: dict[str, float] = {}


def speech_text(text: str) -> str:
    """Matnni ovozga tayyorlaydi: emoji, markdown belgilari va havolalarni olib tashlaydi."""
    t = _EMOJI.sub("", text)
    t = re.sub(r"https?://\S+", "havola", t)
    t = re.sub(r"[*_#`~>|]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{2,}", "\n", t).strip()
    return t[:MAX_TTS_CHARS]


async def _eleven_voice(settings: Settings, text: str, db, gender: str = "f",
                       speed: float = 1.0) -> tuple[bytes, int] | None:
    """3.2.0: ElevenLabs kaliti ulangan bo'lsa — barcha ovozli javoblar (Telegram, panel, jonli suhbat) shu ovozda.
    Ovoz tanlanmagan bo'lsa, agent jinsiga mos birinchi ovoz avtomatik olinadi. Rahbar Sozlamalar → Qo'ng'iroqlar'da
    o'chirib qo'yishi mumkin. Kalit yoki tarmoq bo'lmasa None (keyin odatdagi Gemini ovozi ishlatiladi)."""
    try:
        from .phone.book import PhoneBook
        from .phone.eleven import ElevenClient, PhoneError
        book = PhoneBook(db, settings.workspace_dir)
        cfg = book.settings()
        key = book.api_key() if cfg.get("eleven_voice", True) else ""
    except Exception:  # noqa: BLE001  — telefon sozlanmagan / eski baza
        return None
    if not key:
        return None
    client = ElevenClient(key, timeout=40)
    vid = str(cfg.get("voice_id") or "")
    if not vid:
        vid = await _eleven_auto_voice(book, client, gender)
        if not vid:
            return None
    try:
        pcm = await client.tts(vid, text, speed=speed)
    except PhoneError as e:
        log.warning("ElevenLabs ovozi yaratilmadi (%s) — Gemini ovoziga o'tamiz", e.code)
        return None
    if not pcm:
        return None
    return polish_pcm(pcm, 24000), 24000


async def _eleven_auto_voice(book, client, gender: str) -> str:
    """Jinsga mos ElevenLabs ovozi (bir marta so'raladi va eslab qolinadi)."""
    key = f"auto_voice_{'m' if gender == 'm' else 'f'}"
    vid = str(book.state().get(key) or "")
    if vid:
        return vid
    try:
        voices = await client.voices(page_size=50)
    except Exception as e:  # noqa: BLE001
        log.warning("ElevenLabs ovozlar ro'yxati olinmadi: %s", e)
        return ""
    want = "male" if gender == "m" else "female"
    pick = next((v for v in voices if v.get("gender") == want), None) or (voices[0] if voices else None)
    if not pick:
        return ""
    book.set_state(**{key: pick["voice_id"]})
    return pick["voice_id"]


_tts_no_lang: set[str] = set()       # til kodini qabul qilmagan TTS modellari (shu ishga tushirishda)
_UZ_CYR = re.compile(r"[ўқғҳЎҚҒҲ]")
_CYR = re.compile(r"[А-Яа-яЁё]")
_UZ_LAT = re.compile(r"[oOgG][ʻʼ'‘’`]|\b(?:va|bilan|uchun|siz|sizga|men|biz|bu|shu|yoki|emas|kerak|bo'yicha|"
                     r"assalomu|rahmat|xayr|kompaniya|ishga|qanday|qachon|nima|ertaga|bugun)\b", re.IGNORECASE)


def tts_language(text: str) -> str:
    """3.12.0: ovozga ketadigan matn tili (BCP-47) — o'zbekcha bo'lsa «uz-UZ», ruscha «ru-RU»; aniq bo'lmasa ''."""
    if _UZ_CYR.search(text):
        return "uz-UZ"
    if _CYR.search(text):
        return "ru-RU"
    if len(_UZ_LAT.findall(text)) >= 1:
        return "uz-UZ"
    return ""


async def synthesize(settings: Settings, text: str, voice: str = "Kore", db=None,
                     speed: str | None = None) -> tuple[bytes, int] | None:
    """Gemini TTS: matn → (PCM 16-bit mono, chastota). Bo'lmasa None (agent matn bilan javob beradi).
    db — berilsa, Gemini xarajati hisobga yoziladi.
    speed — 3.13.0: «slow» | «normal» | «fast» (None — odatiy, masalan qo'llanma ovozi). ElevenLabs'da API'ning
    o'zi tezlatadi; Gemini ovozida uzun jimliklar qisqartiriladi va ovoz tembri o'zgarmasdan tezlatiladi."""
    from . import tempo
    sp_name = tempo.speed_name(speed) if speed else "normal"
    sp = tempo.SPEEDS[sp_name]
    import httpx

    if owner_paused(db):   # 2.6.5: AI pauzada — ovoz yaratilmaydi
        return None
    text = speech_text(text)
    if not text:
        return None
    from . import pronounce                       # 3.12.0: nomlarni to'g'ri aytish (faqat ovozda)
    text = pronounce.apply(text, pronounce.items(getattr(settings, "workspace", None)))
    gender = VOICES.get(voice, ("f", ""))[0]
    if db is not None and (got := await _eleven_voice(settings, text, db, gender, sp)):   # 2.12.0, 3.2.0
        return got
    key = settings.gemini_api_key or settings.refresh_gemini_key()
    if not key:
        return None
    if over_budget(settings, db):
        log.warning("Ovozli javob yaratilmadi (matn yuboriladi): kunlik AI xarajati chegarasi to'lgan")
        return None
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice if voice in VOICES else "Kore"}}}}}
    lang = tts_language(text)                     # 3.12.0: til ko'rsatmasi — o'zbekcha matn o'zbekcha o'qilsin
    # Odatda 3–8 s; yuklamada model "osilib" qolishi kuzatildi — 35 s dan keyin keyingi modelga o'tamiz
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=10)) as client:
        for model in dict.fromkeys([settings.tts_model, *TTS_FALLBACKS]):
            t0 = time.monotonic()
            if _tts_cooldown.get(model, 0) > t0:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                if lang and model not in _tts_no_lang:
                    with_lang = {**body, "generationConfig": {**body["generationConfig"], "speechConfig": {
                        **body["generationConfig"]["speechConfig"], "languageCode": lang}}}
                    r = await client.post(url, json=with_lang, headers={"x-goog-api-key": key})
                    if r.status_code == 400:      # model til kodini qabul qilmadi — usiz qayta so'raymiz
                        log.warning("TTS %s: til kodi (%s) qabul qilinmadi — usiz", model, lang)
                        _tts_no_lang.add(model)
                        r = await client.post(url, json=body, headers={"x-goog-api-key": key})
                else:
                    r = await client.post(url, json=body, headers={"x-goog-api-key": key})
            except httpx.HTTPError as e:
                log.warning("TTS %s javob bermadi (%s) — keyingi modelga o'tamiz", model, type(e).__name__)
                continue
            if r.status_code == 200:
                try:
                    next(p for p in r.json()["candidates"][0]["content"]["parts"] if "inlineData" in p)
                except (KeyError, IndexError, StopIteration):
                    log.warning("TTS %s: javobda audio yo'q", model)
                    continue
                try:
                    parts = [p["inlineData"] for p in r.json()["candidates"][0]["content"]["parts"] if "inlineData" in p]
                    pcm, rate = b"", 24000
                    for inline in parts:          # javob bir nechta bo'lakda kelishi mumkin
                        chunk, rate = decode_audio(base64.b64decode(inline["data"]), inline.get("mimeType", ""))
                        pcm += chunk
                    raw_seconds = len(pcm) / 2 / rate
                    if speed:                     # 3.13.0: gapirish tezligi (Gemini TTS'da parametr yo'q)
                        pcm = tempo.shorten_pauses(pcm, rate, tempo.MAX_PAUSE_MS[sp_name])
                        pcm = tempo.stretch(pcm, rate, sp)
                    pcm = polish_pcm(pcm, rate)
                except Exception as e:  # noqa: BLE001
                    log.warning("TTS %s: audio o'qilmadi (%s)", model, e)
                    continue
                _record(db, model, "tts", r.json(), raw_seconds)
                log.info("TTS %s: %.1f s audio, %.1f s (%s)", model, len(pcm) / 2 / rate, time.monotonic() - t0,
                         parts[0].get("mimeType", "") if parts else "")
                return pcm, rate
            if r.status_code == 429:   # kunlik limit — 1 soat, daqiqalik — 1 daqiqa chetlab o'tamiz
                daily = "PerDay" in r.text or "per day" in r.text.lower() or "quota" in r.text.lower()
                _tts_cooldown[model] = t0 + (3600 if daily else 60)
                log.warning("TTS %s limiti tugadi — %s keyingi modelga o'tamiz", model, "1 soat" if daily else "1 daqiqa")
                continue
            log.warning("TTS %s → %s: %s", model, r.status_code, r.text[:200])
            if r.status_code in (401, 403):
                return None
    return None


def wav_to_pcm(data: bytes) -> tuple[bytes, int] | None:
    """WAV fayldan faqat ovoz qismini (data bo'lagi) ajratadi. Sarlavha va oxiridagi metadata (LIST va h.k.)
    ovoz sifatida o'qilmasligi kerak — aks holda boshida "chirt", oxirida shovqin eshitiladi.
    16-bit mono bo'lmasa — None (ffmpeg bilan o'giriladi)."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    pos, rate, fmt_ok, pcm = 12, 24000, False, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "little")
        body = pos + 8
        if cid == b"fmt ":
            fmt_tag, ch, rate = (int.from_bytes(data[body:body + 2], "little"),
                                 int.from_bytes(data[body + 2:body + 4], "little"),
                                 int.from_bytes(data[body + 4:body + 8], "little"))
            bits = int.from_bytes(data[body + 14:body + 16], "little")
            fmt_ok = fmt_tag in (1, 0xFFFE) and ch == 1 and bits == 16
        elif cid == b"data":
            end = len(data) if size in (0, 0xFFFFFFFF) else min(len(data), body + size)
            pcm = data[body:end]
            break
        pos = body + size + (size & 1)
    if pcm is None or not fmt_ok:
        return None
    return pcm[: len(pcm) - len(pcm) % 2], rate


def decode_audio(data: bytes, mime: str = "") -> tuple[bytes, int]:
    """Gemini qaytargan audio → (PCM 16-bit mono LE, chastota).
    Gemini 3.x TTS ko'pincha to'liq WAV fayl (audio/wav) qaytaradi, eski modellar — xom PCM (audio/L16;rate=24000)."""
    m = re.search(r"rate=(\d+)", mime or "")
    if data[:4] == b"RIFF":
        got = wav_to_pcm(data)
        if got:
            return got
    elif not mime or re.search(r"l16|pcm|raw", mime, re.I):
        return data[: len(data) - len(data) % 2], int(m.group(1)) if m else 24000
    # boshqa format (wav 24-bit, mp3, ogg...) — ffmpeg orqali
    with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as f:
        f.write(data)
    try:
        return _ffmpeg(["-i", f.name, "-ac", "1", "-ar", "24000", "-f", "s16le", "pipe:1"]), 24000
    finally:
        Path(f.name).unlink(missing_ok=True)


def polish_pcm(pcm: bytes, rate: int, *, fade_ms: int = 30, tail_ms: int = 150) -> bytes:
    """Ovozli javob oxiri toza bo'lsin: uzun jimlik qisqartiriladi, qisqa so'nish (fade) va 150 ms jimlik qo'shiladi
    (Opus kodlovchisi oxirgi bo'lakni keskin kesmaydi — "chirt" eshitilmaydi)."""
    import numpy as np
    a = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32)
    if a.size == 0:
        return b""
    loud = np.flatnonzero(np.abs(a) > 200)            # ~ -44 dBFS dan baland namunalar
    if loud.size:
        a = a[: min(a.size, loud[-1] + int(rate * 0.25))]   # nutqdan keyin 250 ms dan ortiq jimlik kerak emas
    n = min(a.size, rate * fade_ms // 1000)
    if n:
        a[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    k = min(a.size, rate * 5 // 1000)                   # boshida 5 ms ochilish
    if k:
        a[:k] *= np.linspace(0.0, 1.0, k, dtype=np.float32)
    out = np.clip(a, -32768, 32767).astype("<i2").tobytes()
    return out + b"\0" * (rate * tail_ms // 1000 * 2)


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def pcm_to_ogg_opus(pcm: bytes, rate: int) -> bytes:
    """Telegram ovozli xabari formati: OGG/Opus, mono, 48 kHz."""
    return _ffmpeg(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
                    "-c:a", "libopus", "-b:a", "32k", "-ar", "48000", "-application", "voip", "-f", "ogg", "pipe:1"], pcm)


def pcm_seconds(pcm: bytes, rate: int) -> float:
    return len(pcm) / 2 / rate


def _decode_wav16k(path: Path) -> "object":
    import imageio_ffmpeg
    import numpy as np

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "a.wav"
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(path), "-ac", "1", "-ar", "16000", str(out)], check=True)
        with wave.open(str(out), "rb") as w:
            frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, np.int16).astype(np.float32) / 32768.0


def _whisper(model_name: str, path: Path) -> str | None:
    global _whisper_model
    from faster_whisper import WhisperModel

    if _whisper_model is None:
        _whisper_model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = _whisper_model.transcribe(_decode_wav16k(path), language="uz", vad_filter=True,
                                            condition_on_previous_text=False)
    text = " ".join(s.text.strip() for s in segments).strip()
    return text or None


def _docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


async def digest_file(llm: LLM, path: Path, filename: str) -> str:
    """Rezyume va boshqa fayllarni HR uchun qisqa matnga aylantiradi."""
    ext = path.suffix.lower()
    if path.stat().st_size > MAX_FILE_BYTES:
        return f"[Nomzod fayl yubordi: {filename} — hajmi katta, o'qilmadi]"
    content: list[dict]
    if ext == ".pdf":
        content = [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                   "data": base64.b64encode(path.read_bytes()).decode()}}]
    elif ext in IMAGE_MIME:
        content = [{"type": "image", "source": {"type": "base64", "media_type": IMAGE_MIME[ext],
                                                "data": base64.b64encode(path.read_bytes()).decode()}}]
    elif ext == ".docx":
        content = [{"type": "text", "text": f"Fayl matni:\n{_docx_text(path)[:30000]}"}]
    elif ext in (".txt", ".md"):
        content = [{"type": "text", "text": f"Fayl matni:\n{path.read_text(encoding='utf-8', errors='ignore')[:30000]}"}]
    else:
        return f"[Nomzod fayl yubordi: {filename} — bu turdagi faylni o'qib bo'lmaydi]"
    db = getattr(llm, "db", None)
    digest = file_hash(path) if db is not None else None
    cached = _cache_get(db, "file", digest)
    if cached:
        return cached.replace("{filename}", filename)
    content.append({"type": "text", "text": f"Fayl nomi: {filename}. Mazmunini HR uchun qisqa yoz."})
    try:
        out = await llm.parse(system=prompts.file_digest_system(), messages=[{"role": "user", "content": content}],
                              schema=FileDigest, purpose="file", effort="low", max_tokens=3000)
    except LLMError:
        log.exception("Fayl o'qilmadi")
        return f"[Nomzod fayl yubordi: {filename} — o'qishda xato]"
    kind = "rezyume" if out.is_resume else "fayl"
    body = out.text.strip()
    _cache_set(db, "file", digest, f"[Nomzod {kind} yubordi: {{filename}}]\n{body}")
    return f"[Nomzod {kind} yubordi: {filename}]\n{body}"
