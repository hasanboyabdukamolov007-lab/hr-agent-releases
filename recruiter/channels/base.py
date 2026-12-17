"""2.11.0: kanallar uchun umumiy turlar — kiruvchi xabar, media, xatolar va kanallar ro'yxati."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Awaitable, Callable

# Kanal turi = kanal kaliti (bazadagi `channel` ustuni). "telegram" — 2.x dagi Telethon akkaunti, bu yerda emas.
KINDS = ("tgbot", "whatsapp", "instagram", "messenger", "youtube", "email", "webchat")

# Javob oynasi (soat): mijoz oxirgi marta yozgandan keyin shuncha vaqt ichida javob beriladi.
# Meta (WhatsApp, Instagram, Messenger) qoidasi — 24 soat; undan keyin oddiy xabar yuborib bo'lmaydi.
WINDOW_DEFAULT = {"whatsapp": 24, "instagram": 24, "messenger": 24, "email": 72, "webchat": 24, "tgbot": 0,
                  "youtube": 0}
WINDOW_MAX = {"whatsapp": 24, "instagram": 24, "messenger": 24, "email": 720, "webchat": 168, "tgbot": 0,
              "youtube": 0}
# Tashqi server (Meta) xabarni internet orqali yuboradi — kompyuterga ochiq manzil (tunnel) kerak
NEEDS_PUBLIC = {"whatsapp", "instagram", "messenger", "webchat"}
TEXT_LIMIT = {"whatsapp": 4096, "instagram": 1000, "messenger": 2000, "tgbot": 4096, "youtube": 9000,
              "email": 50_000, "webchat": 4000}
# Fayl (anketa) yubora oladigan kanallar. Instagram faqat rasm/video/audio havolasini qabul qiladi, veb-chat va
# YouTube izohida fayl yo'q — ularda anketa bosqichi o'tkazib yuboriladi (soxta "yuborildi" yozilmaydi).
FILE_KINDS = ("tgbot", "whatsapp", "messenger", "email")
MAX_FILE = 20 * 1024 * 1024   # eng kichik umumiy chegara (Messenger 25 MB, e-pochta serverlari ko'pincha 20–25 MB)


@dataclass
class Media:
    """Kiruvchi fayl/ovoz. fetch() — baytlarni yuklab oladi (faqat kerak bo'lganda chaqiriladi)."""
    kind: str                                  # voice | photo | document | video | sticker
    name: str
    fetch: Callable[[], Awaitable[bytes]] | None = None
    size: int = 0


@dataclass
class Inbound:
    kind: str                                  # kanal turi
    external_id: str                           # kanaldagi suhbatdosh ID si (wa_id, IGSID, PSID, email …)
    event_id: str                              # takror kelsa e'tiborsiz qoldirish uchun (idempotentlik)
    text: str = ""
    name: str = ""
    username: str | None = None
    media: list[Media] = field(default_factory=list)
    phone: str = ""                            # WhatsApp: telefon raqami aniq ma'lum
    meta: dict = field(default_factory=dict)   # javob uchun kontekst (email mavzusi, YouTube izoh ID si …)


class ChannelError(ValueError):
    """Panelga qaytadigan xato: `code` — tarjima kaliti (err.<code>)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class Hold(ChannelError):
    """Hozir yuborib bo'lmaydi va qayta urinish foydasiz — suhbat to'xtatiladi, rahbarga xabar beriladi."""


class WindowClosed(Hold):
    """Javob oynasi yopilgan — kanal qoidasiga ko'ra endi oddiy xabar yuborib bo'lmaydi."""

    def __init__(self, detail: str = ""):
        super().__init__("window_closed", detail)


class DailyCap(Hold):
    def __init__(self, detail: str = ""):
        super().__init__("daily_cap", detail)


class SendError(ChannelError):
    def __init__(self, detail: str = ""):
        super().__init__("send_failed", detail)


def clip(text: str, n: int) -> str:
    """Kanal chegarasidan uzun matnni so'z chegarasida qisqartiradi (bayt emas, belgi bo'yicha)."""
    text = (text or "").strip()
    if len(text) <= n:
        return text
    cut = text[: n - 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > n * 0.6 else cut).rstrip() + "…"


def clip_bytes(text: str, n: int) -> str:
    """Instagram chegarasi baytda (UTF-8). Kirill va o'zbek harflari 2 bayt."""
    text = (text or "").strip()
    if len(text.encode("utf-8")) <= n:
        return text
    while len((text + "…").encode("utf-8")) > n:
        text = text[:-1]
    sp = text.rfind(" ")
    return (text[:sp] if sp > len(text) * 0.6 else text).rstrip() + "…"


def split_text(text: str, n: int, *, by_bytes: bool = False, max_parts: int = 5) -> list[str]:
    """Uzun javobni kanal chegarasiga sig'adigan bo'laklarga ajratadi (xatboshi → qator → so'z chegarasida).
    Juda uzun bo'lsa oxirgi bo'lak qisqartiriladi — suhbatdoshga 5 tadan ortiq ketma-ket xabar yuborilmaydi."""
    size = (lambda s: len(s.encode("utf-8"))) if by_bytes else len
    text = (text or "").strip()
    if not text:
        return []
    parts: list[str] = []
    rest = text
    while rest and len(parts) < max_parts - 1 and size(rest) > n:
        cut = rest
        while size(cut) > n:
            cut = cut[: max(1, int(len(cut) * n / max(size(cut), 1)) - 1)]
        pos = -1
        for sep in ("\n\n", "\n", ". ", " "):
            pos = cut.rfind(sep)
            if pos > len(cut) * 0.5:
                pos += len(sep)
                break
            pos = -1
        piece = cut[:pos] if pos > 0 else cut
        parts.append(piece.strip())
        rest = rest[len(piece):].strip()
    if rest:
        parts.append(clip_bytes(rest, n) if by_bytes else clip(rest, n))
    return [p for p in parts if p]


def file_bytes(path) -> bytes:
    """Yuboriladigan faylni o'qiydi; juda katta bo'lsa — file_too_large (qayta urinilmaydi)."""
    from pathlib import Path
    p = Path(path)
    size = p.stat().st_size
    if size > MAX_FILE:
        raise ChannelError("file_too_large", f"{size // (1024 * 1024)} MB > {MAX_FILE // (1024 * 1024)} MB")
    return p.read_bytes()
