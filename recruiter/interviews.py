"""2.6.0: oflayn (yuzma-yuz) suhbat — bosh HR bilan ishlash, vaqtni kelishish va eslatmalar (AI'siz).

1. Baholashda "saralangan" chiqqan nomzod kartochkasi bosh HR menejeriga (Sozlamalar → Saralash) yuboriladi.
2. Bosh HR (yoki rahbar) vaqtni belgilaydi: `/suhbat <id> ertaga 15:00`. Agent nomzodni taklif qiladi va vaqt
   to'g'ri kelishini so'raydi; nomzod tasdiqlasa yoki boshqa vaqt so'rasa — bosh HR'ga darhol xabar beriladi.
3. Suhbatdan 1 kun oldin nomzodga ham, bosh HR'ga ham eslatma (shablon matn, AI chaqirilmaydi). Suhbat 1 kundan
   kam vaqt qolganda belgilangan bo'lsa — 3 soat oldin eslatiladi.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from .db import parse_iso
from .textutil import WEEKDAYS, local_tz, short

if TYPE_CHECKING:
    from .config import AppConfig
    from .core import Recruiter

log = logging.getLogger("recruiter.interviews")

REMIND_BEFORE = timedelta(hours=24)
LATE_REMIND_BEFORE = timedelta(hours=3)
QUIET_FROM, QUIET_TO = 22, 8          # eslatma tunda yuborilmaydi (suhbatgacha ko'p vaqt bo'lsa — ertalab)
CMD_RE = re.compile(r"^/suhbat(?:@\w+)?\s+#?(\d+)\s+(.+)$", re.S | re.I)
USAGE = ("Suhbat vaqtini belgilash: /suhbat <nomzod raqami> <vaqt>\n"
         "Masalan: /suhbat 12 ertaga 15:00 · /suhbat 12 juma 11:00 · /suhbat 12 18.12.2026 10:30\n"
         "/suhbatlar — belgilangan suhbatlar ro'yxati")


def head_hr_set(cfg: "AppConfig") -> bool:
    return bool(cfg.company.screening.head_hr_contact.strip())


def head_hr_label(cfg: "AppConfig") -> str:
    s = cfg.company.screening
    return s.head_hr_name.strip() or s.head_hr_contact.strip() or "bosh HR"


def label(cfg: "AppConfig", at: datetime) -> str:
    loc = at.astimezone(local_tz(cfg.company.utc_offset_hours))
    return f"{loc:%d.%m.%Y} ({WEEKDAYS[loc.weekday()]}) {loc:%H:%M}"


def parse(cfg: "AppConfig", when: str, now: datetime | None = None) -> datetime:
    """Mahalliy vaqt matni → UTC. Xato — ValueError (tushunarsiz yoki o'tib ketgan vaqt)."""
    from .callsched import parse_when
    at = parse_when(when, cfg.company.utc_offset_hours, now=now)
    n = now or datetime.now(timezone.utc)
    if at <= n + timedelta(minutes=30):
        raise ValueError("Suhbat vaqti kamida 30 daqiqadan keyin bo'lishi kerak. " + USAGE.splitlines()[1])
    return at


def remind_at(at: datetime, now: datetime) -> tuple[datetime | None, str]:
    """→ (eslatma vaqti, tur): 1 kun oldin ("day"); juda yaqin bo'lsa 3 soat oldin ("short"); bo'lmasa None."""
    if now <= at - REMIND_BEFORE:
        return at - REMIND_BEFORE, "day"
    if now <= at - LATE_REMIND_BEFORE:
        return at - LATE_REMIND_BEFORE, "short"
    return None, ""


def set_interview(cfg: "AppConfig", prog: dict, at: datetime, *, by: str = "", now: datetime | None = None) -> dict:
    n = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    r, kind = remind_at(at, n)
    iv = {"at": at.astimezone(timezone.utc).isoformat(timespec="seconds"), "label": label(cfg, at),
          "set_at": n.astimezone(timezone.utc).isoformat(timespec="seconds"), "by": by, "cand": "pending"}
    if r is not None and cfg.company.screening.interview_reminder:
        iv["remind_at"] = r.astimezone(timezone.utc).isoformat(timespec="seconds")
        iv["remind_kind"] = kind
    prog["interview"] = iv
    return iv


# ------------------------------------------------------------------ matnlar (AI'siz)
_CAND = {
    "uz_latn": "Assalomu alaykum{name}! Eslatma: {when} soat {time} da {company} bilan yuzma-yuz suhbatingiz bor."
               "{place}{bring} Biror sabab bilan kela olmasangiz, iltimos, oldindan shu yerga yozing.",
    "uz_cyrl": "Ассалому алайкум{name}! Эслатма: {when} соат {time} да {company} билан юзма-юз суҳбатингиз бор."
               "{place}{bring} Бирор сабаб билан кела олмасангиз, илтимос, олдиндан шу ерга ёзинг.",
    "ru": "Здравствуйте{name}! Напоминаем: {when} в {time} у вас очное собеседование в компании {company}."
          "{place}{bring} Если не сможете прийти, пожалуйста, заранее напишите сюда.",
    "en": "Hello{name}! A reminder: your in-person interview with {company} is {when} at {time}."
          "{place}{bring} If you can't make it, please let us know here in advance.",
}
_WHEN = {"uz_latn": ("ertaga, {d}", "bugun"), "uz_cyrl": ("эртага, {d}", "бугун"),
         "ru": ("завтра, {d}", "сегодня"), "en": ("tomorrow, {d}", "today")}
_PLACE = {"uz_latn": " Manzil: {}.", "uz_cyrl": " Манзил: {}.", "ru": " Адрес: {}.", "en": " Address: {}."}
_BRING = {"uz_latn": " O'zingiz bilan: {}.", "uz_cyrl": " Ўзингиз билан: {}.", "ru": " С собой: {}.",
          "en": " Please bring: {}."}


def _lang(cfg: "AppConfig", cand: dict) -> str:
    lang = cand.get("language")
    if lang in _CAND:
        return lang
    return {"uz": "uz_latn", "ru": "ru", "en": "en"}.get(cfg.company.language, "uz_latn")


def candidate_reminder(cfg: "AppConfig", cand: dict, iv: dict, now: datetime | None = None) -> str:
    at = parse_iso(iv.get("at"))
    lang = _lang(cfg, cand)
    tz = local_tz(cfg.company.utc_offset_hours)
    loc = at.astimezone(tz) if at else None
    today = (now or datetime.now(timezone.utc)).astimezone(tz).date()
    tomorrow_fmt, today_word = _WHEN[lang]
    when = today_word if loc and loc.date() == today else tomorrow_fmt.format(d=f"{loc:%d.%m}" if loc else "")
    if loc and loc.date() not in (today, today + timedelta(days=1)):
        when = f"{loc:%d.%m.%Y}"
    first = (cand.get("full_name") or "").split()
    name = f", {first[0]}" if first else ""
    i = cfg.company.interview
    return _CAND[lang].format(name=name, when=when, time=f"{loc:%H:%M}" if loc else iv.get("label", ""),
                              company=cfg.company.name,
                              place=_PLACE[lang].format(i.place.strip()) if i.place.strip() else "",
                              bring=_BRING[lang].format(i.what_to_bring.strip()) if i.what_to_bring.strip() else "")


def hr_reminder(cfg: "AppConfig", cand: dict, iv: dict, now: datetime | None = None) -> str:
    from .reports import contact_line, display_name
    st = {"confirmed": "nomzod vaqtni tasdiqlagan ✅",
          "reschedule": f"nomzod boshqa vaqt so'ragan: «{short(iv.get('alt') or '', 200)}» — yangi vaqt: "
                        f"/suhbat {cand['id']} <vaqt>"}.get(iv.get("cand"), "nomzod hali tasdiqlamagan")
    v = cfg.vacancy(cand.get("vacancy"))
    tz = local_tz(cfg.company.utc_offset_hours)
    at = parse_iso(iv.get("at"))
    today = (now or datetime.now(timezone.utc)).astimezone(tz).date()
    day = at.astimezone(tz).date() if at else today
    when = "bugun" if day == today else "ertaga" if day == today + timedelta(days=1) else f"{day:%d.%m}"
    return (f"⏰ Eslatma: {when}, {iv.get('label')} — {display_name(cand)} (#{cand['id']}"
            f"{', ' + v.title if v else ''}) bilan yuzma-yuz suhbat.\n{contact_line(cand)}\nHolat: {st}.")


def shortlist_message(cfg: "AppConfig", cand: dict, ev: dict, card: str) -> str:
    v = cfg.vacancy(cand.get("vacancy"))
    slots = cfg.company.interview.slots.strip()
    hello = f"Assalomu alaykum, {cfg.company.screening.head_hr_name.strip()}!" if \
        cfg.company.screening.head_hr_name.strip() else "Assalomu alaykum!"
    return (f"{hello} Oflayn suhbat uchun saralangan nomzod — {v.title if v else cand.get('vacancy')}:\n\n{card}\n\n"
            f"Suhbat vaqtini belgilash uchun shu yerga yozing: /suhbat {cand['id']} ertaga 15:00 "
            "(yoki 18.12.2026 11:00). Nomzodga taklifni men yuboraman va vaqt to'g'ri kelishini so'rayman; suhbatdan "
            "1 kun oldin ikkalangizga eslatma keladi." + (f"\nSozlamadagi bo'sh vaqtlar: {slots}" if slots else ""))


def answer_message(cfg: "AppConfig", cand: dict, iv: dict) -> str:
    from .reports import display_name
    if iv.get("cand") == "confirmed":
        return f"✅ {display_name(cand)} (#{cand['id']}) suhbat vaqtini tasdiqladi: {iv.get('label')}."
    return (f"🔁 {display_name(cand)} (#{cand['id']}) {iv.get('label')} dagi suhbatga boshqa vaqt so'radi: "
            f"«{short(iv.get('alt') or '—', 300)}».\nYangi vaqtni belgilang: /suhbat {cand['id']} <vaqt>")


# ------------------------------------------------------------------ buyruqlar (bosh HR va rahbar)
def list_text(rec: "Recruiter", now: datetime | None = None) -> str:
    from .reports import display_name
    n = now or datetime.now(timezone.utc)
    rows = []
    for c in rec.db.list_candidates(stages=["interview"], limit=500, order="updated"):
        iv = (c.get("progress") or {}).get("interview") or {}
        at = parse_iso(iv.get("at"))
        if at is None or at < n - timedelta(hours=2):
            continue
        st = {"confirmed": "tasdiqladi", "reschedule": "boshqa vaqt so'radi"}.get(iv.get("cand"), "javob kutilmoqda")
        rows.append((at, f"• {iv.get('label')} — {display_name(c)} (#{c['id']}) · {st}"))
    if not rows:
        return "Belgilangan suhbat yo'q.\n\n" + USAGE
    rows.sort(key=lambda x: x[0])
    return "Yaqin suhbatlar:\n" + "\n".join(r for _, r in rows)


async def command(rec: "Recruiter", text: str, *, by: str = "") -> str | None:
    """/suhbat va /suhbatlar buyruqlari → javob matni (boshqa matn — None)."""
    t = (text or "").strip()
    low = t.lower()
    if low.startswith("/suhbatlar"):
        return list_text(rec)
    if not low.startswith("/suhbat"):
        return None
    m = CMD_RE.match(t)
    if not m:
        return USAGE
    cid, when = int(m.group(1)), m.group(2).strip()
    cand = rec.db.get_candidate(cid)
    if not cand:
        return f"#{cid} raqamli nomzod topilmadi."
    if cand.get("opted_out"):
        return f"#{cid} nomzod xabar olishdan voz kechgan — taklif yuborilmadi."
    try:
        parse(rec.cfg, when)
    except ValueError as e:
        return str(e)
    reply = await rec.invite_to_interview(cid, when, by=by)
    cand = rec.db.get_candidate(cid) or cand
    iv = (cand.get("progress") or {}).get("interview") or {}
    from .reports import display_name
    rem = ("1 kun oldin" if iv.get("remind_kind") == "day" else "3 soat oldin" if iv.get("remind_kind") == "short"
           else "yo'q (suhbatgacha vaqt juda oz)")
    return (f"✅ {display_name(cand)} (#{cid}) — suhbat {iv.get('label', when)}.\n"
            f"Nomzodga taklif yuborildi: «{short(reply, 400)}»\nEslatma: {rem}. Nomzod javob berishi bilan sizga xabar "
            "beraman.")


# ------------------------------------------------------------------ eslatmalar (fon vazifasi)
async def send_reminders(rec: "Recruiter", now: datetime | None = None) -> int:
    """Vaqti kelgan suhbat eslatmalari: nomzodga va bosh HR'ga. → yuborilgan eslatmalar soni."""
    n = now or datetime.now(timezone.utc)
    tz = local_tz(rec.cfg.company.utc_offset_hours)
    sent = 0
    for c in rec.db.candidates_json_due("$.interview.remind_at", n):
        prog = dict(c.get("progress") or {})
        iv = dict(prog.get("interview") or {})
        at = parse_iso(iv.get("at"))
        if c["stage"] != "interview" or at is None or at <= n or not rec.cfg.company.screening.interview_reminder:
            iv.pop("remind_at", None)
            prog["interview"] = iv
            rec.db.update_candidate(c["id"], progress=prog)
            continue
        h = n.astimezone(tz).hour
        if (h >= QUIET_FROM or h < QUIET_TO) and at - n > timedelta(hours=10):
            continue                                   # tunda emas — ertalab yuboriladi
        iv.pop("remind_at", None)
        iv["reminded"] = n.astimezone(timezone.utc).isoformat(timespec="seconds")
        prog["interview"] = iv
        rec.db.update_candidate(c["id"], progress=prog)  # oldin yozamiz: xato bo'lsa ham ikki marta yuborilmasin
        if not c.get("opted_out") and iv.get("cand") != "reschedule":
            try:
                await rec.deliver(c, candidate_reminder(rec.cfg, {**c, "progress": prog}, iv, n), kind="reminder")
                sent += 1
            except Exception:  # noqa: BLE001
                log.exception("Suhbat eslatmasi nomzodga yuborilmadi #%s", c["id"])
        try:
            await rec.notify_head_hr(hr_reminder(rec.cfg, c, iv, n))
            sent += 1
        except Exception:  # noqa: BLE001
            log.exception("Suhbat eslatmasi bosh HR'ga yuborilmadi #%s", c["id"])
        rec.db.log(c["id"], "interview_reminder", iv.get("label", ""))
    return sent
