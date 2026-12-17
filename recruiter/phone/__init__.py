"""2.12.0: oddiy telefon qo'ng'iroqlari (ElevenLabs Agents + Twilio yoki SIP trunk)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .eleven import PhoneError
from .service import PhoneService

if TYPE_CHECKING:
    from ..core import Recruiter

__all__ = ["PhoneError", "PhoneService", "service"]


def service(rec: "Recruiter") -> PhoneService:
    """Ish joyi uchun bitta PhoneService (birinchi murojaatda yaratiladi)."""
    svc = getattr(rec, "_phone", None)
    if svc is None:
        svc = PhoneService(rec)
        rec._phone = svc
    return svc
