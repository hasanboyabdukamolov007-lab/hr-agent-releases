"""Panel ichidagi rahbar ↔ agent suhbati: matn, ovozli savol (mikrofon) va ovozli javob.

Telegramdagi rahbar suhbati bilan bir xil "miya" (AdminAgent) ishlatiladi; panel foydalanuvchisining tarixi
alohida saqlanadi. Ovoz fayllari ish joyining data/panel_audio papkasida turadi va faqat egasiga beriladi.
"""
from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from . import media, reports
from .admin import owner_wants_voice
from .db import now_iso

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger(__name__)

MAX_LOG = 200                      # panelda saqlanadigan xabarlar soni
MAX_AUDIO_BYTES = 12 * 1024 * 1024  # ~6 daqiqa 16 kHz WAV
MAX_TEXT = 4000
AUDIO_TYPES = {"audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav", "audio/ogg": ".ogg",
               "audio/webm": ".webm", "audio/mp4": ".m4a", "audio/mpeg": ".mp3"}
AUDIO_MIME = {".wav": "audio/wav", ".ogg": "audio/ogg", ".webm": "audio/webm", ".m4a": "audio/mp4",
              ".mp3": "audio/mpeg"}
_NAME = re.compile(r"^(\d+)-[0-9a-f]{16}-[au]\.(wav|ogg|webm|m4a|mp3)$")


class ChatError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato (kod: i18n kaliti)."""


def log_key(uid: int | str) -> str:
    return f"panel_chat:{uid}"


def owner_key(uid: int | str) -> str:
    return f"panel:{uid}"


def audio_dir(rec: "Recruiter") -> Path:
    d = rec.settings.data_dir / "panel_audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _new_name(uid: int | str, kind: str, ext: str) -> str:
    return f"{int(uid)}-{uuid.uuid4().hex[:16]}-{kind}{ext}"


def audio_path(rec: "Recruiter", uid: int | str, name: str) -> Path | None:
    """Fayl nomi tekshiriladi: faqat shu foydalanuvchining panel ovozi (yo'l o'tkazib yuborish yo'q)."""
    m = _NAME.match(name or "")
    if not m or m.group(1) != str(int(uid)):
        return None
    p = audio_dir(rec) / name
    return p if p.is_file() else None


def history(rec: "Recruiter", uid: int | str) -> list[dict]:
    return rec.db.kv_get(log_key(uid), [])


def _save(rec: "Recruiter", uid: int | str, log_: list[dict]) -> None:
    keep, drop = log_[-MAX_LOG:], log_[:-MAX_LOG]
    rec.db.kv_set(log_key(uid), keep)
    for m in drop:                 # eski xabarlar bilan ularning ovozi ham o'chadi
        if m.get("audio"):
            (audio_dir(rec) / m["audio"]).unlink(missing_ok=True)


def _append(rec: "Recruiter", uid: int | str, msg: dict) -> dict:
    log_ = history(rec, uid)
    msg = {"id": (log_[-1]["id"] + 1) if log_ else 1, "at": now_iso(), **msg}
    log_.append(msg)
    _save(rec, uid, log_)
    return msg


def _update(rec: "Recruiter", uid: int | str, mid: int, **fields) -> dict | None:
    log_ = history(rec, uid)
    for m in log_:
        if m["id"] == mid:
            m.update(fields)
            _save(rec, uid, log_)
            return m
    return None


def file_links(rec: "Recruiter", files: list) -> list[dict]:
    base = rec.settings.reports_dir.resolve()
    return [{"name": Path(p).name, "url": f"/api/reports/{Path(p).name}"} for p in files
            if Path(p).resolve().parent == base]


async def speak(rec: "Recruiter", uid: int | str, text: str) -> str | None:
    """Javob matnini ovozga aylantiradi (Telegramdagi bilan bir xil ovoz). → fayl nomi yoki None."""
    spoken = reports.speakable(text)
    if not spoken:
        return None
    try:
        res = await media.synthesize(rec.settings, spoken, rec.cfg.company.voice.voice, rec.db)
    except Exception:  # noqa: BLE001
        log.exception("Panel: ovozli javob yaratilmadi")
        return None
    if res is None:
        return None
    name = _new_name(uid, "a", ".wav")
    (audio_dir(rec) / name).write_bytes(media.pcm_to_wav(*res))
    return name


async def ask(rec: "Recruiter", uid: int | str, text: str, *, spoke: bool = False,
              user_audio: str | None = None) -> dict:
    """Rahbar xabari → agent javobi (kerak bo'lsa ovoz bilan). Ikkala xabar ham tarixga yoziladi."""
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        raise ChatError("chat_empty")
    user_msg = _append(rec, uid, {"role": "user", "text": text, "audio": user_audio, "spoke": spoke})
    reply = await rec.admin.handle(owner_key(uid), text)
    asked = bool(getattr(reply, "voice", False))
    audio, voice_error = None, False
    if owner_wants_voice(rec.cfg.company.voice.owner, asked=asked, spoke=spoke):
        audio = await speak(rec, uid, reply.text)
        voice_error = audio is None
    agent_msg = _append(rec, uid, {"role": "agent", "text": reply.text, "files": file_links(rec, reply.files),
                                   "audio": audio, "voice_error": voice_error})
    return {"user": user_msg, "agent": agent_msg}


async def ask_voice(rec: "Recruiter", uid: int | str, data: bytes, content_type: str) -> dict:
    """Mikrofondan yozilgan ovozli savol: saqlanadi, matnga o'giriladi, so'ng ask()."""
    if not data:
        raise ChatError("chat_audio_empty")
    if len(data) > MAX_AUDIO_BYTES:
        raise ChatError("chat_audio_big")
    ext = AUDIO_TYPES.get((content_type or "").split(";")[0].strip().lower())
    if not ext:
        raise ChatError("chat_audio_type")
    name = _new_name(uid, "u", ext)
    path = audio_dir(rec) / name
    path.write_bytes(data)
    text = await media.transcribe(rec.settings, path, rec.db)
    if not text:
        path.unlink(missing_ok=True)
        raise ChatError("chat_stt_failed")
    return await ask(rec, uid, text, spoke=True, user_audio=name)


async def speak_message(rec: "Recruiter", uid: int | str, mid: int) -> dict:
    """Agent xabarini talab bo'yicha ovozga aylantirish ("tinglash" tugmasi)."""
    msg = next((m for m in history(rec, uid) if m["id"] == mid and m["role"] == "agent"), None)
    if msg is None:
        raise ChatError("not_found")
    if msg.get("audio") and audio_path(rec, uid, msg["audio"]):
        return msg
    name = await speak(rec, uid, msg["text"])
    if name is None:
        raise ChatError("chat_tts_failed")
    return _update(rec, uid, mid, audio=name, voice_error=False) or msg


def clear(rec: "Recruiter", uid: int | str) -> None:
    """Panel suhbatini va agentning shu suhbat xotirasini tozalaydi."""
    for m in history(rec, uid):
        if m.get("audio"):
            (audio_dir(rec) / m["audio"]).unlink(missing_ok=True)
    rec.db.kv_set(log_key(uid), [])
    rec.db.kv_set(f"admin_history:{owner_key(uid)}", [])


def public(msg: dict) -> dict:
    """Brauzerga beriladigan ko'rinish (ovoz fayli — URL)."""
    out = {k: msg.get(k) for k in ("id", "role", "text", "at", "spoke", "voice_error")}
    out["files"] = msg.get("files") or []
    out["audio"] = f"/api/chat/audio/{msg['audio']}" if msg.get("audio") else None
    return out
