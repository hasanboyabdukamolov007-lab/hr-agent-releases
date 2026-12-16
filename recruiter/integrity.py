"""2.6.0: halollik nazorati — testlar AI yoki boshqa odam yordamida yechilganini bildiruvchi belgilar (kodda, AI'siz).

Belgilar ayblov emas, faqat signal: agent nomzoddan bir marta muloyim aniqlashtirish so'raydi, baholovchi AI esa
butun yozishmani ko'rib, halollik bahosini beradi (ok / doubtful / dishonest). Yakuniy qaror — HR'da.

Signallar:
- onlayn test natijasi so'ralgandan juda tez keldi (IQ testi odatda 20–25 daqiqa oladi);
- natija dalilsiz (skrinshot/fayl yoki test sayti havolasi yo'q, faqat raqam yozilgan);
- IQ juda yuqori (≥140) — suhbatda qayta tekshirish tavsiya etiladi;
- uzun javob odam yozishi mumkin bo'lmagan tezlikda keldi (nusxa ko'chirilgan);
- javobda AI matniga xos belgilar (markdown, sarlavhali ro'yxatlar, "Albatta!", "Xulosa qilib aytganda", ...).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from .db import parse_iso

if TYPE_CHECKING:
    from .config import AppConfig
    from .db import DB

MIN_MINUTES_IQ = 10          # IQ testi natijasi shundan tez kelsa — shubhali
MIN_MINUTES_OTHER = 4        # shaxsiyat testi (16Personalities ~10 daqiqa)
HIGH_IQ = 140
LONG_ANSWER = 280            # shundan uzun javoblar tezligi tekshiriladi
MAX_CHARS_PER_SEC = 6.0      # tez yozuvchi ham telefonda ~3–5 belgi/s; undan tez — nusxa ko'chirilgan bo'lishi mumkin
PROOF_KINDS = ("photo", "file", "resume")
_TEST_LINK = re.compile(r"https?://\S*(mensa|16personalities|iqtest|test)\S*", re.IGNORECASE)
_AI_PHRASES = [
    "albatta!", "xulosa qilib aytganda", "xulosa qilib", "umuman olganda,", "shuni ta'kidlash joizki",
    "as an ai", "certainly!", "in conclusion", "i hope this helps",
    "конечно!", "в заключение", "надеюсь, это поможет", "важно отметить",
    "chatgpt", "gpt-", "openai", "sun'iy intellekt sifatida",
]
_MD = re.compile(r"(\*\*[^*\n]{2,}\*\*|^#{1,4}\s|^\s*[-•*]\s.+\n\s*[-•*]\s.+\n\s*[-•*]\s)", re.MULTILINE)


def enabled(cfg: "AppConfig") -> bool:
    return bool(cfg.company.screening.honesty_check)


def _min_minutes(cfg: "AppConfig", tid: str) -> int:
    t = next((x for x in cfg.company.screening.tests if x.id == tid), None)
    name = f"{tid} {t.title if t else ''}".lower()
    return MIN_MINUTES_IQ if ("iq" in name or "mensa" in name) else MIN_MINUTES_OTHER


def ai_markers(text: str) -> list[str]:
    """Matndagi AI uslubi belgilari (bo'sh — belgi yo'q)."""
    low = (text or "").lower()
    found = [p.strip(" !,") for p in _AI_PHRASES if p in low]
    if _MD.search(text or ""):
        found.append("markdown formatlash (sarlavha, qalin matn yoki ro'yxat)")
    return found[:4]


def _flag(prog: dict, kind: str, detail: str, *, strong: bool, tid: str = "") -> None:
    it = dict(prog.get("integrity") or {})
    flags = list(it.get("flags") or [])
    key = f"{kind}:{tid}"
    if any(f"{f.get('kind')}:{f.get('tid', '')}" == key for f in flags):
        return
    flags.append({"kind": kind, "detail": detail[:300], "strong": strong, "tid": tid,
                  "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    it["flags"] = flags[-12:]
    prog["integrity"] = it


def check_results(cfg: "AppConfig", db: "DB", cid: int, prog: dict, new_results: dict[str, str]) -> None:
    """Yangi kelgan onlayn test natijalari: qanchalik tez keldi, dalil bormi, IQ juda yuqorimi."""
    if not enabled(cfg) or not new_results:
        return
    from .screening import parse_iq
    asked = parse_iso((prog.get("deadlines") or {}).get("tests", {}).get("asked_at") or prog.get("ext_asked_at"))
    now = datetime.now(timezone.utc)
    msgs = db.get_messages(cid, limit=60)
    since = [m for m in msgs if m["role"] == "candidate"
             and (asked is None or (parse_iso(m["created_at"]) or now) >= asked)]
    has_proof = any(m.get("kind") in PROOF_KINDS or _TEST_LINK.search(m.get("text") or "") for m in since)
    for tid, val in new_results.items():
        if (val or "").strip().lower() in ("bermadi", "-", ""):
            continue
        if asked is not None:
            mins = (now - asked).total_seconds() / 60
            need = _min_minutes(cfg, tid)
            if mins < need:
                _flag(prog, "too_fast", f"{tid}: natija so'ralgandan {mins:.0f} daqiqada keldi (test odatda "
                                        f"{need}+ daqiqa oladi)", strong=True, tid=tid)
        if not has_proof:
            _flag(prog, "no_proof", f"{tid}: natija faqat matn bilan yozildi (skrinshot yoki havola yo'q)",
                  strong=False, tid=tid)
        iq = parse_iq(val) if ("iq" in tid.lower() or "mensa" in tid.lower()) else None
        if iq is not None and iq >= HIGH_IQ:
            _flag(prog, "high_iq", f"IQ {iq} — juda yuqori, yuzma-yuz suhbatda qayta tekshirish tavsiya etiladi",
                  strong=False, tid=tid)


def check_message(cfg: "AppConfig", db: "DB", cid: int, prog: dict) -> None:
    """Nomzodning oxirgi xabari: AI uslubi belgilari va yozish tezligi (faqat uzun, matnli javoblar)."""
    if not enabled(cfg):
        return
    msgs = db.get_messages(cid, limit=12)
    last = next((m for m in reversed(msgs) if m["role"] == "candidate"), None)
    if not last or last.get("kind") not in (None, "text") or int(prog.get("integ_seen") or 0) >= int(last["id"]):
        return
    prog["integ_seen"] = int(last["id"])
    text = last.get("text") or ""
    marks = ai_markers(text)
    if marks and len(text) >= 120:
        _flag(prog, "ai_style", "AI matniga xos belgilar: " + ", ".join(marks) + f" — «{text[:120]}…»",
              strong=len(marks) >= 2 or len(text) >= LONG_ANSWER, tid=f"m{last['id']}")
    if len(text) >= LONG_ANSWER:
        prev = next((m for m in reversed(msgs) if m["id"] < last["id"] and m["role"] in ("agent", "hr")), None)
        t0, t1 = parse_iso(prev["created_at"]) if prev else None, parse_iso(last["created_at"])
        if t0 and t1:
            secs = max((t1 - t0).total_seconds(), 1.0)
            cps = len(text) / secs
            if cps > MAX_CHARS_PER_SEC:
                _flag(prog, "fast_typing", f"{len(text)} belgili javob {secs:.0f} soniyada keldi "
                                           f"(~{cps:.0f} belgi/s — nusxa ko'chirilgan bo'lishi mumkin)",
                      strong=True, tid=f"m{last['id']}")


def strong_flags(prog: dict) -> list[dict]:
    return [f for f in (prog.get("integrity") or {}).get("flags") or [] if f.get("strong")]


def needs_verification(prog: dict) -> bool:
    """Kuchli belgi bor va nomzoddan hali aniqlashtirish so'ralmagan."""
    it = prog.get("integrity") or {}
    return bool(strong_flags(prog)) and not it.get("verify_asked")


def unverified_tests(prog: dict) -> set[str]:
    """Natijasi tasdiqlanmagan onlayn testlar (juda tez keldi) — filtrda "aniqlash kerak" hisoblanadi."""
    return {f.get("tid") for f in (prog.get("integrity") or {}).get("flags") or [] if f.get("kind") == "too_fast"}


def verify_instruction(cfg: "AppConfig", prog: dict) -> str:
    fl = strong_flags(prog)
    what = "; ".join(f["detail"] for f in fl[-2:])
    return ("HALOLLIK TEKSHIRUVI (bir marta): tizim shubhali belgi sezdi — " + what + ". Nomzodni AYBLAMA va bu belgini "
            "aytma. Muloyim, samimiy ohangda, bitta savol bilan aniqlashtir: masalan, testni o'zi topshirganini va "
            "natija sahifasining skrinshotini so'ra, yoki oxirgi javobini 1–2 gapda o'z so'zlari bilan, misol keltirib "
            "tushuntirib berishini iltimos qil. Bir gapda eslat: natijalar yuzma-yuz suhbatda qayta tekshiriladi va "
            "halol javob hamma uchun adolatli saralash uchun muhim. hr_note ga qisqa yoz.")


def summary(prog: dict) -> str:
    """Baholovchi va HR uchun (bo'sh — belgi yo'q)."""
    it = prog.get("integrity") or {}
    flags = it.get("flags") or []
    if not flags:
        return ""
    lines = [f"- {'⚠️' if f.get('strong') else '•'} {f.get('detail')}" for f in flags]
    if it.get("verify_asked"):
        lines.append("- Nomzoddan aniqlashtirish so'raldi (javobi yozishmada)")
    return "\n".join(lines)
