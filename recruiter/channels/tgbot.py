"""Telegram bot (Bot API, @BotFather tokeni) — long polling, webhook va ochiq manzil shart emas.

Faqat shaxsiy chatlar (guruh xabarlari e'tiborsiz). Bot kimgadir birinchi bo'lib yoza olmaydi — Telegram qoidasi
(foydalanuvchi /start bosishi kerak). Webhook o'rnatilgan bo'lsa (409) uni o'zimiz o'chirmaymiz: boshqa dastur
ishlatayotgan bo'lishi mumkin — panelda sababi ko'rsatiladi.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import httpx

from .base import TEXT_LIMIT, ChannelError, Hold, Inbound, Media, clip, file_bytes, split_text

if TYPE_CHECKING:
    from .hub import ChannelHub

log = logging.getLogger("recruiter.channels.tgbot")
API = "https://api.telegram.org"
POLL_TIMEOUT = 25


class TgBot:
    kind = "tgbot"

    def __init__(self, hub: "ChannelHub"):
        self.hub = hub
        self._task: asyncio.Task | None = None

    @property
    def token(self) -> str:
        t = str(self.hub.book.secret("tgbot").get("token") or "")
        if not t:
            raise ChannelError("missing_fields", "token")
        return t

    async def call(self, method: str, http_timeout: float = 30, **params) -> dict | list | bool:
        try:
            r = await self.hub.http.post(f"{API}/bot{self.token}/{method}", json=params, timeout=http_timeout)
        except httpx.HTTPError as e:
            raise ChannelError("network", type(e).__name__) from None
        try:
            data = r.json()
        except ValueError:
            raise ChannelError("send_failed", f"HTTP {r.status_code}") from None
        if not data.get("ok"):
            code = data.get("error_code")
            desc = str(data.get("description") or "")[:200]
            if code == 401:
                raise ChannelError("bad_token", desc)
            if code == 409:
                raise ChannelError("tg_webhook_set", desc)
            if code == 403:
                raise ChannelError("blocked", desc)
            raise ChannelError("send_failed", f"{code}: {desc}")
        return data.get("result")

    async def check(self) -> dict:
        me = await self.call("getMe")
        if not isinstance(me, dict):
            raise ChannelError("bad_token")
        self.hub.book.set_config("tgbot", bot_username=str(me.get("username") or ""))
        return {"bot_username": me.get("username"), "name": me.get("first_name")}

    async def start(self) -> None:
        await self.check()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _loop(self) -> None:
        db = self.hub.rec.db
        backoff = 2
        ok = True
        while True:
            try:
                offset = int(db.kv_get("tgbot_offset") or 0)
                updates = await self._get_updates(offset)
                for u in updates or []:
                    db.kv_set("tgbot_offset", str(int(u["update_id"]) + 1))
                    inb = self.parse(u)
                    if inb is not None:
                        try:
                            await self.hub.dispatch(inb)
                        except Exception:  # noqa: BLE001
                            log.exception("Telegram bot xabari ishlanmadi")
                backoff = 2
                if not ok:
                    self.hub.book.set_status("tgbot", "on")
                    ok = True
            except asyncio.CancelledError:
                raise
            except ChannelError as e:
                ok = False
                self.hub.book.set_status("tgbot", "error", str(e))
                log.warning("Telegram bot: %s", e)
                await asyncio.sleep(60 if e.code in ("bad_token", "tg_webhook_set") else backoff)
                backoff = min(backoff * 2, 120)
            except Exception as e:  # noqa: BLE001
                log.exception("Telegram bot sikli")
                ok = False
                self.hub.book.set_status("tgbot", "error", type(e).__name__)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 120)

    async def _get_updates(self, offset: int) -> list:
        res = await self.call("getUpdates", http_timeout=POLL_TIMEOUT + 10, offset=offset,
                              allowed_updates=["message"], timeout=POLL_TIMEOUT)
        return res if isinstance(res, list) else []

    def parse(self, u: dict) -> Inbound | None:
        m = u.get("message")
        if not isinstance(m, dict):
            return None
        chat = m.get("chat") or {}
        frm = m.get("from") or {}
        if chat.get("type") != "private" or frm.get("is_bot"):
            return None
        text = str(m.get("text") or m.get("caption") or "")
        if text.strip() == "/start":
            text = "Salom"
        elif text.startswith("/start "):      # t.me/bot?start=P123 — e'lon havolasidagi kod
            arg = text[7:].strip()
            text = f"#{arg}" if arg[:1] == "P" and arg[1:].isdigit() else "Salom"
        media: list[Media] = []
        phone = ""
        if m.get("voice") or m.get("audio"):
            v = m.get("voice") or m.get("audio")
            media.append(self._media("voice", v, "ovoz.ogg"))
        elif m.get("document"):
            d = m["document"]
            media.append(self._media("document", d, str(d.get("file_name") or "fayl")))
        elif m.get("photo"):
            p = m["photo"][-1]
            media.append(self._media("photo", p, "rasm.jpg"))
        elif m.get("video") or m.get("video_note"):
            media.append(Media("video", "video.mp4", None, 0))
        elif m.get("sticker"):
            media.append(Media("sticker", "stiker", None, 0))
        if m.get("contact"):
            c = m["contact"]
            if c.get("user_id") == frm.get("id"):
                phone = str(c.get("phone_number") or "")
                text = text or "Telefon raqamimni yubordim"
        if not text and not media:
            return None
        name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x).strip()
        return Inbound("tgbot", str(chat["id"]), f"{chat['id']}:{m.get('message_id')}", text, name,
                       str(frm.get("username") or ""), media, phone, {})

    def _media(self, kind: str, obj: dict, name: str) -> Media:
        file_id = obj.get("file_id")

        async def fetch() -> bytes:
            info = await self.call("getFile", file_id=file_id)
            path = (info or {}).get("file_path") if isinstance(info, dict) else None
            if not path:
                return b""
            r = await self.hub.http.get(f"{API}/file/bot{self.token}/{path}", timeout=60)
            return r.content if r.status_code == 200 else b""

        return Media(kind, name, fetch if file_id else None, int(obj.get("file_size") or 0))

    async def send_file(self, external_id: str, path, caption: str, contact: dict) -> str:
        data = file_bytes(path)
        try:
            r = await self.hub.http.post(f"{API}/bot{self.token}/sendDocument",
                                         data={"chat_id": str(int(external_id)), "caption": clip(caption, 1000)},
                                         files={"document": (path.name, data)}, timeout=120)
        except httpx.HTTPError as e:
            raise ChannelError("network", type(e).__name__) from None
        try:
            res = r.json()
        except ValueError:
            raise ChannelError("send_failed", f"HTTP {r.status_code}") from None
        if not res.get("ok"):
            if res.get("error_code") == 403:
                raise Hold("blocked", "foydalanuvchi botni bloklagan")
            if res.get("error_code") == 401:
                raise ChannelError("bad_token", str(res.get("description") or "")[:200])
            raise ChannelError("send_failed", f"{res.get('error_code')}: {str(res.get('description') or '')[:200]}")
        return str((res.get("result") or {}).get("message_id") or "")

    async def send(self, external_id: str, text: str, contact: dict) -> str:
        last = ""
        for part in split_text(text, TEXT_LIMIT["tgbot"]):
            try:
                res = await self.call("sendMessage", chat_id=int(external_id), text=part)
            except ChannelError as e:
                if e.code == "blocked":
                    raise Hold("blocked", "foydalanuvchi botni bloklagan") from None
                raise
            last = str((res or {}).get("message_id") or "") if isinstance(res, dict) else ""
        return last
