"""2.11.0: kanallar markazi — kiruvchi xabarni HR yoki rolga yo'naltiradi, javobni kanal orqali yuboradi.

Oqim (Telegram akkauntidagi kabi):
  kanal → Inbound → dispatch(): takror bo'lsa — e'tiborsiz; mavjud nomzod → HR suhbati; mavjud rol suhbati → rol;
  yangi suhbatdosh → router (bir nechta rol yoqilgan bo'lsa) → HR yoki rol. Javob debounce soniyadan keyin.
Pauza: xabar saqlanadi, javob yo'q; pauza tugagach fon vazifasi (scheduler) javob beradi.
Javob oynasi: kanal qoidasi (Meta — 24 soat) tugagan bo'lsa xabar yuborilmaydi — suhbat to'xtatiladi va rahbarga
bir marta xabar beriladi. Suhbatdosh qayta yozsa oyna ochiladi va AI o'zi davom etadi.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from .. import media, reports
from ..textutil import normalize_phone
from .base import FILE_KINDS, KINDS, ChannelError, Hold, Inbound, Media
from .book import ChannelBook

if TYPE_CHECKING:
    from ..core import Recruiter

log = logging.getLogger("recruiter.channels")

REF_RE = re.compile(r"#P(\d{1,7})\b")          # e'lon havolasidagi kod (telegram_agent.REF_RE bilan bir xil)
KIND_TITLES = {"tgbot": "Telegram bot", "whatsapp": "WhatsApp", "instagram": "Instagram", "messenger": "Messenger",
               "youtube": "YouTube", "email": "E-pochta", "webchat": "Sayt chati"}
CHAT_KINDS = ("tgbot", "whatsapp", "instagram", "messenger", "email", "webchat")   # suhbat olib boriladigan kanallar


def make_adapter(hub: "ChannelHub", kind: str):
    if kind == "tgbot":
        from .tgbot import TgBot
        return TgBot(hub)
    if kind in ("whatsapp", "instagram", "messenger"):
        from .meta import MetaChannel
        return MetaChannel(hub, kind)
    if kind == "email":
        from .mail import MailChannel
        return MailChannel(hub)
    if kind == "webchat":
        from .webchat import WebChat
        return WebChat(hub)
    if kind == "youtube":
        from .youtube import YouTube
        return YouTube(hub)
    raise ChannelError("bad_kind")


class ChannelHub:
    def __init__(self, rec: "Recruiter", *, transport: httpx.AsyncBaseTransport | None = None):
        self.rec = rec
        self.book = ChannelBook(rec.db, rec.settings.workspace_dir)
        self.transport = transport                       # testlar: httpx.MockTransport
        self.adapters: dict[str, Any] = {}
        self._tasks: dict[int, asyncio.Task] = {}         # nomzod → kechiktirilgan javob
        self._role_tasks: dict[int, asyncio.Task] = {}    # rol suhbati → kechiktirilgan javob
        self._running: set[int] = set()
        self._http: httpx.AsyncClient | None = None
        self.started = False
        for kind in CHAT_KINDS:   # kanal o'chiq bo'lsa ham: javob jimgina "yuborilgan" bo'lib qolmasin (xato beradi)
            self._register(kind)

    # ------------------------------------------------------------------ HTTP
    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(transport=self.transport, timeout=httpx.Timeout(30, connect=15),
                                           follow_redirects=False, headers={"User-Agent": "HR-Agent"})
        return self._http

    # ------------------------------------------------------------------ hayot sikli
    async def start(self, *, wait: bool = False) -> None:
        """Yoqilgan kanallarni fonda ishga tushiradi: internet bo'lmasa ham agent (va Telegram) kutib qolmaydi."""
        self.started = True

        async def boot() -> None:
            for kind in self.book.enabled_kinds():
                if not self.started:
                    return
                await self.start_kind(kind)
        if wait:
            await boot()
        else:
            self._boot = asyncio.create_task(boot(), name="channels-boot")

    async def start_kind(self, kind: str) -> bool:
        """Kanalni (qayta) ishga tushiradi. → ishladimi. Xato bo'lsa holat "error" va sababi panelda ko'rinadi."""
        await self.stop_kind(kind)
        if not self.book.enabled(kind):
            return False
        try:
            a = make_adapter(self, kind)
            await a.start()
        except ChannelError as e:
            self.book.set_status(kind, "error", str(e))
            log.warning("[%s] kanal ishga tushmadi: %s", kind, e)
            return False
        except Exception as e:  # noqa: BLE001
            self.book.set_status(kind, "error", f"{type(e).__name__}: {str(e)[:250]}")
            log.exception("[%s] kanal ishga tushmadi", kind)
            return False
        self.adapters[kind] = a
        self.book.set_status(kind, "on")
        return True

    async def stop_kind(self, kind: str) -> None:
        a = self.adapters.pop(kind, None)
        if a is not None:
            try:
                await a.stop()
            except Exception:  # noqa: BLE001
                log.exception("[%s] kanal to'xtatilmadi", kind)

    async def stop(self) -> None:
        self.started = False
        boot = getattr(self, "_boot", None)
        if boot is not None and not boot.done():
            boot.cancel()
        for kind in list(self.adapters):
            await self.stop_kind(kind)
        for t in [*self._tasks.values(), *self._role_tasks.values()]:
            t.cancel()
        if self._http is not None:
            await self._http.aclose()

    def active_kinds(self) -> list[str]:
        return [k for k in self.adapters if k in CHAT_KINDS]

    # ------------------------------------------------------------------ yuboruvchilar
    def _register(self, kind: str) -> None:
        async def sender(cand: dict, text: str, voice: bool = False):
            try:
                ext = await self.send(kind, str(cand["external_id"]), text)
            except Hold as e:
                await self._hold_candidate(cand, e)
                raise
            return (ext, False) if voice else ext

        async def role_sender(external_id: str, text: str) -> bool:
            try:
                await self.send(kind, str(external_id), text)
            except Hold as e:
                await self._hold_role(kind, str(external_id), e)
                return False
            return True

        self.rec.senders[kind] = sender
        self.rec.role_senders[kind] = role_sender
        if kind in FILE_KINDS:
            async def file_sender(cand: dict, path: Path, caption: str = ""):
                try:
                    return await self.send_file(kind, str(cand["external_id"]), path, caption)
                except Hold as e:
                    await self._hold_candidate(cand, e)
                    raise
            self.rec.file_senders[kind] = file_sender

            async def role_file_sender(external_id: str, path: Path, caption: str = "") -> bool:
                try:
                    await self.send_file(kind, str(external_id), path, caption)
                except Hold as e:
                    await self._hold_role(kind, str(external_id), e)
                    return False
                return True
            self.rec.role_file_senders[kind] = role_file_sender

    async def send(self, kind: str, external_id: str, text: str) -> str:
        a = self.adapters.get(kind)
        if a is None:
            raise ChannelError("channel_off", kind)
        if not self.book.window_open(kind, external_id):
            from .base import WindowClosed
            raise WindowClosed(f"{self.book.window_hours(kind)}h")
        try:
            ext = await a.send(external_id, text, self.book.contact(kind, external_id) or {})
        except ChannelError as e:
            if e.code in ("bad_token", "no_permission", "payment_required"):
                self.book.set_status(kind, "error", str(e))
            raise
        self.book.touch_out(kind, external_id)
        return str(ext or "")

    async def send_file(self, kind: str, external_id: str, path: Path, caption: str = "") -> str:
        a = self.adapters.get(kind)
        if a is None:
            raise ChannelError("channel_off", kind)
        if not hasattr(a, "send_file"):
            raise ChannelError("not_supported", kind)
        if not self.book.window_open(kind, external_id):
            from .base import WindowClosed
            raise WindowClosed(f"{self.book.window_hours(kind)}h")
        ext = await a.send_file(external_id, Path(path), caption, self.book.contact(kind, external_id) or {})
        self.book.touch_out(kind, external_id)
        return str(ext or "")

    def can_reply(self, kind: str, external_id: str) -> bool:
        return kind in self.adapters and self.book.window_open(kind, external_id)

    async def _hold_candidate(self, cand: dict, err: ChannelError) -> None:
        """Javob yuborib bo'lmaydi (oyna yopilgan / limit): AI shu suhbatda to'xtaydi, rahbarga bir marta xabar."""
        c = self.rec.db.get_candidate(cand["id"]) or cand
        prog = dict(c.get("progress") or {})
        prog["channel_hold"] = err.code
        reason = _hold_text(c["channel"], err)
        self.rec.db.update_candidate(c["id"], ai_paused=True, needs_human=reason[:300], progress=prog)
        await self.rec.notify(f"⏸ {reports.display_name(c)} (#{c['id']}, {KIND_TITLES.get(c['channel'], c['channel'])}): "
                              f"{reason}\nSuhbatdosh qayta yozsa, agent o'zi davom etadi.")

    async def _hold_role(self, kind: str, external_id: str, err: ChannelError) -> None:
        chat = self.rec.role_chats.find(kind, external_id)
        if chat is None:
            return
        self.rec.role_chats.update(chat["id"], ai_paused=True)
        self.book.set_meta(kind, external_id, hold=err.code)
        who = chat.get("name") or external_id
        await self.rec.notify(f"⏸ {who} ({KIND_TITLES.get(kind, kind)}, rol suhbati #{chat['id']}): "
                              f"{_hold_text(kind, err)}\nSuhbatdosh qayta yozsa, agent o'zi davom etadi.")

    # ------------------------------------------------------------------ kiruvchi xabar
    async def dispatch(self, inb: Inbound) -> str:
        """→ "dup" | "off" | "empty" | "hr" | "role" (testlar va jurnal uchun)."""
        kind = inb.kind
        if kind not in KINDS or not self.book.enabled(kind):
            return "off"
        if self.book.seen(kind, inb.event_id):
            return "dup"
        rec = self.rec
        ext = str(inb.external_id)
        if not inb.name and hasattr(self.adapters.get(kind), "profile_name"):
            known = self.book.contact(kind, ext)
            inb.name = (known or {}).get("name") or await self.adapters[kind].profile_name(ext)
        self.book.touch_in(kind, ext, inb.name, inb.meta)
        cand = rec.db.find_candidate(kind, ext)
        if cand is None:
            chat = rec.role_chats.find(kind, ext)
            if chat is not None:
                await self._on_role(inb, chat)
                return "role"
        pre = None
        if cand is None and rec.routes_new():
            pre = await self._extract(inb, "digest")
            if not pre[0]:
                return "empty"
            if not REF_RE.search(pre[0]):
                slug = await rec.route_new(kind, pre[0])
                if not rec.is_hr_role(slug):
                    chat = rec.role_chats.open(kind, ext, slug, name=inb.name, username=inb.username)
                    await self._on_role(inb, chat, pre=pre)
                    return "role"
        text, mkind, saved = pre or await self._extract(inb, rec.file_mode(cand))
        if not text:
            return "empty"
        m = REF_RE.search(text)
        if m:
            text = REF_RE.sub("", text).strip() or "Salom"
        cand = rec.ingest(kind, ext, text, kind=mkind, username=inb.username, full_name=inb.name or None,
                          ext_id=inb.event_id[:120])
        if m:
            cand = await rec.apply_ref(cand, int(m.group(1)))
        for path, fkind, name in saved:
            _store(rec, cand["id"], path, fkind, name)
        if inb.phone and not cand.get("phone"):
            phone = normalize_phone(inb.phone, rec.cfg.company.phone_country_code)
            if phone:
                cand = rec.db.update_candidate(cand["id"], phone=phone) or cand
                await rec.check_duplicate(cand["id"])
                cand = rec.db.get_candidate(cand["id"]) or cand
        prog = dict(cand.get("progress") or {})
        if prog.pop("channel_hold", None):       # oyna yana ochildi — AI o'zi davom etadi
            cand = rec.db.update_candidate(cand["id"], ai_paused=False, needs_human=None, progress=prog) or cand
        if rec.should_reply(cand):
            self._schedule(cand["id"])
        return "hr"

    async def _on_role(self, inb: Inbound, chat: dict, pre=None) -> None:
        rec = self.rec
        text, kind, saved = pre or await self._extract(inb, "digest")
        for path, _k, _n in saved:      # maxfiylik: rol suhbatida fayl saqlanmaydi — faqat matni qoladi
            path.unlink(missing_ok=True)
        if saved:
            text = text.replace("HR uchun saqlandi", "saqlanmadi")
        if not text:
            return
        if inb.phone and not chat.get("phone"):
            phone = normalize_phone(inb.phone, rec.cfg.company.phone_country_code)
            if phone:
                rec.role_chats.update(chat["id"], phone=phone)
        rec.role_chats.add_message(chat["id"], "in", text, kind)
        contact = self.book.contact(inb.kind, str(inb.external_id)) or {}
        if (contact.get("meta") or {}).get("hold") and chat["ai_paused"]:
            self.book.set_meta(inb.kind, str(inb.external_id), hold=None)
            chat = rec.role_chats.update(chat["id"], ai_paused=False) or chat
        if chat["status"] == "closed":
            chat = rec.role_chats.update(chat["id"], status="open", turns=0) or chat
        if chat["status"] == "open" and not chat["ai_paused"] and not rec.paused:
            self._schedule_role(chat["id"])

    async def _extract(self, inb: Inbound, mode: str) -> tuple[str, str, list[tuple[Path, str, str]]]:
        """Telegram'dagi qoida bilan bir xil: digest — AI o'qiydi; store — faqat saqlanadi (anketa);
        skip — mos bo'lmagan nomzod (yuklab olinmaydi); pauzada — saqlanadi, AI'da o'qilmaydi."""
        text = (inb.text or "").strip()
        if not inb.media:
            return text, "text", []
        m = inb.media[0]
        note = f"\nIzoh: {text}" if text else ""
        if m.kind == "sticker":
            return text or "[stiker]", "text", []
        if m.kind == "video":
            return "[Video yubordi — video o'qilmaydi]" + note, "file", []
        if mode == "digest" and self.rec.paused:
            mode = "hold"
        voice = m.kind == "voice"
        if mode == "skip":
            return ("[Ovozli xabar — o'qilmadi]" if voice else "[Fayl — ochilmadi]" + note), ("voice" if voice else "file"), []
        if m.size > media.MAX_FILE_BYTES:
            return f"[Katta fayl yubordi: {m.name}]" + note, "file", []
        data = b""
        if m.fetch is not None:
            try:
                data = await m.fetch()
            except Exception as e:  # noqa: BLE001
                log.warning("[%s] fayl yuklab olinmadi: %s", inb.kind, e)
        if not data or len(data) > media.MAX_FILE_BYTES:
            what = "Ovozli xabar" if voice else f"Fayl ({m.name})"
            return f"[{what} — yuklab olib bo'lmadi. Matn bilan yozishini muloyim so'ra.]" + note, \
                ("voice" if voice else "file"), []
        s = self.rec.settings
        s.media_dir.mkdir(parents=True, exist_ok=True)
        digest_id = hashlib.sha1(f"{inb.kind}:{inb.event_id}".encode()).hexdigest()[:12]
        path = s.media_dir / f"{inb.kind}_{digest_id}{Path(m.name).suffix.lower()[:8] or '.bin'}"
        path.write_bytes(data)
        if voice:
            saved = [(path, "voice", f"ovoz_{digest_id}{path.suffix}")]
            if mode == "hold":
                return ("[Ovozli xabar — AI pauzada bo'lgani uchun matnga o'girilmadi. Javobini yozib yuborishini "
                        "muloyim so'ra.]" + note, "voice", saved)
            tr = await media.transcribe(s, path, self.rec.db)
            if tr:
                return f"[Ovozli xabar] {tr}" + note, "voice", saved
            return "[Ovozli xabar — matnga o'girib bo'lmadi. Javobini yozib yuborishini muloyim so'ra.]", "voice", saved
        fkind = "photo" if m.kind == "photo" else ("resume" if path.suffix in (".pdf", ".doc", ".docx", ".rtf", ".odt")
                                                   else "document")
        if mode == "hold":
            return (f"[Fayl yubordi: {m.name} — AI pauzada bo'lgani uchun o'qilmadi; HR uchun saqlandi]" + note,
                    "file", [(path, fkind, m.name)])
        if mode == "store":
            return (f"[Fayl yubordi: {m.name} — to'ldirilgan anketa bo'lishi mumkin; mazmuni AI'ga ko'rsatilmaydi, "
                    "HR uchun saqlandi]" + note, "file", [(path, "form", m.name)])
        digest = await media.digest_file(self.rec.llm, path, m.name)
        return digest + note, "file", [(path, fkind, m.name)]

    # ------------------------------------------------------------------ javob navbati
    def _schedule(self, cid: int) -> None:
        task = self._tasks.get(cid)
        if task and not task.done() and cid not in self._running:
            task.cancel()
        self._tasks[cid] = asyncio.create_task(self._reply_later(cid))

    async def _reply_later(self, cid: int) -> None:
        try:
            await asyncio.sleep(self.rec.cfg.company.reply_timing.debounce_seconds)
        except asyncio.CancelledError:
            return
        self._running.add(cid)
        try:
            await self.rec.process(cid)
        except Hold:
            pass                       # rahbarga xabar berilgan, suhbat to'xtatilgan
        except Exception:  # noqa: BLE001
            log.exception("Nomzod #%s ga javob berishda xato", cid)
        finally:
            self._running.discard(cid)

    def _schedule_role(self, chat_id: int) -> None:
        task = self._role_tasks.get(chat_id)
        if task and not task.done():
            task.cancel()
        self._role_tasks[chat_id] = asyncio.create_task(self._role_reply_later(chat_id))

    async def _role_reply_later(self, chat_id: int) -> None:
        try:
            await asyncio.sleep(self.rec.cfg.company.reply_timing.debounce_seconds)
        except asyncio.CancelledError:
            return
        try:
            await self.rec.role_process(chat_id)
        except Exception:  # noqa: BLE001
            log.exception("Rol suhbati #%s ga javob berishda xato", chat_id)

    def is_busy(self, cid: int) -> bool:
        t = self._tasks.get(cid)
        return bool(t and not t.done())

    def is_role_busy(self, chat_id: int) -> bool:
        t = self._role_tasks.get(chat_id)
        return bool(t and not t.done())


def _hold_text(kind: str, err: ChannelError) -> str:
    if err.code == "window_closed":
        return (f"{KIND_TITLES.get(kind, kind)} qoidasi: suhbatdosh oxirgi marta yozganidan keyin {err.detail or '24h'} "
                "o'tdi — endi unga oddiy xabar yuborib bo'lmaydi. Javob yuborilmadi.")
    if err.code == "daily_cap":
        return f"{KIND_TITLES.get(kind, kind)}: bugungi javoblar chegarasi tugadi ({err.detail}). Javob ertaga yuboriladi."
    return f"{KIND_TITLES.get(kind, kind)}: javob yuborilmadi ({err})."


def _store(rec: "Recruiter", cid: int, path: Path, kind: str, name: str) -> None:
    try:
        from ..telegram_agent import store_file
        store_file(rec, cid, path, kind, name)
    except Exception:  # noqa: BLE001
        log.exception("Fayl saqlanmadi: %s", path)


__all__ = ["ChannelHub", "Inbound", "Media", "KIND_TITLES", "CHAT_KINDS"]
