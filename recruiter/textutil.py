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


# ============================================================================ 2.9.0: lotin → kirill, til aniqlash
# Paneldagi `toCyrillic` (static/i18n.js) bilan bir xil qoidalar: {o'zgaruvchi}lar va brend nomlari o'zgarmaydi.
_KEEP = re.compile(r"^(base|DeepSeek|OpenRouter|xAI|URL|Anthropic|Claude|Mistral|Groq|Grok|Gemini|Google|AI|API|"
                   r"Telegram|Excel|Word|HR|HR-Agent|Heidelberg|Studio|Enter|UTC|ID|Hash|TTS|MB|ALCANA|username|"
                   r"development|tools|Live|Oʻzbekcha|Ўзбекча|Русский|English|gemini-…|my\.telegram\.org|"
                   r"px|Payme|Click|Merchant|HRA1|UZS)$")
_BRANDS = ("OpenAI", "HR-Agent", "Telegram", "Gemini", "Excel", "Word", "Google", "API", "AI", "HR", "ALCANA",
           "Studio", "my.telegram.org")
_FIX = {"компютер": "компьютер", "литсенз": "лиценз"}
_SINGLE = {"a": "а", "b": "б", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "ҳ", "i": "и", "j": "ж", "k": "к",
           "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "қ", "r": "р", "s": "с", "t": "т", "u": "у",
           "v": "в", "x": "х", "y": "й", "z": "з", "c": "с", "w": "в"}
_APOS_CH = "ʻʼ'‘’`"
_LAT_WORD = re.compile(r"^[a-zʻʼ]+$")
_LETTER = re.compile(r"[a-zʻʼ]")


def _cyr_word0(w: str) -> str:
    if _KEEP.match(w) or w[:1] in "@#" or (re.search(r"[A-Z].*[A-Z]", re.sub(r"^[A-Z]", "", w))
                                           and not re.search(r"[ʻʼ]", w)):
        return w
    out, i, lw = [], 0, w.lower()
    while i < len(w):
        c, n, up = lw[i], lw[i + 1] if i + 1 < len(lw) else "", w[i] != lw[i]
        r, step = None, 1
        if c in "og" and n and n in _APOS_CH:
            r, step = ("ў" if c == "o" else "ғ"), 2
        elif c == "s" and n == "h":
            r, step = "ш", 2
        elif c == "c" and n == "h":
            r, step = "ч", 2
        elif c == "y" and n == "o" and (lw[i + 2] if i + 2 < len(lw) else "") not in _APOS_CH:
            r, step = "ё", 2
        elif c == "y" and n == "u":
            r, step = "ю", 2
        elif c == "y" and n == "a":
            r, step = "я", 2
        elif c == "y" and n == "e":
            r, step = "е", 2
        elif c == "e" and (i == 0 or not _LETTER.match(lw[i - 1])):
            r = "э"
        elif c in _APOS_CH:
            r = "ъ" if i > 0 else w[i]
        elif c in _SINGLE:
            r = _SINGLE[c]
        if r is None:
            out.append(w[i])
            i += 1
            continue
        out.append(r.upper() if up else r)
        i += step
    return "".join(out)


def _cyr_word(w: str) -> str:
    for b in _BRANDS:
        if w.startswith(b) and len(w) > len(b) and _LAT_WORD.match(w[len(b):]):
            return b + _cyr_word(w[len(b):])
    r0 = _cyr_word0(w)
    for a, b in _FIX.items():
        if r0.lower().startswith(a):
            return (b[0].upper() + b[1:] if r0[0] == r0[0].upper() else b) + r0[len(a):]
    return r0


def to_cyrillic(text: str) -> str:
    """O'zbek lotin → o'zbek kirill. {o'zgaruvchi}lar, brend va texnik nomlar (SVG, DPI, mm …) o'zgarmaydi."""
    parts = re.split(r"(\{[^}]*\}|[A-Za-zʻʼ'‘’\-.…@#]+)", text or "")
    res = []
    for p in parts:
        if not p or p[0] == "{" or not re.search(r"[A-Za-z]", p) or _KEEP.match(p):
            res.append(p)
            continue
        res.append("".join(_cyr_word(q) if re.search(r"[A-Za-z]", q) else q for q in re.split(r"([.\-…]+)", p)))
    return "".join(res)


_RU_ONLY = re.compile(r"[ыэщъЫЭЩЪ]")
_UZ_CYR = re.compile(r"[ўқғҳЎҚҒҲ]")
_CYR_ANY = re.compile(r"[а-яёА-ЯЁ]")
_EN_WORDS = re.compile(r"\b(the|and|is|are|you|your|i|my|want|need|please|hello|hi|what|how|can|price|order)\b", re.I)
_UZ_WORDS = re.compile(r"\b(va|uchun|bilan|men|siz|kerak|qancha|narx|salom|assalomu|rahmat|bor|yo'q|ha|yoq|"
                       r"qilmoqchi|kerakmi|bo'ladi|mumkin)\b", re.I)


def detect_lang(text: str, default: str = "uz") -> str:
    """Qisqa xabar tilini taxminiy aniqlaydi: uz | uz_cyrl | ru | en (AI'siz shablon suhbati uchun)."""
    t = (text or "").strip()
    if not t:
        return default
    if _CYR_ANY.search(t):
        if _UZ_CYR.search(t):
            return "uz_cyrl"
        if _RU_ONLY.search(t):
            return "ru"
        lat = to_latin(t)
        return "uz_cyrl" if _UZ_WORDS.search(lat) else "ru"
    en, uz = len(_EN_WORDS.findall(t)), len(_UZ_WORDS.findall(t.translate(_APOS)))
    if en > uz:
        return "en"
    if uz:
        return "uz"
    return default
