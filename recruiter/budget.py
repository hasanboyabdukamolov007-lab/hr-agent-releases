"""Kunlik AI xarajati chegarasi (Sozlamalar → AI → «Kunlik chegara, $»).

Bugungi (UTC kuni) taxminiy xarajat usage jadvalidan hisoblanadi (recruiter/pricing.py narxlari bilan).
Chegara to'lsa: matnli AI so'rovlari, ovoz (STT/TTS) va jonli qo'ng'iroqlar ertangi kungacha to'xtaydi —
nomzodlarning xabarlari saqlanadi va chegara yangilangach (UTC yarim tun, Toshkentda 05:00) javob beriladi.
0 — chegara yo'q (standart).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from . import pricing

log = logging.getLogger("recruiter.budget")
CACHE_SECONDS = 30.0        # bazadan qayta hisoblash oralig'i (har so'rovda emas)


def utc_day(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")


def spent_on(db, day: str) -> float:
    """Shu UTC kunidagi taxminiy xarajat (USD)."""
    return sum(pricing.row_cost(r) for r in db.usage_since(1) if r.get("day") == day)


def seconds_to_reset(now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (nxt - now).total_seconds())


class Budget:
    def __init__(self, db, limit: float = 0.0):
        self.db = db
        self.limit = float(limit or 0)
        self._day = ""
        self._spent = 0.0
        self._at = -1e9

    def spent_today(self) -> float:
        if self.db is None:
            return 0.0
        day = utc_day()
        if day != self._day or time.monotonic() - self._at > CACHE_SECONDS:
            try:
                self._spent = spent_on(self.db, day)
            except Exception:  # noqa: BLE001 — hisob o'qilmasa ham agent ishlayversin
                log.warning("Bugungi xarajat hisoblanmadi", exc_info=True)
            self._day, self._at = day, time.monotonic()
        return self._spent

    def add(self, usd: float) -> None:
        """Yangi so'rov narxi (keshni bazani qayta o'qimasdan yangilash uchun)."""
        if self._day == utc_day():
            self._spent += max(0.0, usd)

    def exceeded(self) -> bool:
        return self.limit > 0 and self.spent_today() >= self.limit

    def message(self) -> str:
        return (f"Bugungi AI xarajati chegarasi (${self.limit:.2f}) to'ldi — AI ertangi kungacha to'xtab turadi "
                "(chegara UTC yarim tunda, Toshkentda soat 05:00 da yangilanadi). Chegarani Sozlamalar → AI "
                "bo'limida o'zgartirish mumkin.")
