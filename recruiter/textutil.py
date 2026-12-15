"""Matn yordamchilari: kirill→lotin, kalit so'z qidirish, vaqt."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh",
    "ъ": "'", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya", "ў": "o'", "қ": "q", "ғ": "g'",
    "ҳ": "h",
}
_APOS = str.maketrans({"ʻ": "'", "ʼ": "'", "‘": "'", "’": "'", "`": "'"})


def to_latin(text: str) -> str:
    """Kichik harflarga o'tkazib, kirill (o'zbek/rus) yozuvni lotinga o'giradi."""
    low = text.lower().translate(_APOS)
    return "".join(_CYR.get(ch, ch) for ch in low)


def contains_any(text: str, keywords: list[str]) -> bool:
    lat = to_latin(text)
    return any(to_latin(k) in lat for k in keywords if k.strip())


def match_vacancy(text: str, aliases: dict[str, list[str]]) -> str | None:
    """Matnda bitta vakansiya aniq tilga olingan bo'lsa — uning slug'ini qaytaradi."""
    lat = to_latin(text)
    hits = [slug for slug, words in aliases.items()
            if any(re.search(r"(?<![a-z'])" + re.escape(to_latin(w)), lat) for w in words if w.strip())]
    return hits[0] if len(hits) == 1 else None


def normalize_phone(raw: str, country_code: str = "998") -> str:
    """Telefon raqamini +<kod><raqam> ko'rinishiga keltiradi; aniqlab bo'lmasa bo'sh qator.
    O'zbekiston (998) uchun 9 xonali mahalliy raqam qabul qilinadi; boshqa davlatlar uchun to'liq xalqaro raqam."""
    digits = re.sub(r"\D", "", raw or "")
    cc = re.sub(r"\D", "", country_code or "")
    if not digits:
        return ""
    if cc == "998":
        if len(digits) == 9:
            digits = "998" + digits
        return f"+{digits}" if len(digits) == 12 and digits.startswith("998") else ""
    if (raw or "").strip().startswith("+") and 8 <= len(digits) <= 15:
        return f"+{digits}"
    if cc and digits.startswith(cc) and 8 <= len(digits) <= 15:
        return f"+{digits}"
    return ""


def local_tz(offset_hours: float) -> timezone:
    return timezone(timedelta(hours=offset_hours))


def local_now(offset_hours: float) -> datetime:
    return datetime.now(local_tz(offset_hours))


WEEKDAYS = ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"]


def human_now(offset_hours: float) -> str:
    n = local_now(offset_hours)
    return f"{n:%Y-%m-%d %H:%M}, {WEEKDAYS[n.weekday()]}"


def within_hours(offset_hours: float, start: str, end: str, now: datetime | None = None) -> bool:
    """Mahalliy vaqt [start, end) oralig'idami. start > end bo'lsa — tungi oraliq (masalan 22:00–06:00)."""
    n = (now or datetime.now(timezone.utc)).astimezone(local_tz(offset_hours))
    try:
        sh, sm = (int(x) for x in start.split(":"))
        eh, em = (int(x) for x in end.split(":"))
    except ValueError:  # sozlamada noto'g'ri format — xavfsiz standart: 09:00–20:00
        sh, sm, eh, em = 9, 0, 20, 0
    cur, a, b = n.hour * 60 + n.minute, sh * 60 + sm, eh * 60 + em
    if a <= b:
        return a <= cur < b
    return cur >= a or cur < b


def short(text: str, n: int = 160) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


_XL_BAD = re.compile(r"[\[\]:*?/\\]")


def sheet_title(text: str, used: set[str] | None = None) -> str:
    """Excel varag'i nomi: taqiqlangan belgilarsiz, 31 belgigacha, takrorlanmas."""
    base = _XL_BAD.sub("-", text).strip("' ")[:31] or "Varaq"
    title, n = base, 2
    while used is not None and title.lower() in used:
        suffix = f" ({n})"
        title, n = base[: 31 - len(suffix)] + suffix, n + 1
    if used is not None:
        used.add(title.lower())
    return title


def fmt_local(iso: str | None, offset_hours: float) -> str:
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(local_tz(offset_hours)).strftime("%d.%m.%Y %H:%M")
