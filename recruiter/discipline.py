"""2.6.0: muddatlar va intizom belgilari (anketa, onlayn testlar) — hammasi kodda, AI chaqiruvisiz.

- Anketa yoki onlayn testlar so'ralganda aniq muddat kelishiladi: odatda `deadline_hours` (6 soatdan oshmaydi);
  sababli hollarda (nomzod sababini aytsa yoki muddat tunga to'g'ri kelsa) — `deadline_max_days` kungacha.
- Muddatida bajargan nomzod — "punktual" (ijobiy belgi). Muddat o'tsa — bitta minus ("va'daga xilof").
  Nomzod muddat o'tishidan OLDIN ogohlantirib, yangi muddat kelishsa — minus berilmaydi (inobatga olinadi).
- Holat progress["deadlines"][item] da saqlanadi; progress["dl_next"] — eng yaqin ochiq muddat (fon vazifasi
  bazadan faqat muddati o'tganlarni SQL bilan tanlaydi).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from .db import parse_iso
from .textutil import local_tz

if TYPE_CHECKING:
    from .config import AppConfig

ITEMS = {"form": "anketa", "tests": "onlayn testlar"}
ITEM_NAMES = {"form": {"uz_latn": "anketa", "uz_cyrl": "анкета", "ru": "анкета", "en": "application form"},
              "tests": {"uz_latn": "onlayn testlar", "uz_cyrl": "онлайн тестлар", "ru": "онлайн-тесты",
                        "en": "online tests"}}
GRACE = timedelta(minutes=15)          # muddatdan keyingi kichik imtiyoz (tarmoq, yozish vaqti)
MIN_AHEAD = timedelta(minutes=30)      # kelishilgan muddat hozirdan kamida shuncha keyin
NIGHT_FROM, NIGHT_TO, MORNING_DUE = 22, 8, 10   # tunga to'g'ri kelgan muddat ertalab soat 10:00 ga suriladi
_DT_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2})")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)


def enabled(cfg: "AppConfig") -> bool:
    return bool(cfg.company.screening.deadlines)


def _round5(dt: datetime) -> datetime:
    """Daqiqalarni 5 ga yaxlitlab (yuqoriga) — nomzodga "18:35 gacha" kabi tushunarli vaqt."""
    dt = dt.replace(second=0, microsecond=0)
    extra = (-dt.minute) % 5
    return dt + timedelta(minutes=extra)


def default_due(cfg: "AppConfig", now: datetime | None = None) -> tuple[datetime, str]:
    """Odatiy muddat → (UTC vaqt, sabab). Tunga to'g'ri kelsa — ertalab 10:00 (sababli hol: "tun vaqti")."""
    s = cfg.company.screening
    tz = local_tz(cfg.company.utc_offset_hours)
    n = _now(now)
    due = _round5(n + timedelta(hours=s.deadline_hours)).astimezone(tz)
    if due.hour >= NIGHT_FROM or due.hour < NIGHT_TO:
        day = due.date() if due.hour < NIGHT_TO else due.date() + timedelta(days=1)
        due = datetime(day.year, day.month, day.day, MORNING_DUE, 0, tzinfo=tz)
        return due.astimezone(timezone.utc), "tun vaqti"
    return due.astimezone(timezone.utc), ""


def caps(cfg: "AppConfig", now: datetime | None = None) -> tuple[datetime, datetime]:
    """Uzaytirish chegaralari: (sababsiz eng uzoq, sababli eng uzoq) — UTC."""
    s = cfg.company.screening
    n = _now(now)
    plain, _ = default_due(cfg, n)
    return max(plain, n + timedelta(hours=s.deadline_hours)), n + timedelta(days=s.deadline_max_days)


def parse_local(text: str, cfg: "AppConfig", now: datetime | None = None) -> datetime | None:
    """AI yozgan "YYYY-MM-DD HH:MM" (mahalliy) yoki callsched tushunadigan matn → UTC. Tushunarsiz — None."""
    t = (text or "").strip()
    if not t:
        return None
    m = _DT_RE.search(t)
    tz = local_tz(cfg.company.utc_offset_hours)
    if m:
        y, mo, d, h, mi = (int(x) for x in m.groups())
        try:
            return datetime(y, mo, d, h, mi, tzinfo=tz).astimezone(timezone.utc)
        except ValueError:
            return None
    from .callsched import parse_when
    try:
        return parse_when(t, cfg.company.utc_offset_hours, now=_now(now))
    except ValueError:
        return None


def fmt(iso_or_dt, cfg: "AppConfig") -> str:
    dt = parse_iso(iso_or_dt) if isinstance(iso_or_dt, str) else iso_or_dt
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(local_tz(cfg.company.utc_offset_hours)).strftime("%d.%m.%Y %H:%M")


def _refresh_next(prog: dict) -> None:
    dues = [d["due"] for d in (prog.get("deadlines") or {}).values()
            if d.get("status") == "pending" and not d.get("notified") and d.get("due")]
    if dues:
        prog["dl_next"] = min(dues)
    else:
        prog.pop("dl_next", None)


def open_item(prog: dict, item: str, cfg: "AppConfig", *, agreed: str = "", reason: str = "",
              now: datetime | None = None) -> dict | None:
    """Anketa/testlar so'ralganda muddat ochiladi (bir marta). agreed — AI nomzodga aytgan muddat."""
    if not enabled(cfg) or item not in ITEMS:
        return None
    dls = dict(prog.get("deadlines") or {})
    if item in dls:
        return dls[item]
    n = _now(now)
    due, auto_reason = default_due(cfg, n)
    want = parse_local(agreed, cfg, n)
    if want is not None:
        due = _clamp(cfg, want, bool(reason.strip() or auto_reason), n)
    dls[item] = {"asked_at": _iso(n), "due": _iso(due), "status": "pending",
                 "reason": (reason.strip() or auto_reason)[:200]}
    prog["deadlines"] = dls
    _refresh_next(prog)
    return dls[item]


def _clamp(cfg: "AppConfig", want: datetime, with_reason: bool, now: datetime) -> datetime:
    plain, longest = caps(cfg, now)
    hi = longest if with_reason else plain
    return max(now + MIN_AHEAD, min(want, hi))


def extend(prog: dict, item: str, cfg: "AppConfig", until: str, reason: str = "",
           now: datetime | None = None) -> dict | None:
    """Nomzod bilan yangi muddat kelishildi. Eski muddat o'tishidan oldin bo'lsa — "ogohlantirdi" (minus yo'q)."""
    dls = dict(prog.get("deadlines") or {})
    d = dict(dls.get(item) or {})
    if not d or d.get("status") != "pending":
        return None
    n = _now(now)
    want = parse_local(until, cfg, n)
    if want is None:
        return None
    old = parse_iso(d.get("due"))
    new = _clamp(cfg, want, bool(reason.strip()), n)
    if old is not None and abs((new - old).total_seconds()) < 60:
        return d                                       # o'sha muddat — o'zgarish yo'q
    if old is not None and n <= old + GRACE:
        if new > old:
            d["warned"] = True                         # oldindan ogohlantirdi — inobatga olinadi
    else:
        d["broken"] = True                             # muddat o'tib bo'lgan — minus qoladi
    d["due"] = _iso(new)
    d["ext"] = int(d.get("ext", 0)) + 1
    if reason.strip():
        d["reason"] = reason.strip()[:200]
    dls[item] = d
    prog["deadlines"] = dls
    _refresh_next(prog)
    return d


def complete(prog: dict, item: str, *, refused: bool = False, now: datetime | None = None) -> dict | None:
    """Anketa/test natijalari keldi (yoki nomzod bosh tortdi)."""
    dls = dict(prog.get("deadlines") or {})
    d = dict(dls.get(item) or {})
    if not d or d.get("status") != "pending":
        return None
    n = _now(now)
    due = parse_iso(d.get("due"))
    d["done_at"] = _iso(n)
    if refused:
        d["status"] = "refused"
    else:
        d["status"] = "done"
        on_time = not d.get("broken") and (due is None or n <= due + GRACE)
        d["on_time"] = on_time
        if not on_time:
            d["broken"] = True
    dls[item] = d
    prog["deadlines"] = dls
    _refresh_next(prog)
    return d


def mark_missed(prog: dict, item: str, now: datetime | None = None) -> bool:
    """Fon vazifasi: muddat o'tdi, hech narsa kelmadi → bitta minus (bir marta)."""
    dls = dict(prog.get("deadlines") or {})
    d = dict(dls.get(item) or {})
    if not d or d.get("status") != "pending" or d.get("notified"):
        return False
    d["broken"] = True
    d["notified"] = _iso(_now(now))
    dls[item] = d
    prog["deadlines"] = dls
    _refresh_next(prog)
    return True


def overdue(prog: dict, now: datetime | None = None) -> list[str]:
    n = _now(now)
    out = []
    for item, d in (prog.get("deadlines") or {}).items():
        due = parse_iso(d.get("due"))
        if d.get("status") == "pending" and not d.get("notified") and due is not None and n > due + GRACE:
            out.append(item)
    return out


def marks(prog: dict) -> dict:
    """→ {"punctual": bool, "broken": [item...], "warned": [item...], "pending": [item...]}"""
    dls = prog.get("deadlines") or {}
    broken = [k for k, d in dls.items() if d.get("broken")]
    done_on_time = [k for k, d in dls.items() if d.get("status") == "done" and d.get("on_time")]
    return {"punctual": bool(done_on_time) and not broken, "broken": broken,
            "warned": [k for k, d in dls.items() if d.get("warned")],
            "pending": [k for k, d in dls.items() if d.get("status") == "pending"]}


def score_delta(cfg: "AppConfig", prog: dict) -> tuple[float, list[str]]:
    """Baholashga ta'siri: punktual → +bonus; har bir buzilgan muddat → −jarima. → (delta, sabablar)."""
    s = cfg.company.screening
    m = marks(prog)
    delta, reasons = 0.0, []
    if m["punctual"] and s.punctual_bonus:
        delta += s.punctual_bonus
        reasons.append(f"Punktual: muddatlarga rioya qildi (+{s.punctual_bonus:g})")
    for item in m["broken"]:
        delta -= s.late_penalty
        reasons.append(f"Va'daga xilof: {ITEMS.get(item, item)} kelishilgan muddatda yuborilmadi (−{s.late_penalty:g})")
    return delta, reasons


def summary(cfg: "AppConfig", prog: dict) -> str:
    """HR va baholovchi uchun bir necha qator (bo'sh — muddat bo'lmagan)."""
    dls = prog.get("deadlines") or {}
    if not dls:
        return ""
    lines = []
    for item, d in dls.items():
        name = ITEMS.get(item, item)
        due = fmt(d.get("due"), cfg)
        st = d.get("status")
        if st == "done":
            state = ("o'z vaqtida ✅" if d.get("on_time") else "kechikib ⚠️") + f" ({fmt(d.get('done_at'), cfg)})"
        elif st == "refused":
            state = "bosh tortdi"
        elif d.get("broken"):
            state = "muddat o'tdi, hali yubormadi ⚠️"
        else:
            state = "kutilmoqda"
        extra = []
        if d.get("warned"):
            extra.append("oldindan ogohlantirib muddatni uzaytirdi")
        if d.get("reason"):
            extra.append(f"sabab: {d['reason']}")
        lines.append(f"- {name}: muddat {due} — {state}" + (f" ({'; '.join(extra)})" if extra else ""))
    m = marks(prog)
    if m["punctual"]:
        lines.append("Belgi: ijobiy — punktual")
    elif m["broken"]:
        lines.append(f"Belgi: va'daga xilof (−) × {len(m['broken'])}")
    return "\n".join(lines)


def badge(prog: dict) -> str:
    """Kartochka uchun qisqa belgi."""
    m = marks(prog)
    if m["punctual"]:
        return "✅ punktual"
    if m["broken"]:
        return f"⚠️ va'daga xilof ×{len(m['broken'])}"
    return ""


# ------------------------------------------------------------------ AI ko'rsatmalari
def ask_text(cfg: "AppConfig", item: str, now: datetime | None = None) -> str:
    """Anketa/testlar so'ralayotgan xabar uchun: muddatni aytish va kelishish."""
    if not enabled(cfg):
        return ""
    due, why = default_due(cfg, now)
    local = due.astimezone(local_tz(cfg.company.utc_offset_hours))
    when = local.strftime("%Y-%m-%d %H:%M")
    s = cfg.company.screening
    night = " (odatiy muddat tunga to'g'ri kelgani uchun ertalabgacha)" if why else ""
    return (f" MUDDAT: {ITEMS[item]}ni qachongacha yuborishini nomzod bilan aniq kelish. Taklif qil: {when}"
            f"{night} gacha (bugun/ertaga va soatni aniq ayt). Muddat qulay kelmasa, nomzod sababini aytsa — "
            f"{s.deadline_max_days} kungacha uzaytirish mumkin; sababsiz {s.deadline_hours:g} soatdan oshirma. "
            "Muddatga rioya qilish ham hisobga olinishini bir gapda, do'stona ayt. Kelishilgan (yoki o'zing taklif "
            "qilgan) muddatni deadline_until ga \"YYYY-MM-DD HH:MM\" ko'rinishida yoz; nomzod uzaytirishni so'rasa — "
            "sababini deadline_reason ga.")


def state_lines(cfg: "AppConfig", prog: dict, now: datetime | None = None) -> list[str]:
    """[HOLAT] uchun: ochiq muddatlar va uzaytirish chegaralari."""
    dls = prog.get("deadlines") or {}
    if not dls or not enabled(cfg):
        return []
    n = _now(now)
    out = []
    plain, longest = caps(cfg, n)
    tz = local_tz(cfg.company.utc_offset_hours)
    for item, d in dls.items():
        if d.get("status") != "pending":
            continue
        due = parse_iso(d.get("due"))
        if due is None:
            continue
        left = due - n
        if left.total_seconds() > 0:
            h, rem = divmod(int(left.total_seconds()) // 60, 60)
            when = f"{due.astimezone(tz):%Y-%m-%d %H:%M} gacha (qoldi {h} soat {rem} daq)"
        else:
            when = f"{due.astimezone(tz):%Y-%m-%d %H:%M} edi — MUDDAT O'TDI"
        out.append(f"Muddat ({ITEMS.get(item, item)}): {when}" + ("; nomzod oldindan ogohlantirgan" if d.get("warned")
                                                                    else ""))
    if out:
        out.append("Muddat qoidasi: nomzod uzaytirishni so'rasa — sababsiz eng ko'pi "
                   f"{plain.astimezone(tz):%Y-%m-%d %H:%M} gacha, sababli eng ko'pi "
                   f"{longest.astimezone(tz):%Y-%m-%d %H:%M} gacha. Yangi muddatni deadline_until ga, sababini "
                   "deadline_reason ga yoz. Muddat o'tgan bo'lsa — ayblama: xotirjam eslat va yangi aniq muddat kelish.")
    return out


# ------------------------------------------------------------------ nomzodga xabar (AI'siz)
_MISSED = {
    "uz_latn": "Assalomu alaykum! {item} uchun kelishilgan muddat ({due}) o'tdi. Iltimos, imkon qadar tezroq "
               "yuboring yoki qachon yubora olishingizni yozing. Muddatlarga rioya qilish ham saralashda hisobga "
               "olinadi.",
    "uz_cyrl": "Ассалому алайкум! {item} учун келишилган муддат ({due}) ўтди. Илтимос, имкон қадар тезроқ юборинг "
               "ёки қачон юбора олишингизни ёзинг. Муддатларга риоя қилиш ҳам саралашда ҳисобга олинади.",
    "ru": "Здравствуйте! Согласованный срок ({due}) для пункта «{item}» прошёл. Пожалуйста, отправьте как можно "
          "скорее или напишите, когда сможете. Соблюдение сроков тоже учитывается при отборе.",
    "en": "Hello! The agreed deadline ({due}) for the {item} has passed. Please send it as soon as you can or let us "
          "know when you will. Keeping to deadlines is also taken into account.",
}


def missed_text(cfg: "AppConfig", item: str, due_iso: str, lang: str | None) -> str:
    lang = lang if lang in _MISSED else ("uz_latn" if cfg.company.language == "uz" else cfg.company.language)
    lang = lang if lang in _MISSED else "uz_latn"
    name = ITEM_NAMES.get(item, {}).get(lang, ITEMS.get(item, item))
    if lang == "uz_latn":
        name = name[:1].upper() + name[1:]
    return _MISSED[lang].format(item=name, due=fmt(due_iso, cfg))
