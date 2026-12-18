"""3.9.1: tayyor maketni mijozga agentning o'z akkauntidan yuborish — faqat rahbar panelda bosgandan keyin.

Qanday ishlaydi:
- Dizayner agent `design_create` bilan maket qiladi (rahbar tasdig'idan keyin). Natija `dizayn/<sana>-<nom>/`
  papkasida turadi.
- Rahbar panelda maketni ko'radi (PNG/JPG — rasm, PDF — havola) va «Mijozga yuborish»ni bosadi. Shundagina agent
  faylni o'sha suhbatdagi mijozga o'z Telegram akkauntidan (yoki suhbat qaysi kanalda bo'lsa, o'sha kanaldan)
  yuboradi. Izoh matnini rahbar o'zi yozadi yoki tahrirlaydi.

Xavfsizlik (sozlab o'chirib bo'lmaydi):
- AI yuborishni boshlay olmaydi: buning uchun asbob yo'q, faqat panel tugmasi (admin) bor.
- Qabul qiluvchi — maket so'ralgan suhbatning o'zi (connector_calls.chat_id). Boshqa manzil berib bo'lmaydi.
- Faqat bajarilgan (done) `design_create` natijasi va faqat shu natija papkasidagi PNG, JPG yoki PDF.
  Papka `dizayn` ichida bo'lishi shart; yo'l yoki bog'lama (symlink) bilan tashqariga chiqib bo'lmaydi.
- Bir fayl bir marta yuboriladi (ikki marta bosilsa ham); qayta yuborish uchun rahbar alohida «Qayta yuborish»ni
  tanlaydi.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from . import TEMPLATE

if TYPE_CHECKING:
    from ..core import Recruiter

log = logging.getLogger(__name__)

SEND_EXT = {".png": "image", ".jpg": "image", ".jpeg": "image", ".pdf": "pdf"}
MAX_FILE_BYTES = 20 * 1024 * 1024        # Telegram va boshqa kanallar uchun xavfsiz chegara
MAX_CAPTION = 1000                       # Telegram izoh chegarasi ~1024
DEFAULT_CAPTION = {
    "uz": "Maket qoralamasi tayyor. Ko'rib chiqib, fikringizni yozing: o'zgartiramiz yoki tasdiqlaysiz.",
    "uz_cyrl": "Макет қораламаси тайёр. Кўриб чиқиб, фикрингизни ёзинг: ўзгартирамиз ёки тасдиқлайсиз.",
    "ru": "Черновик макета готов. Посмотрите и напишите, что поправить, или подтвердите.",
    "en": "The draft layout is ready. Please take a look and tell us what to change, or approve it.",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS design_sends (        -- 3.9.1: mijozga yuborilgan maketlar
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id   INTEGER NOT NULL,
    file      TEXT NOT NULL,
    chat_id   INTEGER,
    status    TEXT NOT NULL,                       -- sending | sent | failed
    error     TEXT NOT NULL DEFAULT '',
    by        TEXT NOT NULL DEFAULT '',
    at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_design_sends_call ON design_sends(call_id, file);
"""


class DeliveryError(ValueError):
    """Panelga qaytadigan xato: `code` — tarjima kaliti (ds_<code>)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def folder_from_result(text: str) -> str:
    """design_create natijasidagi «Papka: …» qatori (3.4.0 dan beri bir xil)."""
    for line in (text or "").splitlines():
        if line.startswith("Papka: "):
            return line[len("Papka: "):].strip()
    return ""


class DesignDelivery:
    def __init__(self, rec: "Recruiter"):
        self.rec = rec
        db = rec.db
        with db.lock:
            db.conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ yordamchi
    @property
    def out_dir(self) -> Path:
        return Path(self.rec.connectors.workspace_dir) / "dizayn"

    def _call(self, call_id: int) -> dict:
        rows = self.rec.db._q("SELECT k.*, c.template AS template FROM connector_calls k "
                              "LEFT JOIN connectors c ON c.id=k.connector_id WHERE k.id=?", (call_id,))
        if not rows:
            raise DeliveryError("not_found")
        call = dict(rows[0])
        if call["tool"] != "design_create" or call["template"] != TEMPLATE:
            raise DeliveryError("not_design")
        if call["status"] != "done":
            raise DeliveryError("not_done", call["status"])
        return call

    def _folder(self, call: dict) -> Path:
        raw = folder_from_result(call["result"])
        if not raw:
            raise DeliveryError("no_folder")
        base = self.out_dir.resolve()
        folder = Path(raw).resolve()
        if folder == base or base not in folder.parents:
            raise DeliveryError("no_folder")
        if not folder.is_dir():
            raise DeliveryError("gone")
        return folder

    def _sent(self, call_id: int) -> dict[str, dict]:
        rows = self.rec.db._q("SELECT * FROM design_sends WHERE call_id=? AND status='sent' ORDER BY id", (call_id,))
        return {r["file"]: dict(r) for r in rows}

    def _recipient(self, call: dict) -> dict | None:
        chat = self.rec.role_chats.get(call["chat_id"]) if call.get("chat_id") else None
        if chat is None:
            return None
        return {"chat_id": chat["id"], "name": chat.get("name") or "", "username": chat.get("username") or "",
                "channel": chat["channel"], "external_id": str(chat["external_id"]),
                "can_send": chat["channel"] in self.rec.role_file_senders}

    def files(self, call_id: int, lang: str = "uz") -> dict:
        """Panel uchun: yuboriladigan fayllar, kimga, nima yuborilgan."""
        call = self._call(call_id)
        folder = self._folder(call)
        sent = self._sent(call_id)
        out = []
        for p in sorted(folder.iterdir()):
            kind = SEND_EXT.get(p.suffix.lower())
            if not kind or p.name.startswith(".") or p.is_symlink() or not p.is_file():
                continue
            size = p.stat().st_size
            out.append({"name": p.name, "kind": kind, "size": size, "too_big": size > MAX_FILE_BYTES,
                        "sent_at": (sent.get(p.name) or {}).get("at")})
        to = self._recipient(call)
        if to:
            to.pop("external_id", None)
        return {"call_id": call_id, "folder": folder.name, "files": out, "to": to,
                "caption": DEFAULT_CAPTION.get(lang, DEFAULT_CAPTION["uz"])}

    def path(self, call_id: int, name: str) -> Path:
        """Panelda ko'rish yoki yuborish uchun fayl — faqat shu natija papkasidan, ruxsat etilgan turdagi."""
        call = self._call(call_id)
        folder = self._folder(call)
        name = str(name or "")
        if not name or name != Path(name).name or name.startswith("."):
            raise DeliveryError("bad_file")
        p = folder / name
        if SEND_EXT.get(p.suffix.lower()) is None or p.is_symlink() or not p.is_file():
            raise DeliveryError("bad_file")
        if p.resolve().parent != folder:
            raise DeliveryError("bad_file")
        return p

    # ------------------------------------------------------------------ yuborish
    async def send(self, call_id: int, name: str, caption: str, *, by: str, again: bool = False) -> dict:
        """Rahbar bosganda: faylni maket so'ralgan suhbatga agentning o'z kanalidan yuboradi."""
        call = self._call(call_id)
        p = self.path(call_id, name)
        if p.stat().st_size > MAX_FILE_BYTES:
            raise DeliveryError("too_big")
        caption = str(caption or "").replace("\r", "").strip()
        if len(caption) > MAX_CAPTION:
            raise DeliveryError("caption_long")
        to = self._recipient(call)
        if to is None:
            raise DeliveryError("no_chat")
        sender = self.rec.role_file_senders.get(to["channel"])
        if sender is None:
            raise DeliveryError("no_file_channel", to["channel"])
        db = self.rec.db
        # avval «sending» deb yozamiz — ikki marta bosilsa ikki marta ketmasin
        with db.lock:
            busy = db.conn.execute("SELECT COUNT(*) FROM design_sends WHERE call_id=? AND file=? AND "
                                   "(status='sending' OR (status='sent' AND ?=0))",
                                   (call_id, p.name, int(again))).fetchone()[0]
            if busy:
                raise DeliveryError("already_sent")
            sid = db.conn.execute("INSERT INTO design_sends (call_id, file, chat_id, status, by, at) "
                                  "VALUES (?,?,?,?,?,?)", (call_id, p.name, to["chat_id"], "sending", by[:80],
                                                           _now())).lastrowid
        try:
            ok = bool(await sender(to["external_id"], p, caption))
            err = "" if ok else "not_delivered"
        except Exception as e:  # noqa: BLE001 — kanal xatosi panelga matn bo'lib qaytadi
            log.exception("Maket yuborilmadi (chaqiruv %s, fayl %s)", call_id, p.name)
            ok, err = False, type(e).__name__
        db._x("UPDATE design_sends SET status=?, error=?, at=? WHERE id=?",
              ("sent" if ok else "failed", err[:200], _now(), sid))
        if not ok:
            raise DeliveryError("send_failed", err)
        chats = self.rec.role_chats
        chats.add_message(to["chat_id"], "out", f"[Maket: {p.name}]" + (f" {caption}" if caption else ""), kind="file")
        chats.add_message(to["chat_id"], "manager", f"(Rahbar maketni ko'rib chiqdi va «{p.name}» faylini mijozga "
                                                    "yubordi. Endi mijoz fikrini kut.)")
        to.pop("external_id", None)
        return {"ok": True, "file": p.name, "to": to, "sent_at": _now()}

    def history(self, limit: int = 50) -> list[dict]:
        rows = self.rec.db._q("SELECT * FROM design_sends ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),))
        return [dict(r) for r in rows]


def can_deliver(call: dict) -> bool:
    """Tarix ro'yxatida «Mijozga yuborish» tugmasi chiqadimi."""
    return call.get("tool") == "design_create" and call.get("status") == "done" and bool(call.get("chat_id"))


def default_caption(lang: str) -> str:
    return DEFAULT_CAPTION.get(lang, DEFAULT_CAPTION["uz"])


__all__ = ["DesignDelivery", "DeliveryError", "DEFAULT_CAPTION", "SEND_EXT", "MAX_FILE_BYTES",
           "MAX_CAPTION", "folder_from_result", "can_deliver", "default_caption"]
