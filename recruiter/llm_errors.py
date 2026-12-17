"""AI provayderlari uchun umumiy xatolar."""
from __future__ import annotations


class LLMError(RuntimeError):
    pass


class SchemaError(LLMError):
    """3.0: model javobi so'ralgan JSON sxemaga mos kelmadi. "auto" rejimida bir pog'ona kuchliroq modelga
    o'tish uchun alohida tur (boshqa LLMError'lar — tarmoq, filtr — bunday ko'tarilmaydi)."""


class LLMQuotaError(LLMError):
    """Provayder limiti tugadi (masalan, Gemini bepul tarifining kunlik limiti).
    Bu nomzodning "xatosi" emas — agent kutib turadi va limit tiklangach davom etadi."""

    def __init__(self, message: str, retry_after: float = 3600, daily: bool = True):
        super().__init__(message)
        self.retry_after = retry_after
        self.daily = daily


class LLMSetupError(LLMQuotaError):
    """Sozlash muammosi: kalit yo'q yoki noto'g'ri, model nomi xato. Bu ham nomzodning xatosi emas — agent
    xabarlarni saqlab turadi, rahbarga aytadi va muammo tuzatilgach (kalit .env ga yozilgach) o'zi davom etadi."""

    def __init__(self, message: str, retry_after: float = 60):
        super().__init__(message, retry_after=retry_after, daily=False)


PAUSED_MESSAGE = "AI pauzada (paneldagi «AI'ni pauza qilish» tugmasi) — davom ettirilmaguncha AI ishlatilmaydi"


class AIPausedError(LLMError):
    """2.6.5: rahbar panelda AI'ni pauza qilgan. Bu xato ham, limit ham emas — so'rov yuborilmaydi, ish
    pauza tugagach davom etadi (xabarlar saqlangan)."""

    def __init__(self, message: str = PAUSED_MESSAGE):
        super().__init__(message)


def owner_paused(db) -> bool:
    """2.6.5: umumiy pauza yoqilganmi. Bayroq Recruiter.paused orqali DB obyektiga qo'yiladi — shu sabab DB oladigan
    har bir AI yo'li (LLM, ovozni matnga o'girish, ovoz yaratish) o'zi tekshira oladi."""
    return bool(getattr(db, "ai_paused", False))
