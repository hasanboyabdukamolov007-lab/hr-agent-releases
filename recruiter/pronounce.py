"""3.12.0: talaffuz ro'yxati — ovozda nom va so'zlarni to'g'ri aytish (masalan «Rocket» → «Roket»).

Har agent uchun alohida (ombor kaliti `pronounce`, agent doirasida). Faqat OVOZGA ketadigan matnga qo'llanadi
(Gemini TTS, ElevenLabs, jonli qo'ng'iroq ko'rsatmasi) — yozma xabarlar o'zgarmaydi.
"""
from __future__ import annotations

import re

KEY = "pronounce"
MAX_ITEMS = 50
MAX_LEN = 60


def clean(items) -> list[dict]:
    """[{"w": yozilishi, "s": aytilishi}, ...] — bo'sh, takror va uzunlarini tashlaydi."""
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        w = " ".join(str(it.get("w") or "").split())[:MAX_LEN]
        s = " ".join(str(it.get("s") or "").split())[:MAX_LEN]
        if not w or not s or w.lower() == s.lower() or w.lower() in seen:
            continue
        seen.add(w.lower())
        out.append({"w": w, "s": s})
        if len(out) >= MAX_ITEMS:
            break
    return out


def items(workspace: str | None) -> list[dict]:
    if not workspace:
        return []
    try:
        from .settings import get_store
        return clean(get_store().get(workspace, KEY, None, inherit=False))
    except Exception:  # noqa: BLE001  — ombor yo'q (testlar, eski baza)
        return []


def apply(text: str, its: list[dict]) -> str:
    """Matndagi yozilishlarni aytilishi bilan almashtiradi (butun so'z, katta-kichik harf farqsiz)."""
    if not text or not its:
        return text
    for it in sorted(its, key=lambda x: -len(x["w"])):
        text = re.sub(rf"(?<![\w']){re.escape(it['w'])}(?![\w'])", it["s"].replace("\\", "\\\\"), text,
                      flags=re.IGNORECASE)
    return text


def hint(its: list[dict]) -> str:
    """Jonli qo'ng'iroq / telefon agenti ko'rsatmasi uchun qator (bo'sh ro'yxatda — bo'sh)."""
    if not its:
        return ""
    pairs = "; ".join(f"«{it['w']}» — «{it['s']}» deb ayt" for it in its[:MAX_ITEMS])
    return f"\n\nTalaffuz: bu so'zlarni ovozda shunday ayt (yozuvda o'zgartirma): {pairs}."


_MISREAD = re.compile(r"ck|c(?!h)|w|x|qu", re.IGNORECASE)
_SAY = {"ck": "k", "c": "k", "w": "v", "x": "ks", "qu": "kv"}


def guess(word: str) -> str:
    """Lotin yozuvidagi nom o'zbekcha qanday aytiladi — taxmin (c→k, ck→k, w→v, x→ks, qu→kv)."""
    def one(m: re.Match) -> str:
        t = m.group(0)
        say = _SAY[t.lower()]
        return say.capitalize() if t[0].isupper() else say
    return _MISREAD.sub(one, word)


def suggest(names, its: list[dict]) -> list[dict]:
    """Kompaniya/agent nomlaridan noto'g'ri o'qilishi mumkin bo'lganlari uchun taklif (ro'yxatda yo'qlari)."""
    have = {it["w"].lower() for it in its}
    out, seen = [], set()
    for name in names:
        for word in re.findall(r"[A-Za-z][A-Za-z'’ʻʼ-]{2,}", str(name or "")):
            if word.lower() in have or word.lower() in seen or not _MISREAD.search(word):
                continue
            seen.add(word.lower())
            say = guess(word)
            if say.lower() != word.lower():
                out.append({"w": word, "s": say})
    return out[:5]
