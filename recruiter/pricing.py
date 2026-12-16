"""Gemini API narxlari (pullik tarif, Standard) va xarajatni hisoblash.

Narxlar — USD / 1 mln token. Tekshirilgan sana: 2026-12-15.
source:
- "google"   — Google'ning rasmiy narx sahifasida ko'rilgan (https://ai.google.dev/gemini-api/docs/pricing)
- "press"    — rasmiy sahifada topilmadi; Google sahifasiga tayangan mustaqil manbalardan (aniq emas)
- "estimate" — hech qayerda e'lon qilinmagan; o'xshash modeldan taxmin (masalan, audio kirish = matn × 2)
- "official" — boshqa provayderning (OpenAI, Anthropic, DeepSeek, ...) rasmiy narx sahifasida ko'rilgan (3.0)

Boshqa provayderlar modellari "provayder:model" kaliti bilan (recruiter/providers/catalog.py). Ular uchun
OTHER_CHECKED sanasi — narxlar o'sha kuni rasmiy sahifadan qayta tekshirilgan.

Panel bepul tarifda ham shu narxlar bilan "agar pullik bo'lsa qancha bo'lardi" deb ko'rsatadi.
Narx o'zgarsa — shu faylni yangilang (PRICES va PRICE_CHANGES).
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone

CHECKED = "2026-12-15"
OTHER_CHECKED = "2026-12-16"
SOURCES = {
    "google": "https://ai.google.dev/gemini-api/docs/pricing",
    "openai": "https://developers.openai.com/api/docs/pricing",
    "anthropic": "https://platform.claude.com/docs/en/about-claude/pricing",
    "deepseek": "https://api-docs.deepseek.com/quick_start/pricing",
    "mistral": "https://docs.mistral.ai/inference/pricing",
    "xai": "https://docs.grok.com/developers/models",
    "groq": "https://console.groq.com/docs/models",
}
CONFIRMED_SOURCES = {"google", "official"}


@dataclass(frozen=True)
class Price:
    text_in: float                  # matn/rasm/video kirish
    out: float                      # matn chiqish (fikrlash tokenlari bilan)
    audio_in: float | None = None   # audio kirish (ovozli xabar, qo'ng'iroqda eshitish)
    audio_out: float | None = None  # audio chiqish (TTS, qo'ng'iroqda gapirish)
    cached: float | None = None     # keshdan o'qilgan kirish
    source: str = "google"          # google | official | press | estimate

    @property
    def confirmed(self) -> bool:
        return self.source in CONFIRMED_SOURCES


_FLASH_38 = Price(0.75, 3.75, audio_in=1.50, cached=0.075, source="press")
_FLASH_38_2027 = Price(1.50, 7.50, audio_in=3.00, cached=0.15, source="press")
_LIVE = Price(0.75, 4.50, audio_in=3.00, audio_out=12.00, source="press")

PRICES: dict[str, Price] = {
    # --- matn modellari (suhbat, baholash, reja, ovozni matnga o'girish)
    "gemini-3.8-flash": _FLASH_38,
    "gemini-3.7-flash": _FLASH_38,
    "gemini-3.6-flash": _FLASH_38,
    "gemini-flash-latest": replace(_FLASH_38, source="estimate"),    # taxallus: hozir 3.8 Flash deb hisoblaymiz
    "gemini-3.5-flash-lite": Price(0.30, 2.50, audio_in=0.60, cached=0.03, source="press"),
    "gemini-3.5-flash": Price(1.50, 9.00, cached=0.15),
    "gemini-3.1-flash-lite": Price(0.25, 1.50, audio_in=0.50, cached=0.025),
    "gemini-3-flash-preview": Price(0.50, 3.00, audio_in=1.00, cached=0.05),
    "gemini-2.5-flash": Price(0.30, 2.50, audio_in=1.00, cached=0.03),
    "gemini-2.5-flash-lite": Price(0.10, 0.40, audio_in=0.30, cached=0.01),
    # --- matn → nutq (TTS): kirish matn, chiqish audio
    "gemini-3.8-flash-tts": Price(0.50, 9.00, audio_out=9.00, source="press"),
    "gemini-3.8-flash-lite-tts": Price(0.50, 6.00, audio_out=6.00, source="press"),
    "gemini-3.1-flash-tts-preview": Price(1.00, 20.00, audio_out=20.00),
    "gemini-2.5-flash-preview-tts": Price(0.50, 10.00, audio_out=10.00),
    # --- jonli qo'ng'iroq (Live API): ≈ $0.005/daqiqa eshitish, ≈ $0.018/daqiqa gapirish
    "gemini-4-live": _LIVE,
    "gemini-3.1-flash-live-preview": replace(_LIVE, source="google"),
    "gemini-2.5-flash-native-audio-preview-12-2025": Price(0.50, 2.00, audio_in=3.00, audio_out=12.00),
    # --- boshqa provayderlar (3.0): Standard tarif, qisqa kontekst; tekshirilgan: OTHER_CHECKED
    # OpenAI — developers.openai.com/api/docs/pricing
    "openai:gpt-6-luna": Price(0.10, 0.50, cached=0.01, source="official"),
    "openai:gpt-6.1-terra": Price(1.00, 5.00, cached=0.05, source="official"),
    "openai:gpt-6.2-sol": Price(2.00, 10.00, cached=0.10, source="official"),
    "openai:gpt-6.1-sol": Price(2.00, 10.00, cached=0.10, source="official"),
    "openai:gpt-6-sol": Price(2.00, 10.00, cached=0.20, source="official"),
    "openai:gpt-6.3-astra": Price(8.00, 40.00, cached=0.40, source="official"),
    "openai:gpt-5.6-luna": Price(0.20, 1.20, cached=0.02, source="official"),
    "openai:gpt-5.6-terra": Price(2.00, 12.00, cached=0.20, source="official"),
    "openai:gpt-5.6-sol": Price(5.00, 30.00, cached=0.50, source="official"),
    "openai:gpt-5.5": Price(5.00, 30.00, cached=0.50, source="official"),
    "openai:gpt-5.4": Price(2.50, 15.00, cached=0.25, source="official"),
    # Anthropic — platform.claude.com/docs/en/about-claude/pricing (Haiku: so'rov ≤100K token narxi)
    "anthropic:claude-haiku-5-5": Price(0.10, 0.50, cached=0.01, source="official"),
    "anthropic:claude-sonnet-5-5": Price(2.00, 10.00, cached=0.10, source="official"),
    "anthropic:claude-opus-5-5": Price(4.00, 20.00, cached=0.20, source="official"),
    # DeepSeek — api-docs.deepseek.com (kunduzgi, ya'ni yuqoriroq narx; kechasi ikki baravar arzon)
    "deepseek:deepseek-flash": Price(0.30, 1.20, cached=0.006, source="official"),
    "deepseek:deepseek-v4-pro": Price(1.32, 3.96, cached=0.044, source="official"),
    # Mistral — docs.mistral.ai/inference/pricing
    "mistral:mistral-large-4-0": Price(0.70, 2.10, source="official"),
    "mistral:mistral-large": Price(0.70, 2.10, source="official"),
    # xAI — docs.grok.com/developers/models (200K tokengacha)
    "xai:grok-4.7": Price(2.00, 6.00, cached=0.50, source="official"),
    "xai:grok-4.6": Price(2.00, 6.00, cached=0.50, source="official"),
    "xai:grok-4.5": Price(2.00, 6.00, cached=0.30, source="official"),
    "xai:grok-4.3": Price(1.25, 2.50, cached=0.20, source="official"),
    # Groq — console.groq.com/docs/models
    "groq:openai/gpt-oss-120b": Price(0.33, 0.71, source="official"),
    "groq:openai/gpt-oss-20b": Price(0.17, 0.36, source="official"),
}

# Sana bo'yicha narx o'zgarishi: shu kundan (UTC) boshlab yangi narx. Google 3.6–3.8 Flash narxini 2027-01-01 dan
# ikki baravar oshirishini e'lon qilgan.
PRICE_CHANGES: dict[str, dict[str, Price]] = {
    "2027-01-01": {
        "gemini-3.8-flash": _FLASH_38_2027,
        "gemini-3.7-flash": _FLASH_38_2027,
        "gemini-3.6-flash": _FLASH_38_2027,
        "gemini-flash-latest": replace(_FLASH_38_2027, source="estimate"),
        "gemini-3.8-flash-tts": Price(1.00, 18.00, audio_out=18.00, source="press"),
        "gemini-3.8-flash-lite-tts": Price(1.00, 12.00, audio_out=12.00, source="press"),
    },
}

# Audio tokenlar uchun narx ajratilmagan eski yozuvlarda: qaysi maqsadda hammasi audio deb hisoblanadi
AUDIO_IN_PURPOSES = {"stt", "call"}
AUDIO_OUT_PURPOSES = {"tts", "call"}
CATEGORY = {"tts": "voice", "stt": "voice", "call": "calls"}     # qolgani — "text" (yozishma, baholash, reja...)


def _lookup(table: dict[str, Price], model: str) -> Price | None:
    m = model.removeprefix("models/")
    if m in table:
        return table[m]
    # "gemini-3.8-flash-001" kabi versiyali nomlar: eng uzun mos prefiks
    best = max((k for k in table if m.startswith(k + "-")), key=len, default=None)
    return table[best] if best else None


def price(model: str, day: str | date | None = None) -> Price | None:
    """Model narxi shu kunga (YYYY-MM-DD, UTC). Noma'lum model — None."""
    d = day.isoformat() if isinstance(day, date) else (day or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    for since in sorted(PRICE_CHANGES, reverse=True):
        if d >= since and (p := _lookup(PRICE_CHANGES[since], model)):
            return p
    return _lookup(PRICES, model)


def cost(model: str, inp: int, out: int, cached: int = 0, *, audio_in: int = 0, audio_out: int = 0,
         purpose: str = "", day: str | date | None = None) -> float:
    """So'rov(lar) narxi, USD. inp — barcha kirish tokenlari (kesh va audio ichida), out — barcha chiqish tokenlari."""
    p = price(model, day)
    if p is None:
        return 0.0
    if not audio_in and not audio_out:           # turlarga ajratilmagan yozuv — maqsadiga qarab
        if purpose in AUDIO_IN_PURPOSES:
            audio_in = max(0, inp - cached)
        if purpose in AUDIO_OUT_PURPOSES:
            audio_out = out
    audio_in, audio_out = min(audio_in, max(0, inp - cached)), min(audio_out, out)
    text_in = max(0, inp - cached - audio_in)
    usd = (text_in * p.text_in + audio_in * (p.audio_in if p.audio_in is not None else p.text_in)
           + cached * (p.cached if p.cached is not None else p.text_in)
           + (out - audio_out) * p.out + audio_out * (p.audio_out if p.audio_out is not None else p.out))
    return usd / 1_000_000


def row_cost(r: dict) -> float:
    return cost(r["model"], r["input_tokens"], r["output_tokens"], r.get("cache_read_tokens") or 0,
                audio_in=r.get("audio_in_tokens") or 0, audio_out=r.get("audio_out_tokens") or 0,
                purpose=r.get("purpose") or "", day=r.get("day"))


def usage_parts(u: dict | None) -> dict:
    """REST javobidagi usageMetadata → {inp, out, cached, audio_in, audio_out} (audio — modallik bo'yicha)."""
    u = u or {}

    def audio(key: str) -> int:
        return sum(int(d.get("tokenCount") or 0) for d in u.get(key) or []
                   if isinstance(d, dict) and str(d.get("modality", "")).upper() == "AUDIO")
    return {"inp": int(u.get("promptTokenCount") or 0),
            "out": int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0),
            "cached": int(u.get("cachedContentTokenCount") or 0),
            "audio_in": audio("promptTokensDetails"), "audio_out": audio("candidatesTokensDetails")}


def live_audio(details) -> int:
    """google-genai Live usage_metadata.*_tokens_details (ModalityTokenCount ro'yxati) → audio tokenlar soni."""
    n = 0
    for d in details or []:
        mod = getattr(d, "modality", None) if not isinstance(d, dict) else d.get("modality")
        cnt = getattr(d, "token_count", None) if not isinstance(d, dict) else d.get("token_count")
        if "AUDIO" in str(getattr(mod, "value", mod) or "").upper():
            n += int(cnt or 0)
    return n


def summary(rows: list[dict], *, today: date, month_start: date) -> dict:
    """Panel uchun xarajat: bugun, shu oy (boshidan), oy oxirigacha prognoz, turlari bo'yicha, qo'ng'iroq daqiqalari.
    rows — db.usage_since(...) qatorlari (kun UTC)."""
    t, mtd = today.isoformat(), month_start.isoformat()
    out = {"today": 0.0, "month": 0.0, "last30": 0.0, "by_kind": {"text": 0.0, "voice": 0.0, "calls": 0.0},
           "call_minutes": 0.0, "requests": 0, "models": {}}
    by_purpose: dict[str, list] = {}       # shu oy: maqsad → [USD, so'rovlar soni] (nima ko'p sarflayotganini ko'rish)
    since30 = (today - timedelta(days=29)).isoformat()
    for r in rows:
        usd = row_cost(r)
        day = r["day"]
        if day >= since30:
            out["last30"] += usd
        if day >= mtd:
            out["month"] += usd
            out["by_kind"][CATEGORY.get(r.get("purpose") or "", "text")] += usd
            bp = by_purpose.setdefault(r.get("purpose") or "other", [0.0, 0])
            bp[0] += usd
            bp[1] += int(r.get("calls") or 0)
            out["requests"] += int(r.get("calls") or 0)
            if r.get("purpose") == "call":
                out["call_minutes"] += (r.get("seconds") or 0) / 60
            p = price(r["model"], day)
            out["models"][r["model"]] = "unknown" if p is None else p.source
        if day == t:
            out["today"] += usd
    days = calendar.monthrange(today.year, today.month)[1]
    elapsed = (today - month_start).days + 1
    out["forecast"] = out["month"] / elapsed * days if elapsed else 0.0
    for k in ("today", "month", "last30", "forecast"):
        out[k] = round(out[k], 2)
    out["by_kind"] = {k: round(v, 2) for k, v in out["by_kind"].items()}
    out["by_purpose"] = [{"purpose": k, "usd": round(v[0], 3), "requests": v[1]}
                         for k, v in sorted(by_purpose.items(), key=lambda kv: -kv[1][0])]
    out["call_minutes"] = round(out["call_minutes"], 1)
    out["estimated"] = sorted(m for m, s in out["models"].items() if s not in CONFIRMED_SOURCES)
    out["checked"] = CHECKED
    return out
