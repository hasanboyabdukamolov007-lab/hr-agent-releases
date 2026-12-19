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
from .admin import HISTORY_TURNS, owner_wants_voice
from .db import now_iso
from .llm import LLMError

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
    if not spoken or rec.paused:   # 2.6.5: AI pauzada — ovoz yaratilmaydi
        return None
    try:
        res = await media.synthesize(rec.settings, spoken, rec.cfg.company.voice.voice, rec.db,
                                     speed=getattr(rec.cfg.company.voice, "speed", None))
    except Exception:  # noqa: BLE001
        log.exception("Panel: ovozli javob yaratilmadi")
        return None
    if res is None:
        return None
    name = _new_name(uid, "a", ".wav")
    (audio_dir(rec) / name).write_bytes(media.pcm_to_wav(*res))
    return name


async def ask(rec: "Recruiter", uid: int | str, text: str, *, spoke: bool = False,
              user_audio: str | None = None, voice: bool = False) -> dict:
    """Rahbar xabari → agent javobi (kerak bo'lsa ovoz bilan). Ikkala xabar ham tarixga yoziladi.
    voice=True — "ovozli javob" tugmasi: shu javob rejimdan qat'i nazar ovoz bilan."""
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        raise ChatError("chat_empty")
    user_msg = _append(rec, uid, {"role": "user", "text": text, "audio": user_audio, "spoke": spoke})
    before = _prompt_mark(rec)
    reply = await rec.admin.handle(owner_key(uid), text)
    handoff = _new_prompts(rec, before, owner_key(uid))
    asked = voice or bool(getattr(reply, "voice", False))
    audio, voice_error = None, False
    if owner_wants_voice(rec.cfg.company.voice.owner, asked=asked, spoke=spoke) and not rec.paused:
        audio = await speak(rec, uid, reply.text)
        voice_error = audio is None
    agent_msg = _append(rec, uid, {"role": "agent", "text": reply.text, "files": file_links(rec, reply.files),
                                   "audio": audio, "voice_error": voice_error, "handoff": handoff})
    return {"user": user_msg, "agent": agent_msg}


def _prompt_mark(rec: "Recruiter") -> int | None:
    """3.4.0: Claude/ChatGPT promptlari navbatining oxirgi raqami (javobga «ochish» tugmalarini qo'shish uchun)."""
    try:
        from . import claude_bridge
        return claude_bridge.queue(rec.db).max_id()
    except Exception:  # noqa: BLE001 — tugmalar qo'shimcha; suhbat buzilmasin
        log.exception("Panel: prompt navbati o'qilmadi")
        return None


def _new_prompts(rec: "Recruiter", before: int | None, owner: str) -> list[dict]:
    if before is None:
        return []
    try:
        from . import claude_bridge
        return [{"id": r["id"], "title": r["title"]} for r in claude_bridge.queue(rec.db).created_since(before, owner)]
    except Exception:  # noqa: BLE001
        log.exception("Panel: yangi promptlar o'qilmadi")
        return []


async def ask_voice(rec: "Recruiter", uid: int | str, data: bytes, content_type: str, *, voice: bool = False) -> dict:
    """Mikrofondan yozilgan ovozli savol: saqlanadi, matnga o'giriladi, so'ng ask()."""
    if rec.paused:   # 2.6.5: AI pauzada — ovoz matnga o'girilmaydi (AI ishlatilmaydi)
        raise ChatError("chat_paused")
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
    return await ask(rec, uid, text, spoke=True, user_audio=name, voice=voice)


async def speak_message(rec: "Recruiter", uid: int | str, mid: int) -> dict:
    """Agent xabarini talab bo'yicha ovozga aylantirish ("tinglash" tugmasi)."""
    msg = next((m for m in history(rec, uid) if m["id"] == mid and m["role"] == "agent"), None)
    if msg is None:
        raise ChatError("not_found")
    if msg.get("audio") and audio_path(rec, uid, msg["audio"]):
        return msg
    if rec.paused:
        raise ChatError("chat_paused")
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
    out = {k: msg.get(k) for k in ("id", "role", "text", "at", "spoke", "voice_error", "action")}
    out["files"] = msg.get("files") or []
    out["handoff"] = msg.get("handoff") or []
    out["audio"] = f"/api/chat/audio/{msg['audio']}" if msg.get("audio") else None
    return out


# ---------------------------------------------------------------------------------------------------- tugmalar
# Paneldagi "Buyruqlar" tugmalari agent vositalarini AI'siz, to'g'ridan-to'g'ri chaqiradi (Telegramdagi
# rahbar suhbatidagi bilan bir xil amal). Faqat shu ro'yxatdagilar ruxsat etiladi.
ACTION_TOOLS = frozenset({
    "pipeline_overview", "shortlist_report", "excel", "list_hiring_tasks", "list_plans", "list_scheduled_calls",
    "message_candidate", "invite_to_interview", "schedule_call", "cancel_scheduled_call", "set_stage",
    "reject_candidate", "set_ai_paused", "reevaluate", "vacancy_post", "approve_outreach", "create_hiring_task",
    "send_form",
})
_REQUIRED = {
    "shortlist_report": ("vacancy",), "message_candidate": ("candidate_id", "text"),
    "invite_to_interview": ("candidate_id", "when"), "schedule_call": ("target", "when"),
    "cancel_scheduled_call": ("call_id",), "set_stage": ("candidate_id", "stage"),
    "reject_candidate": ("candidate_id",), "set_ai_paused": ("candidate_id",), "reevaluate": ("candidate_id",),
    "vacancy_post": ("vacancy",), "create_hiring_task": ("vacancy", "headcount", "deadline"),
    "send_form": ("candidate_id",),
}
_INTS = ("candidate_id", "call_id", "headcount", "top_n", "limit")
_SENDS = {"message_candidate", "invite_to_interview", "reject_candidate", "send_form"}   # nomzodga xabar ketadi
MAX_LABEL = 300


def _clean_args(rec: "Recruiter", tool: str, raw: dict) -> dict:
    a: dict = {}
    for k, v in (raw or {}).items():
        if isinstance(v, str):
            v = v.strip()[:MAX_TEXT]
        if k in _INTS and v not in (None, ""):
            try:
                v = int(str(v).lstrip("#"))
            except ValueError:
                raise ChatError("chat_action_bad") from None
        a[k] = v
    for k in _REQUIRED.get(tool, ()):
        if a.get(k) in (None, ""):
            raise ChatError("chat_action_bad")
    if tool == "schedule_call":
        if a.get("target") not in ("candidate", "owner"):
            raise ChatError("chat_action_bad")
        if a["target"] == "candidate" and a.get("candidate_id") in (None, "") and not a.get("contact"):
            raise ChatError("chat_action_bad")
        a = {"target": a["target"], "candidate_id": a.get("candidate_id") or None, "contact": a.get("contact") or None,
             "name": a.get("name") or None, "when": a["when"], "purpose": a.get("purpose") or ""}
    if tool == "set_ai_paused":
        a["paused"] = bool(a.get("paused"))
    if tool == "message_candidate":
        a["voice"] = bool(a.get("voice"))
    if tool == "shortlist_report":
        a.setdefault("top_n", 5)
        a["with_files"] = bool(a.get("with_files", True))
    if a.get("candidate_id") not in (None, ""):
        cand = rec.db.get_candidate(int(a["candidate_id"]))
        if not cand:
            raise ChatError("chat_no_candidate")
        if tool in _SENDS and cand["channel"] != "simulator" and cand["channel"] not in rec.senders:
            raise ChatError("telegram_off")
    if tool == "send_form":
        a = {"candidate_ids": [a["candidate_id"]]}
    return a


def _fmt_tasks(rec: "Recruiter") -> str:
    from .hiring import tasks_with_progress
    tasks = tasks_with_progress(rec, ("active", "ready"))
    if not tasks:
        return "Faol topshiriqlar yo'q."
    out = []
    for t in tasks:
        p = t["progress"]
        left = p["days_left"]
        when = f"{left} kun qoldi" if left >= 0 else f"{-left} kun kechikdi"
        out.append(f"- **#{t['id']} {t['vacancy_title']}** ×{t['headcount']}: {p['shortlisted']}/{p['goal']} "
                   f"saralangan ({p['percent']}%), dedlayn {t['deadline']} — {when}")
    return "Topshiriqlar:\n" + "\n".join(out)


def _fmt_calls(rec: "Recruiter") -> str:
    from . import callsched
    rows = rec.db.list_scheduled_calls(include_past=10)
    if not rows:
        return "Rejalashtirilgan qo'ng'iroqlar yo'q."
    out = []
    for r in rows:
        d = callsched.describe(rec, r)
        line = f"- **#{d['id']}** {d['vaqt']} — {d['kimga']}: {d['maqsad'] or '—'} ({d['holat']})"
        if d.get("natija"):
            line += f". Natija: {d['natija']}"
        out.append(line)
    return "Qo'ng'iroqlar:\n" + "\n".join(out)


def _fmt_eval(cid: int, res: dict | None) -> str:
    if not res:
        return f"#{cid}: baholab bo'lmadi (AI javob bermadi). Birozdan keyin qayta urinib ko'ring."
    score = res.get("total")
    score_txt = f", ball {round(score)}" if isinstance(score, (int, float)) else ""
    from .stages import label
    return f"#{cid} qayta baholandi: {label(res.get('verdict') or '')}{score_txt}."


async def _run_action(rec: "Recruiter", uid: int | str, tool: str, a: dict) -> tuple[str, list]:
    if tool == "excel":
        return "Barcha nomzodlar Excel faylda.", [reports.export_xlsx(rec.cfg, rec.db, rec.settings.reports_dir)]
    if tool == "list_hiring_tasks":
        return _fmt_tasks(rec), []
    if tool == "list_scheduled_calls":
        return _fmt_calls(rec), []
    if tool == "list_plans":
        from . import planner
        plans = rec.db.list_plans(planner.ACTIVE, limit=10)
        return ("\n\n".join(planner.format_plan(p) for p in plans) if plans else
                "Faol rejalar yo'q. Topshiriqni suhbatda oddiy so'z bilan yozing — reja tuzib, bajaraman."), []
    if tool == "reevaluate":
        cid = int(a["candidate_id"])
        return _fmt_eval(cid, await rec.evaluate_and_notify(cid)), []
    text, files = await rec.admin.call_tool(owner_key(uid), tool, a)
    if tool == "create_hiring_task" and " DIQQAT:" in text:   # AI uchun yozilgan ogohlantirish → rahbarga
        text = text.split(" DIQQAT:")[0] + ("\n\nDiqqat: dedlayngacha 2 kundan kam qoldi. Nomzod topish, javob olish "
                                            "va saralash odatda 2–3 kun oladi — muddatni uzaytirishni o'ylab ko'ring.")
    return text, files


async def run_action(rec: "Recruiter", uid: int | str, tool: str, args: dict, label: str, *,
                     voice: bool = False) -> dict:
    """Paneldagi buyruq tugmasi: amal AI'siz bajariladi, natija suhbatga (kerak bo'lsa ovoz bilan) yoziladi."""
    if tool not in ACTION_TOOLS:
        raise ChatError("chat_action_bad")
    label = (label or "").strip()[:MAX_LABEL] or tool
    a = _clean_args(rec, tool, args)
    try:
        text, files = await _run_action(rec, uid, tool, a)
    except ChatError:
        raise
    except (KeyError, TypeError, ValueError):
        raise ChatError("chat_action_bad") from None
    except LLMError as e:
        text, files = f"Bajarib bo'lmadi: {e}", []
    except Exception as e:  # noqa: BLE001 — Telegram xatosi va h.k.: rahbar sababni ko'rsin
        log.exception("Panel tugmasi: %s", tool)
        text, files = f"Bajarib bo'lmadi: {type(e).__name__}: {e}"[:500], []
    text = text or "Bajarildi."
    user_msg = _append(rec, uid, {"role": "user", "text": label, "action": tool})
    audio, voice_error = None, False
    if owner_wants_voice(rec.cfg.company.voice.owner, asked=voice, spoke=False):
        audio = await speak(rec, uid, text)
        voice_error = audio is None
    agent_msg = _append(rec, uid, {"role": "agent", "text": text, "files": file_links(rec, files),
                                   "audio": audio, "voice_error": voice_error})
    # Agent suhbat xotirasi ham bilsin (keyin "uni bekor qil" desa tushunsin)
    hist_key = f"admin_history:{owner_key(uid)}"
    hist = [*rec.db.kv_get(hist_key, []), {"role": "user", "content": f"[Panel tugmasi] {label}"},
            {"role": "assistant", "content": text[:3000]}]
    rec.db.kv_set(hist_key, hist[-2 * HISTORY_TURNS:])
    return {"user": user_msg, "agent": agent_msg}
