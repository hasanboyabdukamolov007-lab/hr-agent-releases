"""AI provayderlari uchun umumiy xatolar."""
from __future__ import annotations


class LLMError(RuntimeError):
    pass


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
