"""WhatsApp Cloud API, Instagram (Instagram Login) va Facebook Messenger — Meta Graph API orqali.

Xabarlar webhook bilan keladi (Meta → ochiq manzil → /hook/...). Har so'rov X-Hub-Signature-256 imzosi bilan
tekshiriladi (ilova siri). Javob faqat suhbatdosh oxirgi marta yozganidan keyin 24 soat ichida yuboriladi —
Meta qoidasi; undan keyin shablon (pullik, oldindan tasdiqlangan) kerak, agent buni o'zi qilmaydi.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import mimetypes
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx

from .base import TEXT_LIMIT, ChannelError, Hold, Inbound, Media, SendError, WindowClosed, clip, file_bytes, split_text

if TYPE_CHECKING:
    from .hub import ChannelHub

log = logging.getLogger("recruiter.channels.meta")
GRAPH_VERSION = "v25.0"
FB = f"https://graph.facebook.com/{GRAPH_VERSION}"
IG = f"https://graph.instagram.com/{GRAPH_VERSION}"
# Faqat Meta serverlaridan fayl yuklab olinadi (begona manzilga so'rov yuborilmasin)
MEDIA_HOSTS = (".fbcdn.net", ".cdninstagram.com", ".facebook.com", ".whatsapp.net", ".fbsbx.com")
TOKEN_FIELD = {"whatsapp": "access_token", "instagram": "access_token", "messenger": "page_token"}
OBJECT = {"whatsapp": "whatsapp_business_account", "instagram": "instagram", "messenger": "page"}


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    want = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header[7:].strip().lower())


def _allowed_media_url(url: str) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host.endswith(h) or host == h.lstrip(".") for h in MEDIA_HOSTS)


class MetaChannel:
    def __init__(self, hub: "ChannelHub", kind: str):
        if kind not in OBJECT:
            raise ChannelError("bad_kind", kind)
        self.hub = hub
        self.kind = kind

    # ------------------------------------------------------------------ sozlamalar
    @property
    def cfg(self) -> dict:
        return self.hub.book.config(self.kind)

    @property
    def sec(self) -> dict:
        return self.hub.book.secret(self.kind)

    @property
    def token(self) -> str:
        t = str(self.sec.get(TOKEN_FIELD[self.kind]) or "")
        if not t:
            raise ChannelError("missing_fields", TOKEN_FIELD[self.kind])
        return t

    @property
    def own_id(self) -> str:
        key = {"whatsapp": "phone_number_id", "instagram": "ig_user_id", "messenger": "page_id"}[self.kind]
        return str(self.cfg.get(key) or "")

    # ------------------------------------------------------------------ Graph API
    async def _req(self, method: str, url: str, *, json_body: dict | None = None, params: dict | None = None,
                   data: dict | None = None, files: dict | None = None) -> dict:
        try:
            extra = {"timeout": 120} if files else {}
            r = await self.hub.http.request(method, url, json=json_body, params=params, data=data, files=files,
                                            headers={"Authorization": f"Bearer {self.token}"}, **extra)
        except httpx.HTTPError as e:
            raise SendError(f"tarmoq: {type(e).__name__}") from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400 or "error" in data:
            raise self._error(data.get("error") or {}, r.status_code)
        return data

    def _error(self, err: dict, status: int) -> ChannelError:
        code = err.get("code")
        sub = err.get("error_subcode")
        msg = str(err.get("message") or f"HTTP {status}")[:200]
        data_details = str((err.get("error_data") or {}).get("details") or "")[:200]
        if (self.kind == "whatsapp" and code in (131047, 131026)) or (code == 10 and sub in (2018278, 2534022)) \
                or (code == 10 and self.kind in ("instagram", "messenger") and "window" in msg.lower()):
            return WindowClosed(f"{self.hub.book.window_hours(self.kind)}h")
        if code == 190 or status == 401:
            return ChannelError("bad_token", msg)
        if code in (200, 10, 3, 33) or status == 403:
            return ChannelError("no_permission", msg)
        if code == 131042:
            return Hold("payment_required", "WhatsApp hisobida to'lov usuli yo'q yoki to'lov o'tmadi")
        if code in (4, 80007, 130429, 131048, 131056, 613):
            return SendError(f"limit: {msg}")
        return SendError(f"{code}: {msg} {data_details}".strip())

    async def check(self) -> dict:
        own = self.own_id
        if self.kind == "whatsapp":
            d = await self._req("GET", f"{FB}/{own}", params={"fields": "display_phone_number,verified_name"})
            info = {"display_phone": d.get("display_phone_number"), "verified_name": d.get("verified_name")}
            self.hub.book.set_config(self.kind, page_name=str(d.get("verified_name") or ""))
        elif self.kind == "instagram":
            d = await self._req("GET", f"{IG}/me", params={"fields": "user_id,username"})
            if own and str(d.get("user_id") or own) != own and str(d.get("id") or "") != own:
                raise ChannelError("id_mismatch", "ig_user_id")
            info = {"username": d.get("username")}
            self.hub.book.set_config(self.kind, ig_username=str(d.get("username") or ""))
        else:
            d = await self._req("GET", f"{FB}/{own}", params={"fields": "name"})
            info = {"name": d.get("name")}
            self.hub.book.set_config(self.kind, page_name=str(d.get("name") or ""))
        return info

    async def start(self) -> None:
        await self.check()

    async def stop(self) -> None:
        return None

    # ------------------------------------------------------------------ webhook
    def verify(self, mode: str, token: str, challenge: str) -> str | None:
        want = str(self.cfg.get("verify_token") or "")
        if mode == "subscribe" and want and hmac.compare_digest(want, token or "") and challenge.isdigit():
            return challenge
        return None

    def parse(self, body: bytes, signature: str | None) -> list[Inbound]:
        if not verify_signature(str(self.sec.get("app_secret") or ""), body, signature):
            raise ChannelError("bad_signature")
        try:
            data = json.loads(body)
        except ValueError:
            raise ChannelError("bad_body") from None
        if not isinstance(data, dict) or data.get("object") != OBJECT[self.kind]:
            return []
        if self.kind == "whatsapp":
            return self._parse_whatsapp(data)
        return self._parse_page(data)

    def _parse_whatsapp(self, data: dict) -> list[Inbound]:
        out: list[Inbound] = []
        own = self.own_id
        for entry in data.get("entry") or []:
            for ch in entry.get("changes") or []:
                v = ch.get("value") or {}
                if own and str((v.get("metadata") or {}).get("phone_number_id") or "") != own:
                    continue
                names = {str(c.get("wa_id")): str((c.get("profile") or {}).get("name") or "")
                         for c in v.get("contacts") or []}
                for m in v.get("messages") or []:
                    inb = self._wa_message(m, names)
                    if inb is not None:
                        out.append(inb)
        return out

    def _wa_message(self, m: dict, names: dict) -> Inbound | None:
        frm = str(m.get("from") or "")
        mid = str(m.get("id") or "")
        if not frm or not mid:
            return None
        t = m.get("type")
        text = ""
        media: list[Media] = []
        if t == "text":
            text = str((m.get("text") or {}).get("body") or "")
        elif t == "button":
            text = str((m.get("button") or {}).get("text") or "")
        elif t == "interactive":
            it = m.get("interactive") or {}
            text = str((it.get("button_reply") or it.get("list_reply") or {}).get("title") or "")
        elif t in ("audio", "voice"):
            a = m.get(t) or {}
            media.append(self._wa_media("voice", a.get("id"), "ovoz.ogg"))
        elif t == "image":
            a = m.get("image") or {}
            text = str(a.get("caption") or "")
            media.append(self._wa_media("photo", a.get("id"), "rasm.jpg"))
        elif t == "document":
            a = m.get("document") or {}
            text = str(a.get("caption") or "")
            media.append(self._wa_media("document", a.get("id"), str(a.get("filename") or "fayl")))
        elif t == "video":
            media.append(Media("video", "video.mp4", None, 0))
        elif t == "sticker":
            media.append(Media("sticker", "stiker", None, 0))
        elif t == "contacts":
            text = "[Kontakt yubordi]"
        elif t == "location":
            text = "[Joylashuv yubordi]"
        else:
            return None
        if not text and not media:
            return None
        return Inbound("whatsapp", frm, mid, text, names.get(frm, ""), "", media, "+" + frm.lstrip("+"), {})

    def _wa_media(self, kind: str, media_id: str | None, name: str) -> Media:
        async def fetch() -> bytes:
            info = await self._req("GET", f"{FB}/{media_id}")
            url = str(info.get("url") or "")
            size = int(info.get("file_size") or 0)
            if not _allowed_media_url(url) or size > 15 * 1024 * 1024:
                return b""
            r = await self.hub.http.get(url, headers={"Authorization": f"Bearer {self.token}"}, timeout=60)
            return r.content if r.status_code == 200 else b""

        return Media(kind, name, fetch if media_id else None, 0)

    def _parse_page(self, data: dict) -> list[Inbound]:
        out: list[Inbound] = []
        own = self.own_id
        for entry in data.get("entry") or []:
            for ev in entry.get("messaging") or []:
                msg = ev.get("message")
                sender = str((ev.get("sender") or {}).get("id") or "")
                if not isinstance(msg, dict) or msg.get("is_echo") or not sender or sender == own:
                    continue
                if msg.get("is_deleted") or msg.get("is_unsupported"):
                    continue
                text = str(msg.get("text") or "")
                if not text and (msg.get("quick_reply") or {}).get("payload"):
                    text = str(msg["quick_reply"]["payload"])
                media: list[Media] = []
                for att in msg.get("attachments") or []:
                    typ = att.get("type")
                    url = str((att.get("payload") or {}).get("url") or "")
                    if typ == "audio":
                        media.append(self._url_media("voice", url, "ovoz.mp4"))
                    elif typ == "image":
                        is_sticker = bool((att.get("payload") or {}).get("sticker_id"))
                        media.append(Media("sticker", "stiker", None, 0) if is_sticker
                                     else self._url_media("photo", url, "rasm.jpg"))
                    elif typ == "file":
                        media.append(self._url_media("document", url, urlsplit(url).path.rsplit("/", 1)[-1][:80]
                                                     or "fayl"))
                    elif typ in ("video", "ig_reel", "reel"):
                        media.append(Media("video", "video.mp4", None, 0))
                    elif typ in ("share", "story_mention", "ig_post"):
                        text = text or "[Post yoki story ulashdi]"
                    if media:
                        break           # bitta fayl yetarli (Telegram'dagi kabi)
                mid = str(msg.get("mid") or "")
                if not mid or (not text and not media):
                    continue
                out.append(Inbound(self.kind, sender, mid, text, "", "", media, "", {}))
        return out

    def _url_media(self, kind: str, url: str, name: str) -> Media:
        async def fetch() -> bytes:
            if not _allowed_media_url(url):
                return b""
            r = await self.hub.http.get(url, timeout=60)
            return r.content if r.status_code == 200 else b""

        return Media(kind, name, fetch if url else None, 0)

    async def profile_name(self, user_id: str) -> str:
        """Ism webhook'da kelmaydi — bir marta so'raladi (ruxsat bo'lmasa bo'sh)."""
        try:
            if self.kind == "instagram":
                d = await self._req("GET", f"{IG}/{user_id}", params={"fields": "name,username"})
                return str(d.get("name") or d.get("username") or "")
            if self.kind == "messenger":
                d = await self._req("GET", f"{FB}/{user_id}", params={"fields": "first_name,last_name"})
                return " ".join(x for x in (d.get("first_name"), d.get("last_name")) if x)
        except ChannelError:
            return ""
        return ""

    # ------------------------------------------------------------------ yuborish
    async def send_file(self, external_id: str, path, caption: str, contact: dict) -> str:
        """Hujjat yuborish: WhatsApp — avval /media ga yuklab, keyin document; Messenger — filedata bilan.
        Instagram hujjat qabul qilmaydi (faqat rasm/video/audio havolasi) — not_supported."""
        if self.kind == "instagram":
            raise ChannelError("not_supported", "Instagram Direct hujjat qabul qilmaydi")
        blob = file_bytes(path)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if self.kind == "whatsapp":
            up = await self._req("POST", f"{FB}/{self.own_id}/media", data={"messaging_product": "whatsapp", "type": mime},
                                 files={"file": (path.name, blob, mime)})
            media_id = str(up.get("id") or "")
            if not media_id:
                raise SendError("media id yo'q")
            doc = {"id": media_id, "filename": path.name}
            if caption:
                doc["caption"] = clip(caption, 1000)
            d = await self._req("POST", f"{FB}/{self.own_id}/messages", json_body={
                "messaging_product": "whatsapp", "recipient_type": "individual", "to": external_id,
                "type": "document", "document": doc})
            return str(((d.get("messages") or [{}])[0]).get("id") or "")
        d = await self._req("POST", f"{FB}/{self.own_id}/messages", data={
            "recipient": json.dumps({"id": external_id}), "messaging_type": "RESPONSE",
            "message": json.dumps({"attachment": {"type": "file", "payload": {"is_reusable": False}}})},
            files={"filedata": (path.name, blob, mime)})
        mid = str(d.get("message_id") or "")
        if caption:
            await self.send(external_id, caption, contact)
        return mid

    async def send(self, external_id: str, text: str, contact: dict) -> str:
        last = ""
        by_bytes = self.kind == "instagram"
        for part in split_text(text, TEXT_LIMIT[self.kind], by_bytes=by_bytes):
            if self.kind == "whatsapp":
                d = await self._req("POST", f"{FB}/{self.own_id}/messages", json_body={
                    "messaging_product": "whatsapp", "recipient_type": "individual", "to": external_id,
                    "type": "text", "text": {"preview_url": False, "body": part}})
                last = str(((d.get("messages") or [{}])[0]).get("id") or "")
            elif self.kind == "instagram":
                d = await self._req("POST", f"{IG}/{self.own_id}/messages", json_body={
                    "recipient": {"id": external_id}, "message": {"text": part}})
                last = str(d.get("message_id") or "")
            else:
                d = await self._req("POST", f"{FB}/{self.own_id}/messages", json_body={
                    "recipient": {"id": external_id}, "messaging_type": "RESPONSE", "message": {"text": part}})
                last = str(d.get("message_id") or "")
        return last
