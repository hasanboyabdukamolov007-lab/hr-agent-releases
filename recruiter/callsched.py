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
CLOSED_STAGES = ("rejected", "hired")
CLARIFY = ("Vaqtni tushunmadim. Aniq ko'rsating: 'YYYY-MM-DD HH:MM' (masalan '2026-12-16 10:00'), "
           "'bugun 15:30' yoki 'ertaga 10:00'.")

_DAY_WORDS = {"bugun": 0, "segodnya": 0, "сегодня": 0, "today": 0,
              "ertaga": 1, "zavtra": 1, "завтра": 1, "tomorrow": 1,
              "indinga": 2, "poslezavtra": 2, "послезавтра": 2}


def parse_when(text: str, utc_offset_hours: float, now: datetime | None = None) -> datetime:
    """Mahalliy vaqt matni → UTC datetime. Tushunarsiz yoki o'tib ketgan bo'lsa — ValueError (sababi bilan)."""
    tz = local_tz(utc_offset_hours)
    now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
    t = " ".join((text or "").strip().lower().replace("soat", " ").replace(",", " ").split())
    hm = re.search(r"\b(\d{1,2})[:.](\d{2})\b", t)
    if not hm:
        raise ValueError(CLARIFY)
    hh, mm = int(hm.group(1)), int(hm.group(2))
    if hh > 23 or mm > 59:
        raise ValueError(CLARIFY)
    rest = (t[:hm.start()] + " " + t[hm.end():]).strip()
    day = None
    iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", rest)
    dmy = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b", rest)
    try:
        if iso:
            day = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)), tzinfo=tz)
        elif dmy:
            day = datetime(int(dmy.group(3)), int(dmy.group(2)), int(dmy.group(1)), tzinfo=tz)
    except ValueError:
        raise ValueError(CLARIFY) from None
    if day is None:
        words = [w for w in rest.split() if w]
        offs = [_DAY_WORDS[w] for w in words if w in _DAY_WORDS]
        if len(offs) != 1 or len(words) != 1:
            raise ValueError(CLARIFY)    # faqat vaqt ("15:30") yoki noma'lum so'z — kun noaniq
        day = (now_local + timedelta(days=offs[0])).replace(hour=0, minute=0, second=0, microsecond=0)
    when = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if when < now_local - timedelta(minutes=1):
        raise ValueError(f"Bu vaqt o'tib ketgan ({when:%Y-%m-%d %H:%M}). Kelajakdagi vaqtni ko'rsating.")
    return when.astimezone(timezone.utc)


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def local_str(rec: "Recruiter", due_at: str) -> str:
    dt = datetime.fromisoformat(due_at).astimezone(local_tz(rec.cfg.company.utc_offset_hours))
    return dt.strftime("%Y-%m-%d %H:%M")


def schedule(rec: "Recruiter", *, target: str, when: str, purpose: str, tg_user_id: int | None = None,
             candidate_id: int | None = None, created_by: str | None = None) -> dict:
    """→ yaratilgan qator. Xato (vaqt, nomzod) — ValueError(o'zbekcha xabar)."""
    due = parse_when(when, rec.cfg.company.utc_offset_hours)
    if target == "candidate":
        cand = rec.db.get_candidate(int(candidate_id)) if candidate_id is not None else None
        if not cand:
            raise ValueError("Nomzod topilmadi (candidate_id kerak).")
        if cand.get("channel") != "telegram":
            raise ValueError("Bu nomzod Telegram orqali emas — unga qo'ng'iroq qilib bo'lmaydi.")
        try:
            tg_user_id = int(cand["external_id"])
        except (TypeError, ValueError):
            raise ValueError("Nomzodning Telegram ID si noma'lum (faqat @username) — qo'ng'iroq qilib bo'lmaydi.") from None
    elif target == "owner":
        if not tg_user_id:
            raise ValueError("Rahbarning Telegram ID si noma'lum.")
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
                cand = db.get_candidate(int(row["candidate_id"])) if row["candidate_id"] is not None else None
                why = self._skip_reason(cand)
                if why:
                    db.update_scheduled_call(row["id"], status="cancelled", last_result=why)
                    continue
                if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end):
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
        if not self.rec.should_reply(cand):
            return "AI bu nomzod uchun to'xtatilgan"
        return ""

    async def _finish(self, row: dict, attempts: int, res: str, now: datetime) -> None:
        db = self.rec.db
        if res == "done":
            db.update_scheduled_call(row["id"], status="done", last_result=res)
        elif res == "busy_local":
            db.update_scheduled_call(row["id"], status="pending", attempts=attempts - 1, last_result=res)
        elif res in ("no_answer", "busy") and attempts < MAX_ATTEMPTS:
            db.update_scheduled_call(row["id"], status="pending", last_result=res, due_at=to_iso(now + RETRY_AFTER))
        else:
            status = "no_answer" if res in ("no_answer", "busy") else "failed"
            db.update_scheduled_call(row["id"], status=status, last_result=res)
            who = "sizga" if row["target"] == "owner" else f"nomzod #{row['candidate_id']} ga"
            await self.rec.notify(f"📵 Rejalashtirilgan qo'ng'iroq #{row['id']} ({who}) amalga oshmadi: "
                                  f"{'javob bermadi' if status == 'no_answer' else 'xato'} ({attempts} urinish). "
                                  f"Maqsad: {row['purpose'] or '—'}")
