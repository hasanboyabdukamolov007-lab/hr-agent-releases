"""Amaldagi cheklovlar va ulardan foydalanish.

Cheklovlar har bir ish maydoni (workspace) uchun alohida hisoblanadi: rollar — yoqilgan rollar soni, kanallar —
«Aloqa kanallari» sahifasida yoqilgan kanallar (Telegram akkaunti hisobga kirmaydi), AI so'rovlari — shu UTC oyidagi
barcha AI chaqiriqlari (matn, ovoz, qo'ng'iroq), telefon — raqam ulash va chiquvchi qo'ng'iroq.

Faqat YANGI qo'shish to'xtaydi: allaqachon yoqilgan rol yoki kanal o'chirilmaydi, ma'lumot o'chirilmaydi.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from . import license as lic
from .plans import UNLIMITED

log = logging.getLogger("recruiter.billing")
CACHE_SECONDS = 30.0
_cache: dict = {"at": -1e9, "status": None}


class LimitError(Exception):
    def __init__(self, code: str, limit: int | None = None):
        super().__init__(code if limit is None else f"{code}: {limit}")
        self.code, self.limit = code, limit


def invalidate() -> None:
    _cache["at"], _cache["status"] = -1e9, None


def current(store=None) -> lic.Status:
    """Litsenziya holati (30 soniya keshlanadi: imzo har so'rovda tekshirilmaydi)."""
    if store is None and _cache["status"] is not None and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["status"]
    if store is None:
        from ..settings import get_store
        st = lic.status(get_store())
        _cache["status"], _cache["at"] = st, time.monotonic()
        return st
    return lic.status(store)


def _within(limit: int, count: int) -> bool:
    return limit == UNLIMITED or count <= limit


# ---------------------------------------------------------------- tekshiruvlar (API shu yerdan chaqiradi)
def check_roles(enabled_after: int, status: lic.Status | None = None) -> None:
    st = status or current()
    if st.enforced and not _within(st.limits["roles"], enabled_after):
        raise LimitError("limit_roles", st.limits["roles"])


def check_channels(enabled_after: int, status: lic.Status | None = None) -> None:
    st = status or current()
    if st.enforced and not _within(st.limits["channels"], enabled_after):
        raise LimitError("limit_channels", st.limits["channels"])


def check_phone(status: lic.Status | None = None) -> None:
    st = status or current()
    if st.enforced and not st.limits["phone"]:
        raise LimitError("no_phone")


# ---------------------------------------------------------------- oylik AI so'rovlari
def utc_month(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m")


def seconds_to_month_end(now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (first + timedelta(days=32)).replace(day=1)
    return max(60.0, (nxt - now).total_seconds())


def calls_this_month(db, month: str | None = None) -> int:
    month = month or utc_month()
    return sum(int(r.get("calls") or 0) for r in db.usage_since(31) if str(r.get("day", "")).startswith(month))


class MonthlyQuota:
    """LLM._guard uchun: oylik AI so'rovlari litsenziyadagi chegaradan oshsa, AI keyingi oygacha to'xtaydi."""

    def __init__(self, db, status_fn=None):
        self.db = db
        self.status_fn = status_fn or current
        self._month = ""
        self._used = 0
        self._at = -1e9

    def limit(self) -> int:
        try:
            st = self.status_fn()
        except Exception:  # noqa: BLE001 — litsenziya o'qilmasa agent to'xtab qolmasin
            log.warning("Litsenziya holati o'qilmadi", exc_info=True)
            return UNLIMITED
        return st.limits["ai_requests"] if st.enforced else UNLIMITED

    def used(self) -> int:
        if self.db is None:
            return 0
        month = utc_month()
        if month != self._month or time.monotonic() - self._at > CACHE_SECONDS:
            try:
                self._used = calls_this_month(self.db, month)
            except Exception:  # noqa: BLE001
                log.warning("Oylik AI so'rovlari hisoblanmadi", exc_info=True)
            self._month, self._at = month, time.monotonic()
        return self._used

    def add(self) -> None:
        if self._month == utc_month():
            self._used += 1

    def exceeded(self) -> bool:
        lim = self.limit()
        return lim != UNLIMITED and self.used() >= lim

    def message(self) -> str:
        return (f"Tarifdagi oylik AI so'rovlari ({self.limit()}) tugadi — AI keyingi oyning 1-kunigacha "
                "to'xtab turadi. Tarifni oshirish uchun: Sozlamalar → Tarif va litsenziya.")


# ---------------------------------------------------------------- panel uchun
def usage(agent) -> dict:
    """Ish maydonidagi joriy foydalanish (panelda «ishlatilgan / chegara»)."""
    rec = agent.rec
    roles = len(rec.roles.enabled_slugs())
    channels = 0
    try:
        hub = agent.hub
        if hub is None:
            from ..channels.hub import ChannelHub
            hub = agent.hub = ChannelHub(rec)
        channels = len(hub.book.enabled_kinds())
    except Exception:  # noqa: BLE001
        log.warning("Kanallar soni o'qilmadi", exc_info=True)
    try:
        ai = calls_this_month(rec.db)
    except Exception:  # noqa: BLE001
        ai = 0
    return {"roles": roles, "channels": channels, "ai_requests": ai}
