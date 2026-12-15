"""Rejalashtirilgan chiquvchi qo'ng'iroqlar: vaqtni tahlil qilish, yaratish va har 20 s da muddati kelganlarini qilish.

Vaqt mahalliy (kompaniya utc_offset_hours) ko'rinishda kiritiladi, bazada UTC ISO saqlanadi.
Nomzodga qo'ng'iroq — faqat ish vaqti ichida; rahbarga — istalgan vaqtda. Javob bo'lmasa — 10 daqiqadan keyin bir
marta qayta urinish (ko'pi bilan 2 urinish), keyin status no_answer va rahbarga xabarnoma.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Callable

from .textutil import local_tz, within_hours

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger("recruiter.callsched")
LOOP_INTERVAL_S = 20
RETRY_AFTER = timedelta(minutes=10)
MAX_ATTEMPTS = 2
MAX_AHEAD = timedelta(days=60)
CLOSED_STAGES = ("rejected", "hired", "declined", "not_candidate")
CLARIFY = ("Vaqtni tushunmadim. Aniq ko'rsating: 'hozir', 'bugun 15:30', 'ertaga 10:00', 'ertaga soat 10', "
           "'juma 11:00', '16.12.2026 10:00' yoki '2026-12-16 10:00'.")

_DAY_WORDS = {"bugun": 0, "segodnya": 0, "сегодня": 0, "today": 0,
              "ertaga": 1, "zavtra": 1, "завтра": 1, "tomorrow": 1,
              "indinga": 2, "poslezavtra": 2, "послезавтра": 2}
RESULT_TEXT = {"failed": "ulanmadi", "no_key": "Gemini API kaliti yo'q",
               "not_owner": "bu ID rahbarlar ro'yxatida yo'q"}
_NOW_WORDS = {"hozir", "hoziroq", "darhol", "now", "сейчас", "seychas", "срочно"}
_WEEKDAYS = {  # dushanba = 0
    "dushanba": 0, "seshanba": 1, "chorshanba": 2, "payshanba": 3, "juma": 4, "shanba": 5, "yakshanba": 6,
    "понедельник": 0, "вторник": 1, "среда": 2, "среду": 2, "четверг": 3, "пятница": 4, "пятницу": 4,
    "суббота": 5, "субботу": 5, "воскресенье": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
_FILLER = {"da", "ga", "kuni", "в", "на", "at", "on", "kun"}


def _strip_suffix(word: str) -> str:
    """'ertaga' / 'jumada' / 'dushanbaga' kabi qo'shimchalarni olib tashlaydi (lug'atda bo'lmasa)."""
    if word in _DAY_WORDS or word in _WEEKDAYS:
        return word
    for suf in ("-da", "-ga", "da", "ga", "kuni"):
        if word.endswith(suf) and word[: -len(suf)] in (*_DAY_WORDS, *_WEEKDAYS):
            return word[: -len(suf)]
    return word


def parse_when(text: str, utc_offset_hours: float, now: datetime | None = None) -> datetime:
    """Mahalliy vaqt matni → UTC datetime. Tushunarsiz, o'tib ketgan yoki 60 kundan uzoq bo'lsa — ValueError.

    Qabul qilinadi: "hozir"; "bugun 15:30"; "ertaga 10:00 da"; "ertaga soat 10"; "juma 11:00";
    "2026-12-16 10:00"; "16.12.2026 10:00" (kun.oy.yil)."""
    tz = local_tz(utc_offset_hours)
    now_utc = now or datetime.now(timezone.utc)
    now_local = now_utc.astimezone(tz)
    t = " ".join((text or "").strip().lower().replace(",", " ").split())
    if not t:
        raise ValueError(CLARIFY)
    if set(t.split()) & _NOW_WORDS and not re.search(r"\d", t):
        return now_utc.astimezone(timezone.utc).replace(microsecond=0)
    day = None
    # Avval sana (aks holda "16.12.2026" dagi "16.12" vaqt deb o'qilardi)
    iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    dmy = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b", t)
    try:
        if iso:
            day = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)), tzinfo=tz)
            t = (t[:iso.start()] + " " + t[iso.end():]).strip()
        elif dmy:
            day = datetime(int(dmy.group(3)), int(dmy.group(2)), int(dmy.group(1)), tzinfo=tz)
            t = (t[:dmy.start()] + " " + t[dmy.end():]).strip()
    except ValueError:
        raise ValueError(CLARIFY) from None
    hm = re.search(r"\b(\d{1,2})[:.](\d{2})\b", t)
    if hm:
        hh, mm = int(hm.group(1)), int(hm.group(2))
    else:
        hm = re.search(r"(?:\bsoat|\bв|\bat)\s*(\d{1,2})\b", t)   # "ertaga soat 10" → 10:00
        if not hm:
            raise ValueError(CLARIFY)
        hh, mm = int(hm.group(1)), 0
    if hh > 23 or mm > 59:
        raise ValueError(CLARIFY)
    rest = (t[:hm.start()] + " " + t[hm.end():]).replace("soat", " ")
    words = [_strip_suffix(w.strip("-")) for w in rest.split() if w.strip("-")]
    words = [w for w in words if w not in _FILLER]
    if day is None:
        if len(words) != 1:
            raise ValueError(CLARIFY)    # faqat vaqt ("15:30") yoki noma'lum so'z — kun noaniq
        w = words[0]
        base = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        if w in _DAY_WORDS:
            day = base + timedelta(days=_DAY_WORDS[w])
        elif w in _WEEKDAYS:
            ahead = (_WEEKDAYS[w] - now_local.weekday()) % 7
            day = base + timedelta(days=ahead)
            if ahead == 0 and base.replace(hour=hh, minute=mm) < now_local:
                day += timedelta(days=7)     # "juma 10:00" juma kuni 11 da aytilsa — keyingi juma
        else:
            raise ValueError(CLARIFY)
    elif words:
        raise ValueError(CLARIFY)
    when = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if when < now_local - timedelta(minutes=1):
        raise ValueError(f"Bu vaqt o'tib ketgan ({when:%Y-%m-%d %H:%M}). Kelajakdagi vaqtni ko'rsating.")
    if when > now_local + MAX_AHEAD:
        raise ValueError(f"Bu vaqt juda uzoq ({when:%Y-%m-%d %H:%M}). 60 kun ichidagi vaqtni ko'rsating.")
    return when.astimezone(timezone.utc)


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def local_str(rec: "Recruiter", due_at: str) -> str:
    dt = datetime.fromisoformat(due_at).astimezone(local_tz(rec.cfg.company.utc_offset_hours))
    return dt.strftime("%Y-%m-%d %H:%M")


def schedule(rec: "Recruiter", *, target: str, when: str, purpose: str, tg_user_id: int | None = None,
             candidate_id: int | None = None, created_by: str | None = None, now: datetime | None = None) -> dict:
    """→ yaratilgan qator. Xato (vaqt, nomzod, rahbar ID) — ValueError(o'zbekcha xabar).

    Nomzodga: faqat Telegram nomzodi, yopilmagan bosqich va ish vaqti ichida; shu nomzodning boshqa kutilayotgan
    qo'ng'irog'i yangisi bilan almashtiriladi. Rahbarga: faqat settings.tg_owner_ids dagi ID ga."""
    due = parse_when(when, rec.cfg.company.utc_offset_hours, now)
    if target == "candidate":
        cand = rec.db.get_candidate(int(candidate_id)) if candidate_id is not None else None
        if not cand:
            raise ValueError("Nomzod topilmadi (candidate_id kerak).")
        if cand.get("channel") != "telegram":
            raise ValueError("Bu nomzod Telegram orqali emas — unga qo'ng'iroq qilib bo'lmaydi.")
        if cand["stage"] in CLOSED_STAGES:
            raise ValueError(f"Nomzod bosqichi: {cand['stage']} — unga qo'ng'iroq qilinmaydi.")
        try:
            tg_user_id = int(cand["external_id"])
        except (TypeError, ValueError):
            raise ValueError("Nomzodning Telegram ID si noma'lum (faqat @username) — qo'ng'iroq qilib bo'lmaydi.") from None
        c = rec.cfg.company
        if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end, now=due):
            raise ValueError(f"Nomzodga faqat ish vaqtida ({c.working_hours.start}–{c.working_hours.end}) "
                             "qo'ng'iroq qilinadi. Boshqa vaqtni ko'rsating.")
        for old in rec.db.pending_calls_for_candidate(int(cand["id"])):
            rec.db.cancel_scheduled_call(old["id"], "yangi vaqt bilan almashtirildi")
    elif target == "owner":
        owners = [int(x) for x in (rec.settings.tg_owner_ids or [])]
        if not tg_user_id:
            raise ValueError("Rahbarning Telegram ID si noma'lum.")
        if int(tg_user_id) not in owners:
            raise ValueError("Bu Telegram ID rahbarlar ro'yxatida yo'q (Sozlamalar → Telegram → rahbar ID).")
    else:
        raise ValueError(f"Noma'lum target: {target}")
    return rec.db.add_scheduled_call(target, int(tg_user_id), to_iso(due), purpose.strip(), candidate_id,
                                     created_by)


def describe(rec: "Recruiter", row: dict) -> dict:
    return {"id": row["id"], "kimga": "rahbar" if row["target"] == "owner" else f"nomzod #{row['candidate_id']}",
            "vaqt": local_str(rec, row["due_at"]), "maqsad": row["purpose"], "holat": row["status"],
            "urinishlar": row["attempts"], "natija": row.get("last_result")}


class CallLoop:
    """Muddati kelgan rejalashtirilgan qo'ng'iroqlarni bajaradi. get_calls() → CallManager (yoki None)."""

    def __init__(self, rec: "Recruiter", get_calls: Callable[[], object | None], interval: float = LOOP_INTERVAL_S):
        self.rec, self.get_calls, self.interval = rec, get_calls, interval

    async def run(self) -> None:
        try:
            n = self.rec.db.reset_stuck_scheduled_calls()
            if n:
                log.info("Oldingi ishga tushirishdan qolgan %d ta qo'ng'iroq qayta navbatga qo'yildi", n)
        except Exception:  # noqa: BLE001
            log.exception("Qolib ketgan qo'ng'iroqlarni tiklashda xato")
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Rejalashtirilgan qo'ng'iroqlar xatosi")
            await asyncio.sleep(self.interval)

    async def tick(self, now: datetime | None = None) -> None:
        calls = self.get_calls()
        if calls is None or not getattr(calls, "ready", False):
            return       # jonli qo'ng'iroqlar o'chiq / kutubxonalar yo'q — kutib turadi (pending)
        now = now or datetime.now(timezone.utc)
        db, c = self.rec.db, self.rec.cfg.company
        for row in db.due_scheduled_calls(to_iso(now)):
            cand = None
            if row["target"] == "candidate":
                if self.rec.paused:
                    continue  # agent umumiy pauzada — qo'ng'iroq bekor qilinmaydi, pauza tugagach qilinadi
                cand = db.get_candidate(int(row["candidate_id"])) if row["candidate_id"] is not None else None
                why = self._skip_reason(cand)
                if why:
                    db.update_scheduled_call(row["id"], status="cancelled", last_result=why)
                    await self.rec.notify(f"🚫 Rejalashtirilgan qo'ng'iroq #{row['id']} (nomzod "
                                          f"#{row['candidate_id']}) bekor qilindi: {why}.")
                    continue
                if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end, now=now):
                    continue  # ish vaqti emas — ish vaqti boshlanganda qilinadi
            if calls.busy:
                return        # boshqa qo'ng'iroq davom etyapti — keyingi siklda
            attempts = int(row["attempts"]) + 1
            db.update_scheduled_call(row["id"], status="calling", attempts=attempts)
            try:
                res = await calls.place_call(int(row["tg_user_id"]), owner=row["target"] == "owner", cand=cand,
                                             purpose=row["purpose"])
            except Exception:  # noqa: BLE001
                log.exception("Rejalashtirilgan qo'ng'iroq #%s xatosi", row["id"])
                res = "failed"
            await self._finish(row, attempts, res, now)

    def _skip_reason(self, cand: dict | None) -> str:
        if not cand:
            return "nomzod topilmadi"
        if cand["stage"] in CLOSED_STAGES:
            return f"nomzod bosqichi: {cand['stage']}"
        if cand.get("ai_paused"):
            return "AI bu nomzod uchun to'xtatilgan"
        return ""

    async def _finish(self, row: dict, attempts: int, res: str, now: datetime) -> None:
        db = self.rec.db
        if res == "done":
            db.update_scheduled_call(row["id"], status="done", last_result=res)
        elif res in ("busy_local", "disabled"):
            # band yoki sozlama shu payt o'chirilgan — urinish hisoblanmaydi, keyinroq qayta
            db.update_scheduled_call(row["id"], status="pending", attempts=attempts - 1, last_result=res)
        elif res in ("no_answer", "busy") and attempts < MAX_ATTEMPTS:
            db.update_scheduled_call(row["id"], status="pending", last_result=res, due_at=to_iso(now + RETRY_AFTER))
        else:
            status = "no_answer" if res in ("no_answer", "busy") else "failed"
            db.update_scheduled_call(row["id"], status=status, last_result=res)
            who = "sizga" if row["target"] == "owner" else f"nomzod #{row['candidate_id']} ga"
            await self.rec.notify(f"📵 Rejalashtirilgan qo'ng'iroq #{row['id']} ({who}) amalga oshmadi: "
                                  f"{'javob bermadi' if status == 'no_answer' else 'xato: ' + RESULT_TEXT.get(res, res)} ({attempts} urinish). "
                                  f"Maqsad: {row['purpose'] or '—'}")
