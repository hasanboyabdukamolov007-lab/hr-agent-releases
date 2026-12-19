"""Telegram integratsiyasi (Telethon, foydalanuvchi akkaunti orqali).

- Nomzodlar bilan shaxsiy chatda suhbat (matn, ovozli xabar, rezyume fayllari).
- Inson HR shu akkauntdan qo'lda yozsa — AI o'sha chatda avtomatik to'xtaydi.
- Rahbar (TG_OWNER_IDS) yozsa — rahbar yordamchisi javob beradi.
- Kuzatiladigan kanal/guruhlardan ish qidiruvchilarni topadi va limit bilan o'zi yozadi.
"""
from __future__ import annotations

import asyncio
import io
import logging
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import shutil

from telethon import TelegramClient, errors, events, functions, types
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat, User

from . import adplace, interviews, media, reports
from .admin import PAUSED_VOICE, VOICE_FAILED, owner_wants_voice
from .core import Recruiter
from .db import now_iso, parse_iso
from .llm import LLMError
from .textutil import local_now, normalize_phone, within_hours

log = logging.getLogger("recruiter.telegram")


def tg_name(u: User) -> str:
    return " ".join(x for x in (u.first_name, u.last_name) if x) or (u.username or str(u.id))


DEVICE = dict(device_model="HR-Agent", system_version="Desktop", app_version="2.0")
REF_RE = re.compile(r"#P(\d{1,7})\b")          # e'lon havolasidagi kod: t.me/agent?text=...%23P12


def new_client(session: str, api_id: int, api_hash: str) -> TelegramClient:
    client = TelegramClient(StringSession(session or None), int(api_id), api_hash, **DEVICE)
    client.parse_mode = None  # nomzod matnidagi * va _ belgilar formatlashga aylanmasin
    return client


def make_client(rec: Recruiter) -> TelegramClient:
    s = rec.settings
    return new_client(s.tg_session, s.tg_api_id, s.tg_api_hash)



SEND_RETRIES = 3          # 2.5.0: tarmoq uzilishida xabar yo'qolmasin — qisqa kutib qayta yuboriladi
SEND_RETRY_DELAY = 2.0


async def _with_retry(send, attempts: int = SEND_RETRIES, delay: float = SEND_RETRY_DELAY):
    """Ulanish uzilishi (ConnectionError/OSError) — qayta urinish. Kutish vaqti tugashi (TimeoutError) qayta
    yuborilmaydi: xabar aslida yetib borgan bo'lishi mumkin, ikki marta yuborilmasin."""
    for i in range(attempts):
        try:
            return await send()
        except TimeoutError:
            raise
        except (ConnectionError, OSError) as e:
            if i == attempts - 1:
                raise
            log.warning("Yuborishda tarmoq xatosi (%s), %s-urinish", type(e).__name__, i + 2)
            await asyncio.sleep(delay * (i + 1))

class TelegramLogin:
    """Panel orqali akkauntga kirish: telefon → kod → (2FA parol) → session satri.
    Session faqat shu agent (workspace) uchun saqlanadi; parol hech qayerga yozilmaydi."""

    def __init__(self, api_id: int, api_hash: str):
        self.client = new_client("", api_id, api_hash)
        self.phone = ""
        self.hash = ""

    async def send_code(self, phone: str) -> None:
        self.phone = re.sub(r"[^\d+]", "", phone)
        await self.client.connect()
        sent = await self.client.send_code_request(self.phone)
        self.hash = sent.phone_code_hash

    async def sign_in(self, code: str) -> dict:
        """→ {"status": "ok", "session", "me"} yoki {"status": "password"} (ikki bosqichli himoya yoqilgan)."""
        try:
            await self.client.sign_in(self.phone, re.sub(r"\D", "", code), phone_code_hash=self.hash)
        except errors.SessionPasswordNeededError:
            return {"status": "password"}
        return await self._done()

    async def password(self, pw: str) -> dict:
        await self.client.sign_in(password=pw)
        return await self._done()

    async def _done(self) -> dict:
        me = await self.client.get_me()
        session = self.client.session.save()
        await self.client.disconnect()
        return {"status": "ok", "session": session, "me": {"id": me.id, "name": tg_name(me),
                                                           "username": me.username or "", "phone": me.phone or ""}}

    async def close(self) -> None:
        try:
            await self.client.disconnect()
        except Exception:  # noqa: BLE001
            pass


class TelegramAgent:
    def __init__(self, rec: Recruiter):
        self.rec = rec
        self.client = make_client(rec)
        self.me: User | None = None
        self.monitor_ids: set[int] = set()
        self.report_entity = None
        self.head_hr = None              # 2.6.0: bosh HR menejeri (Sozlamalar → Saralash), oflayn suhbatlar uchun
        self.head_hr_id: int | None = None
        self._tasks: dict[int, asyncio.Task] = {}
        self._running: set[int] = set()
        self._sending_until: dict[int, float] = {}
        self._sent: set[tuple[int, int]] = set()
        self._role_tasks: dict[int, asyncio.Task] = {}   # 2.8.0: rol suhbatlari (savdo, kotib …) javob navbati
        self._last_outreach = 0.0
        self.calls = None   # jonli ovozli qo'ng'iroqlar (voicecall.CallManager), faqat yoqilgan bo'lsa
        self._call_loop: asyncio.Task | None = None   # rejalashtirilgan chiquvchi qo'ng'iroqlar (callsched.CallLoop)

    # ================================================================ ishga tushirish
    async def start(self) -> None:
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise RuntimeError("telegram_not_authorized")
        self.me = await self.client.get_me()
        db = self.rec.db
        if not db.kv_get("tg_installed_at"):
            db.kv_set("tg_installed_at", now_iso())
        try:
            await self.client.get_dialogs(limit=300)  # entity keshini to'ldirish (rahbar, guruhlar)
        except Exception:  # noqa: BLE001
            log.warning("Dialoglar yuklanmadi", exc_info=True)
        await self._resolve_chats()
        self.client.add_event_handler(self.on_incoming, events.NewMessage(incoming=True))
        self.client.add_event_handler(self.on_outgoing, events.NewMessage(outgoing=True))
        self.rec.senders["telegram"] = self.send_to_candidate
        self.rec.role_senders["telegram"] = self.send_role_message
        self.rec.role_file_senders["telegram"] = self.send_role_file
        self.rec.greet_resolver = self.resolve_contact    # 3.9.0: tabrik kontaktlarini topish
        self.rec.chat_cleaners["telegram"] = self.clear_chat
        self.rec.file_senders["telegram"] = self.send_file_to_candidate
        self.rec.voice_channels.add("telegram")
        self.rec.notifiers.append(self.notify)
        self.rec.head_hr_sender = self.send_head_hr
        self.rec.ad_tg = self                       # 2.6.0: e'lon kanallari (qidiruv, adminlarga yozish)
        self.rec.reload_hooks.append(self._resolve_chats)
        await self._start_calls()
        log.info("Telegram: @%s (%s) ulandi. Kuzatilayotgan kanallar: %d", self.me.username, self.me.id,
                 len(self.monitor_ids))
        try:
            await self.client.catch_up()
        except Exception:  # noqa: BLE001
            log.warning("catch_up bajarilmadi", exc_info=True)

    async def _start_calls(self) -> None:
        """Jonli qo'ng'iroqlar (ixtiyoriy): sozlama yoqilgan va kutubxonalar yuklansa — shu mijozda ishga tushadi.
        Har qanday xato bu yerda qoladi — xabarlar bilan ishlash buzilmaydi."""
        try:
            from .voicecall import CallManager
            mgr = CallManager(self.rec, self.client, resolver=self._entity)
            if await mgr.start():
                self.calls = mgr
                from .callsched import CallLoop
                self._call_loop = asyncio.create_task(CallLoop(self.rec, lambda: self.calls).run(),
                                                      name="callsched")
        except Exception:  # noqa: BLE001
            log.warning("Jonli qo'ng'iroqlar ishga tushmadi — xabarlar odatdagidek ishlaydi", exc_info=True)

    async def _resolve_chats(self) -> None:
        ids: set[int] = set()
        for ref in self.rec.cfg.sources.monitor_chats:
            try:
                ent = await self.client.get_entity(ref)
                ids.add(int(await self.client.get_peer_id(ent)))
            except Exception as e:  # noqa: BLE001
                log.error("Kuzatiladigan chat topilmadi: %s (%s) — akkaunt a'zo ekanini tekshiring", ref, e)
        self.monitor_ids = ids  # bir yo'la almashtiramiz — qidiruv paytida postlar yo'qolmasin
        rc = self.rec.settings.tg_report_chat
        if rc:
            try:
                self.report_entity = await self.client.get_entity(int(rc) if rc.lstrip("-").isdigit() else rc)
            except Exception as e:  # noqa: BLE001
                log.error("TG_REPORT_CHAT topilmadi: %s (%s)", rc, e)
        await self._resolve_head_hr()

    async def _resolve_head_hr(self) -> None:
        """2.6.0: bosh HR kontakti (@username, telefon yoki Telegram ID) → Telegram foydalanuvchisi."""
        ref = self.rec.cfg.company.screening.head_hr_contact.strip()
        self.head_hr, self.head_hr_id = None, None
        if not ref:
            return
        try:
            if ref.lstrip("-").isdigit() and len(ref.lstrip("-")) < 11:
                ent = await self.client.get_entity(int(ref))
            else:
                from .callsched import parse_contact
                kind, val = parse_contact(ref)
                if kind == "username":
                    ent = await self.client.get_entity(val)
                else:
                    res = await self.client(functions.contacts.ImportContactsRequest([types.InputPhoneContact(
                        client_id=random.randrange(1 << 30), phone=val,
                        first_name=self.rec.cfg.company.screening.head_hr_name.strip() or "Bosh HR", last_name="")]))
                    if not res.users:
                        raise ValueError(f"{val} Telegram'da topilmadi")
                    ent = res.users[0]
            self.head_hr, self.head_hr_id = ent, int(ent.id)
        except Exception as e:  # noqa: BLE001
            log.error("Bosh HR kontakti topilmadi: %s (%s) — Sozlamalar → Saralash'da tekshiring", ref, e)

    async def resolve_contact(self, ref: str, name: str = "") -> tuple[int, str] | None:
        """3.9.0: tabrik kontakti (@username, t.me havola, telefon yoki Telegram ID) → (ID, ko'rinadigan ism)."""
        ref = (ref or "").strip()
        if not ref:
            return None
        if ref.lstrip("-").isdigit() and len(ref.lstrip("-")) < 11:
            ent = await self.client.get_entity(int(ref))
        else:
            from .callsched import parse_contact
            kind, val = parse_contact(ref)
            if kind == "username":
                ent = await self.client.get_entity(val)
            else:
                res = await self.client(functions.contacts.ImportContactsRequest([types.InputPhoneContact(
                    client_id=random.randrange(1 << 30), phone=val, first_name=(name or "Kontakt")[:60],
                    last_name="")]))
                if not res.users:
                    return None
                ent = res.users[0]
        if getattr(ent, "bot", False) or not hasattr(ent, "first_name"):
            return None                       # tabrik faqat odamga (guruh, kanal yoki botga emas)
        shown = " ".join(x for x in (getattr(ent, "first_name", ""), getattr(ent, "last_name", "")) if x)
        return int(ent.id), shown or name

    async def send_head_hr(self, text: str) -> bool:
        """Bosh HR'ga xabar (shablon matn). → yetkazildimi."""
        if self.head_hr is None:
            await self._resolve_head_hr()
        if self.head_hr is None:
            return False
        try:
            await self._send_owner(self.head_hr, text, [])
            return True
        except Exception as e:  # noqa: BLE001
            log.error("Bosh HR'ga xabar yuborilmadi: %s", e)
            return False

    def _is_head_hr(self, sender: User) -> bool:
        if self.head_hr_id is not None and sender.id == self.head_hr_id:
            return True
        ref = self.rec.cfg.company.screening.head_hr_contact.strip().lower()
        return bool(ref and sender.username and ref.lstrip("@").split("/")[-1] == sender.username.lower())

    async def _on_head_hr(self, event, sender: User) -> None:
        """Bosh HR yozdi: /suhbat va /suhbatlar buyruqlari (AI'siz). Nomzod sifatida qabul qilinmaydi."""
        text = (event.raw_text or "").strip()
        out = await interviews.command(self.rec, text, by="head_hr") if text else None
        if out is None and text:
            out = await adplace.command(self.rec, text, by="head_hr")   # /tolandi, /tolamaymiz, /reklama
        if out is None:
            out = (f"Assalomu alaykum! Men {self.rec.cfg.company.name} HR agentiman: oflayn suhbatga saralangan "
                   "nomzodlar va e'lon to'lovlari haqida shu yerga xabar beraman.\n\n" + interviews.USAGE +
                   "\n/tolandi <id> — e'lon to'lovi qilindi · /tolamaymiz <id> — to'lamaymiz · /reklama — kanallar "
                   "samaradorligi")
        await self._send_owner(sender, out, [], respond=event.respond)   # buyruqlar monospace

    async def run(self) -> None:
        await self.client.run_until_disconnected()

    async def stop(self) -> None:
        """To'xtatish: avval faol jonli qo'ng'iroq yopiladi (Telethon hali ulangan), keyin mijoz uziladi."""
        loop_task = getattr(self, "_call_loop", None)
        if loop_task is not None:
            loop_task.cancel()
            try:
                await loop_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._call_loop = None
        if self.calls is not None:
            try:
                await self.calls.stop()
            except Exception:  # noqa: BLE001
                log.warning("Jonli qo'ng'iroqlar to'xtatilmadi", exc_info=True)
        await self.client.disconnect()

    # ================================================================ kiruvchi
    async def on_incoming(self, event: events.NewMessage.Event) -> None:
        try:
            if event.chat_id in self.monitor_ids:
                await self._on_monitored(event)
                return
            if not event.is_private:
                return
            sender = await event.get_sender()
            if not isinstance(sender, User) or sender.bot or sender.is_self:
                return
            if sender.id in self.rec.settings.tg_owner_ids:
                await self._on_owner(event, sender)
                return
            if self._is_head_hr(sender):
                await self._on_head_hr(event, sender)
                return
            ad = self.ad_admin_channel(sender)
            if ad is not None:
                await self._on_ad_admin(event, sender, ad)     # 2.6.0: e'lon joylash bo'yicha kanal admini
                return
            await self._on_candidate(event, sender)
        except Exception:  # noqa: BLE001
            log.exception("Kiruvchi xabarni qayta ishlashda xato")

    async def _on_candidate(self, event, sender: User) -> None:
        rec = self.rec
        cand = rec.db.find_candidate("telegram", sender.id)
        if cand is None and sender.username:
            cand = rec.db.find_candidate("telegram", f"@{sender.username.lower()}")
        if cand is None:
            chat = rec.role_chats.find("telegram", sender.id)
            if chat is not None:                       # 2.8.0: mavjud rol suhbati (savdo, kotib …)
                await self._on_role(event, sender, chat)
                return
        if cand is None and not rec.accepts_new():     # 3.9.0: faqat Tabrikchi — begonaga javob yo'q
            log.info("Begona xabar (%s): agentda yangi suhbat oladigan rol yo'q — e'tiborsiz", sender.id)
            return
        if cand is None and not await self._is_new_chat(event):
            log.info("Agentdan oldingi chat (%s) — e'tiborsiz qoldirildi (TG_HANDLE_EXISTING_CHATS=false)", sender.id)
            return
        pre = None
        if cand is None and rec.routes_new():
            # 2.8.0: yangi suhbat — HR dan boshqa rollar ham yoqilgan: kim olib borishini birinchi xabar hal qiladi
            pre = await self._extract(event, sender, "digest")
            if not pre[0]:
                return
            if not REF_RE.search(pre[0]):              # e'lon havolasi (#P…) — doim HR
                slug = await rec.route_new("telegram", pre[0])
                if not rec.is_hr_role(slug):
                    chat = rec.role_chats.open("telegram", sender.id, slug, name=tg_name(sender),
                                               username=sender.username)
                    await self._on_role(event, sender, chat, pre=pre)
                    return
        if cand is None and rec.settings.tg_handle_existing:
            await self._import_history(sender)
        text, kind, saved = pre or await self._extract(event, sender, rec.file_mode(cand))
        if not text:
            return
        # e'londagi havola orqali kelgan (#P<id>): vakansiya va manba (qaysi kanal samarali) shu kod bo'yicha.
        # 2.6.3: avval boshqa vakansiya bo'yicha yozgan nomzodda ham kod hisobga olinadi.
        m = REF_RE.search(text)
        if m:
            text = REF_RE.sub("", text).strip() or "Salom"
        cand = rec.ingest("telegram", sender.id, text, kind=kind, username=sender.username,
                          full_name=tg_name(sender), ext_id=event.id)
        if m:
            cand = await rec.apply_ref(cand, int(m.group(1)))
        for path, fkind, name in saved:
            self.store_file(cand["id"], path, fkind, name)
        contact = event.message.contact
        if contact and getattr(contact, "user_id", None) == sender.id:
            cand = await self._own_contact(cand, contact.phone_number)
        if rec.should_reply(cand):
            self._schedule(cand["id"], event.chat_id)

    async def _own_contact(self, cand: dict, raw: str) -> dict:
        """2.5.0: nomzod o'z kontaktini yubordi — telefon AI'siz, aniq yoziladi (AI uni qayta so'ramaydi)."""
        rec = self.rec
        phone = normalize_phone(raw, rec.cfg.company.phone_country_code)
        if not phone:
            return cand
        prof = dict(cand.get("profile") or {})
        prof["phone"] = {"value": phone, "evidence": "Telegram kontakt", "at": now_iso()}
        cand = rec.db.update_candidate(cand["id"], phone=phone, profile=prof)
        await rec.check_duplicate(cand["id"])
        return rec.db.get_candidate(cand["id"]) or cand

    async def _is_new_chat(self, event) -> bool:
        if self.rec.settings.tg_handle_existing:
            return True
        installed = parse_iso(self.rec.db.kv_get("tg_installed_at"))
        if not installed:
            return True
        old = await self.client.get_messages(event.chat_id, limit=1, offset_date=installed)
        return not old

    async def _import_history(self, sender: User) -> None:
        """Agentdan oldingi yozishmani kontekst sifatida bazaga ko'chiradi."""
        msgs = await self.client.get_messages(sender, limit=30)
        cand = self.rec.db.create_candidate("telegram", sender.id, username=sender.username,
                                            full_name=tg_name(sender), stage="new", source="inbound")
        for m in reversed(msgs[1:]):  # eng oxirgisi (hozirgi xabar) alohida yoziladi
            if m.message:
                self.rec.db.add_message(cand["id"], "hr" if m.out else "candidate", m.message, ext_id=m.id)

    async def _extract(self, event, sender: User, mode: str = "digest") -> tuple[str, str, list[tuple[Path, str, str]]]:
        """Xabar → (AI uchun matn, turi, saqlanadigan fayllar[(yo'l, tur, nom)]).
        mode: "digest" — fayl/ovoz AI'da o'qiladi; "store" — fayl faqat saqlanadi (anketa: AI'ga yuborilmaydi);
        "skip" — mos bo'lmagan nomzod: hech narsa yuklab olinmaydi va o'qilmaydi (API tejash)."""
        msg = event.message
        text = (msg.message or "").strip()
        s = self.rec.settings
        base = s.media_dir / f"tg_{sender.id}_{msg.id}"
        if mode == "digest" and self.rec.paused:
            mode = "hold"   # 2.6.5: AI pauzada — ovoz va fayl saqlanadi, lekin AI'da o'qilmaydi
        if mode == "skip":
            if msg.voice or msg.video_note or msg.audio:
                return "[Ovozli xabar — o'qilmadi]", "voice", []
            if msg.photo or msg.document:
                return "[Fayl — ochilmadi]" + (f"\n{text}" if text else ""), "file", []
            return text, "text", []
        if msg.voice or msg.video_note or msg.audio:
            path = await msg.download_media(file=str(base))
            saved = [(Path(path), "voice", f"ovoz_{msg.id}{Path(path).suffix or '.ogg'}")] if path else []
            if mode == "hold":
                return ("[Ovozli xabar — AI pauzada bo'lgani uchun matnga o'girilmadi. Nomzoddan javobini yozib "
                        "yuborishini muloyim so'ra.]" + (f"\n{text}" if text else ""), "voice", saved)
            tr = await media.transcribe(s, Path(path), self.rec.db) if path else None
            if tr:
                return f"[Ovozli xabar] {tr}" + (f"\n{text}" if text else ""), "voice", saved
            return ("[Ovozli xabar — matnga o'girib bo'lmadi. Nomzoddan javobini yozib yuborishini muloyim so'ra.]",
                    "voice", saved)
        if msg.photo or msg.document:
            if msg.sticker or msg.gif:
                return text or "[stiker]", "text", []
            name = (msg.file.name if msg.file and msg.file.name else
                    f"rasm_{msg.id}.jpg" if msg.photo else f"fayl_{msg.id}{msg.file.ext if msg.file else ''}")
            if msg.file and (msg.file.size or 0) > media.MAX_FILE_BYTES:
                return f"[Nomzod katta fayl yubordi: {name}]" + (f"\n{text}" if text else ""), "file", []
            path = await msg.download_media(file=str(base))
            if mode == "hold":
                kind = "photo" if msg.photo else ("resume" if Path(name).suffix.lower() in
                                                   (".pdf", ".doc", ".docx", ".rtf", ".odt") else "document")
                return (f"[Nomzod fayl yubordi: {name} — AI pauzada bo'lgani uchun o'qilmadi; HR uchun saqlandi]"
                        + (f"\nIzoh: {text}" if text else ""), "file", ([(Path(path), kind, name)] if path else []))
            if mode == "store":         # anketa: shaxsiy ma'lumot — AI'ga yuborilmaydi, HR panelda ko'radi
                return (f"[Nomzod fayl yubordi: {name} — to'ldirilgan anketa bo'lishi mumkin; mazmuni AI'ga "
                        "ko'rsatilmaydi, HR uchun saqlandi]" + (f"\nIzoh: {text}" if text else ""), "file",
                        ([(Path(path), "form", name)] if path else []))
            digest = await media.digest_file(self.rec.llm, Path(path), name) if path else f"[Fayl: {name}]"
            kind = "photo" if msg.photo else ("resume" if Path(name).suffix.lower() in
                                               (".pdf", ".doc", ".docx", ".rtf", ".odt") else "document")
            return digest + (f"\nIzoh: {text}" if text else ""), "file", ([(Path(path), kind, name)] if path else [])
        if msg.contact:
            return f"[Kontakt yubordi: {msg.contact.phone_number}]", "text", []
        if msg.geo:
            return "[Joylashuv (lokatsiya) yubordi]", "text", []
        return text, "text", []

    def store_file(self, cid: int, path: Path, kind: str, name: str) -> None:
        """Faylni nomzod papkasiga ko'chiradi va bazaga yozadi — panelda kartochkada ko'rinadi."""
        try:
            store_file(self.rec, cid, path, kind, name)
        except Exception:  # noqa: BLE001
            log.exception("Fayl saqlanmadi: %s", path)

    async def _on_role(self, event, sender: User, chat: dict, pre=None) -> None:
        """2.8.0: HR bo'lmagan rol suhbati. Fayl o'qiladi (xulosasi AI'ga), o'zi saqlanmaydi."""
        rec = self.rec
        text, kind, saved = pre or await self._extract(event, sender, "digest")
        for path, _k, _n in saved:     # maxfiylik: rol suhbatida fayl saqlanmaydi — faqat matni (xulosasi) qoladi
            path.unlink(missing_ok=True)
        if saved:
            text = text.replace("HR uchun saqlandi", "saqlanmadi")
        if not text:
            return
        contact = event.message.contact
        if contact and getattr(contact, "user_id", None) == sender.id:
            phone = normalize_phone(contact.phone_number, rec.cfg.company.phone_country_code)
            if phone:
                rec.role_chats.update(chat["id"], phone=phone)
        rec.role_chats.add_message(chat["id"], "in", text, kind)
        if chat["status"] == "closed":                 # yopilgan suhbatga qayta yozdi — yana ochamiz
            chat = rec.role_chats.update(chat["id"], status="open", turns=0) or chat
        if chat["status"] == "open" and not chat["ai_paused"] and not rec.paused:
            self._schedule_role(chat["id"], event.chat_id)

    def _schedule_role(self, chat_id: int, tg_chat_id: int) -> None:
        task = self._role_tasks.get(chat_id)
        if task and not task.done():
            task.cancel()
        self._role_tasks[chat_id] = asyncio.create_task(self._role_reply_later(chat_id, tg_chat_id))

    async def _role_reply_later(self, chat_id: int, tg_chat_id: int) -> None:
        try:
            await asyncio.sleep(self.rec.reply_delay(role=True))
        except asyncio.CancelledError:
            return
        try:
            try:
                await self.client.send_read_acknowledge(tg_chat_id)
            except Exception:  # noqa: BLE001
                pass
            await self.rec.role_process(chat_id)
        except Exception:  # noqa: BLE001
            log.exception("Rol suhbati #%s ga javob berishda xato", chat_id)

    def is_role_busy(self, chat_id: int) -> bool:
        t = self._role_tasks.get(chat_id)
        return bool(t and not t.done())

    # ================================================================ javob navbati
    def _schedule(self, cid: int, chat_id: int) -> None:
        """Nomzod ketma-ket yozsa, oxirgi xabardan keyin debounce soniya kutib, bitta javob beramiz."""
        task = self._tasks.get(cid)
        if task and not task.done() and cid not in self._running:
            task.cancel()
        self._tasks[cid] = asyncio.create_task(self._reply_later(cid, chat_id))

    async def _reply_later(self, cid: int, chat_id: int) -> None:
        try:
            await asyncio.sleep(self.rec.reply_delay())
        except asyncio.CancelledError:
            return
        self._running.add(cid)
        try:
            try:
                await self.client.send_read_acknowledge(chat_id)
            except Exception:  # noqa: BLE001
                pass
            await self.rec.process(cid)
        except Exception:  # noqa: BLE001
            log.exception("Nomzod #%s ga javob berishda xato", cid)
        finally:
            self._running.discard(cid)

    def is_busy(self, cid: int) -> bool:
        t = self._tasks.get(cid)
        return bool(t and not t.done())

    # ================================================================ yuborish
    async def _entity(self, cand: dict):
        ext = str(cand["external_id"])
        if ext.lstrip("-").isdigit():
            try:
                return await self.client.get_entity(int(ext))
            except (ValueError, TypeError):
                if cand.get("username"):
                    return await self.client.get_entity(cand["username"])
                raise
        if ext.startswith("@"):
            ent = await self.client.get_entity(ext)
            self.rec.db.update_external_id(cand["id"], ent.id)
            return ent
        if ext.startswith("tel:"):
            phone = ext[4:]
            res = await self.client(functions.contacts.ImportContactsRequest([types.InputPhoneContact(
                client_id=random.randrange(1 << 30), phone=phone, first_name=cand.get("full_name") or "Nomzod",
                last_name="")]))
            if not res.users:
                raise ValueError(f"{phone} Telegram'da topilmadi")
            ent = res.users[0]
            self.rec.db.update_external_id(cand["id"], ent.id)
            return ent
        raise ValueError(f"Noma'lum manzil: {ext}")

    async def clear_chat(self, cand: dict) -> None:
        """Chatni faqat agent akkauntida o'chiradi (revoke=False: nomzodda yozishma qoladi)."""
        if str(cand["external_id"]).startswith("tel:"):
            return                       # chat hech qachon ochilmagan — kontakt import qilinmaydi
        ent = await self._entity(cand)
        await self.client.delete_dialog(ent, revoke=False)

    async def send_file_to_candidate(self, cand: dict, path: Path, caption: str = "") -> str:
        """Nomzodga hujjat (anketa) yuboradi → xabar ID."""
        ent = await self._entity(cand)
        self._sending_until[ent.id] = time.time() + 15
        try:
            async with self.client.action(ent, "document"):
                msg = await self.client.send_file(ent, str(path), caption=caption or None, force_document=True)
        except errors.FloodWaitError as e:
            await asyncio.sleep(min(e.seconds + 1, 300))
            msg = await self.client.send_file(ent, str(path), caption=caption or None, force_document=True)
        self._sent.add((msg.chat_id, msg.id))
        return str(msg.id)

    async def send_to_candidate(self, cand: dict, text: str, *, voice: bool = False):
        """Matn yuboradi → xabar ID. voice=True: ovozli xabar (matn — ostidagi yozuv) → (ID, ovoz bilan yuborildimi);
        ovoz yaratilmasa (limit, tarmoq) oddiy matn yuboriladi — nomzod javobsiz qolmaydi."""
        ent = await self._entity(cand)
        if voice:
            note = await self._voice_note(ent, text)
            if note is not None:
                return await self._deliver(cand, ent, text, note), True
        delay = self.rec.typing_delay(text)
        try:
            async with self.client.action(ent, "typing"):
                await asyncio.sleep(delay)
        except Exception:  # noqa: BLE001
            pass
        ext = await self._deliver(cand, ent, text, None)
        return (ext, False) if voice else ext

    async def _voice_note(self, ent, text: str) -> tuple[bytes, float] | None:
        """Javob ovozini yaratadi; shu vaqtda nomzod "ovozli xabar yozmoqda…" holatini ko'radi."""
        v = self.rec.cfg.company.voice
        try:
            async with self.client.action(ent, "record-audio"):
                res = await media.synthesize(self.rec.settings, text, v.voice, self.rec.db,
                                             speed=getattr(v, "speed", None))
                if res is None:
                    return None
                pcm, rate = res
                return await asyncio.to_thread(media.pcm_to_ogg_opus, pcm, rate), media.pcm_seconds(pcm, rate)
        except Exception:  # noqa: BLE001
            log.exception("Ovozli javob yaratilmadi — matn yuboriladi")
            return None

    async def _deliver(self, cand: dict, ent, text: str, note: tuple[bytes, float] | None) -> str:
        self._sending_until[ent.id] = time.time() + 15

        async def send():
            if note is None:
                return [await self.client.send_message(ent, text, link_preview=False)]
            ogg, secs = note
            f = io.BytesIO(ogg)
            f.name = "javob.ogg"
            caption = text if len(text) <= 1000 else None   # Telegram izoh chegarasi ~1024 belgi
            out = [await self.client.send_file(ent, f, voice_note=True, caption=caption, attributes=[
                types.DocumentAttributeAudio(duration=max(1, round(secs)), voice=True)])]
            if caption is None:
                out.append(await self.client.send_message(ent, text, link_preview=False))
            return out

        try:
            msgs = await _with_retry(send)
        except errors.FloodWaitError as e:
            log.warning("FloodWait %ss", e.seconds)
            await asyncio.sleep(min(e.seconds + 1, 300))
            msgs = await _with_retry(send)
        except (errors.UserIsBlockedError, errors.InputUserDeactivatedError, errors.UserPrivacyRestrictedError) as e:
            self.rec.db.update_candidate(cand["id"], ai_paused=True)
            self.rec.db.set_stage(cand["id"], "unresponsive", f"yuborib bo'lmadi: {type(e).__name__}")
            raise
        for m in msgs:
            self._sent.add((m.chat_id, m.id))
        return str(msgs[0].id)

    async def send_role_message(self, external_id: str, text: str) -> bool:
        """2.8.0: rol suhbatiga matn (savdo, kotib …). Yetkazildimi."""
        ent = await self.client.get_entity(int(external_id))
        delay = self.rec.typing_delay(text)
        try:
            async with self.client.action(ent, "typing"):
                await asyncio.sleep(delay)
        except Exception:  # noqa: BLE001
            pass
        self._sending_until[ent.id] = time.time() + 15
        try:
            m = await _with_retry(lambda: self.client.send_message(ent, text, link_preview=False))
        except (errors.UserIsBlockedError, errors.InputUserDeactivatedError, errors.UserPrivacyRestrictedError):
            log.warning("Rol suhbati %s: xabar yetkazilmadi (bloklangan yoki o'chirilgan)", external_id)
            return False
        self._sent.add((m.chat_id, m.id))
        return True

    async def send_role_file(self, external_id: str, path: Path, caption: str = "") -> bool:
        """3.9.1: rol suhbatiga fayl (rahbar panelda tasdiqlagan maket). PNG/JPG rasm bo'lib, PDF hujjat bo'lib
        boradi. Yetkazildimi."""
        ent = await self.client.get_entity(int(external_id))
        photo = Path(path).suffix.lower() in (".png", ".jpg", ".jpeg")
        self._sending_until[ent.id] = time.time() + 30

        async def go():
            async with self.client.action(ent, "photo" if photo else "document"):
                return await self.client.send_file(ent, str(path), caption=caption or None, force_document=not photo)

        try:
            m = await _with_retry(go)
        except errors.FloodWaitError as e:
            await asyncio.sleep(min(e.seconds + 1, 300))
            m = await _with_retry(go)
        except (errors.UserIsBlockedError, errors.InputUserDeactivatedError, errors.UserPrivacyRestrictedError):
            log.warning("Rol suhbati %s: fayl yetkazilmadi (bloklangan yoki o'chirilgan)", external_id)
            return False
        except errors.PhotoInvalidDimensionsError:   # juda cho'zinchoq rasm — hujjat bo'lib ketadi
            m = await _with_retry(lambda: self.client.send_file(ent, str(path), caption=caption or None,
                                                                force_document=True))
        self._sent.add((m.chat_id, m.id))
        return True

    # ================================================================ inson HR
    async def on_outgoing(self, event: events.NewMessage.Event) -> None:
        """HR shu akkauntdan nomzodga qo'lda yozsa — AI o'sha chatda to'xtaydi (inson nazorati ustun)."""
        try:
            if not event.is_private:
                return
            chat_id = event.chat_id
            if (chat_id, event.id) in self._sent or time.time() < self._sending_until.get(chat_id, 0):
                return
            if chat_id in self.rec.settings.tg_owner_ids or (self.me and chat_id == self.me.id):
                return
            cand = self.rec.db.find_candidate("telegram", chat_id)
            if not cand:
                chat = self.rec.role_chats.find("telegram", chat_id)
                if chat:   # 2.8.0: rahbar rol suhbatiga o'zi yozdi — AI shu suhbatda to'xtaydi
                    self.rec.role_chats.add_message(chat["id"], "manager", event.raw_text or "[media]")
                    if not chat["ai_paused"]:
                        self.rec.role_chats.update(chat["id"], ai_paused=True)
                        log.info("Rol suhbati #%s: rahbar qo'lda yozdi — AI to'xtatildi", chat["id"])
                return
            self.rec.db.add_message(cand["id"], "hr", event.raw_text or "[media]", ext_id=event.id)
            if not cand["ai_paused"]:
                self.rec.db.update_candidate(cand["id"], ai_paused=True)
                self.rec.db.log(cand["id"], "human_takeover", "HR qo'lda yozdi — AI to'xtatildi")
                log.info("Nomzod #%s: HR qo'lda yozdi — AI to'xtatildi", cand["id"])
        except Exception:  # noqa: BLE001
            log.exception("Chiquvchi xabar xatosi")

    # ================================================================ rahbar
    async def _on_owner(self, event, sender: User) -> None:
        text = (event.raw_text or "").strip()
        msg = event.message
        spoke = bool(msg.voice or msg.video_note or msg.audio)
        if spoke and self.rec.paused:   # 2.6.5: AI pauzada — ovoz matnga o'girilmaydi
            await event.respond(PAUSED_VOICE)
            return
        if spoke:
            # Rahbarning ovozli buyrug'i: fayl sifatida emas, matnga o'girib buyruq sifatida bajaramiz
            path = await msg.download_media(file=str(self.rec.settings.media_dir / f"owner_{msg.id}"))
            tr = await media.transcribe(self.rec.settings, Path(path), self.rec.db) if path else None
            if not tr:
                await event.respond("Ovozli xabarni matnga o'gira olmadim. Iltimos, qayta yuboring yoki yozib yuboring.")
                return
            await event.respond(f"🎙 Eshitdim: {tr}", link_preview=False)
            text = f"{tr}\n{text}".strip()
        elif (msg.document or msg.photo) and not msg.sticker:
            # Rahbar vakansiya tavsifi / kompaniya hujjatini yubordi — sozlash ustasi uchun saqlaymiz
            if msg.file and (msg.file.size or 0) > media.MAX_FILE_BYTES:
                await event.respond("Fayl juda katta (15 MB dan oshmasin).")
                return
            name = (msg.file.name if msg.file and msg.file.name else f"fayl_{msg.id}{msg.file.ext if msg.file else ''}")
            safe = re.sub(r"[^\w.\-]+", "_", Path(name).name)[:80] or f"fayl_{msg.id}"
            path = await msg.download_media(file=str(self.rec.settings.media_dir / f"owner_{msg.id}_{safe}"))
            if path:
                self.rec.admin.add_file(str(sender.id), name, Path(path))
            text = text or f"{name} faylini yubordim — shu asosida sozlamani tayyorla."
        if not text:
            return
        async with self.client.action(sender, "typing"):
            reply = await self.rec.admin.handle(str(sender.id), text)
        asked = bool(getattr(reply, "voice", False))
        voice = owner_wants_voice(self.rec.cfg.company.voice.owner, asked=asked, spoke=spoke)
        sent = await self._send_owner(sender, reply.text, reply.files, voice=voice, markdown=True,
                                      respond=event.respond)
        if asked and not sent:   # ovoz so'ralgan, lekin yaratilmadi — jim qolmasdan sababini aytamiz
            await event.respond(VOICE_FAILED)

    async def _send_owner(self, target, text: str, files: list[Path], *, voice: bool = False,
                          markdown: bool = False, respond=None) -> bool:
        """Rahbarga javob/xabarnoma. voice=True: avval ovozli xabar (matn emoji va belgilarsiz o'qiladi),
        keyin to'liq matn — hisobotdagi raqam va ro'yxatlar yo'qolmaydi. Ovoz yaratilmasa — faqat matn.
        → ovozli xabar ketdimi."""
        sent_voice = False
        if voice:
            spoken = reports.speakable(text)
            note = await self._voice_note(target, spoken) if spoken else None
            if note is not None:
                ogg, secs = note
                f = io.BytesIO(ogg)
                f.name = "ovozli_xabar.ogg"
                await self.client.send_file(target, f, voice_note=True, attributes=[
                    types.DocumentAttributeAudio(duration=max(1, round(secs)), voice=True)])
                sent_voice = True
        async def say(part: str, **kw):
            if respond is not None:     # rahbar chatiga javob (event.respond)
                return await respond(part, link_preview=False, **kw)
            return await self.client.send_message(target, part, link_preview=False, **kw)

        for part in reports.split_message(text):
            if markdown:
                try:   # **qalin** matn uchun; buyruqlar `...` — bosilganda nusxalanadi
                    await say(reports.md_commands(part), parse_mode="md")
                    continue
                except errors.RPCError:
                    pass
            ents = [types.MessageEntityCode(o, n) for o, n in reports.code_entities(part)]
            await say(part, formatting_entities=ents or None)
        for f in files:
            await self.client.send_file(target, str(f))
        return sent_voice

    async def notify(self, text: str, files: list[Path]) -> None:
        targets = [self.report_entity] if self.report_entity else list(self.rec.settings.tg_owner_ids)
        voice = self.rec.cfg.company.voice.owner == "always"
        for target in targets:
            try:
                await self._send_owner(target, text, files, voice=voice)
            except Exception as e:  # noqa: BLE001
                log.error("Xabarnoma %s ga yuborilmadi: %s (rahbar avval HR akkauntga bir marta yozishi kerak)",
                          target, e)

    # ================================================================ manbalar
    async def _on_monitored(self, event) -> None:
        text = event.raw_text or ""
        if not text.strip() or self.rec.paused:   # 2.6.5: pauzada kanallar AI'da tekshirilmaydi
            return
        sender = await event.get_sender() if event.is_group else None
        user = sender if isinstance(sender, User) and not sender.bot else None
        chat = await event.get_chat()
        cand = await self.rec.sourcer.check_post(
            chat_title=getattr(chat, "title", str(event.chat_id)), chat_id=event.chat_id, msg_id=event.id, text=text,
            author_id=user.id if user else None, author_username=user.username if user else None,
            author_name=tg_name(user) if user else None)
        if cand:
            prog = cand.get("progress") or {}
            v = self.rec.cfg.vacancy(cand["vacancy"])
            action = ("agent o'zi yozadi" if cand["outreach_approved"]
                      else f"yozish uchun tasdiqlang: \"{cand['id']}-nomzodga yoz\" yoki veb-panel")
            await self.rec.notify(f"🔎 Topilgan nomzod #{cand['id']}: {reports.display_name(cand)} — "
                                  f"{v.title if v else cand['vacancy']} (moslik ~{prog.get('lead_score')}%)\n"
                                  f"{prog.get('lead_summary', '')}\nManba: {cand['source']} · {action}")

    # ================================================================ e'lonlar
    async def publish(self, post: dict) -> dict[str, str]:
        """Tasdiqlangan e'lonni kanallarga joylaydi. → {kanal: "ok" | xato matni}. Faqat panel tasdig'idan keyin."""
        out: dict[str, str] = {}
        for ref in post["chats"]:
            try:
                ent = await self.client.get_entity(int(ref) if str(ref).lstrip("-").isdigit() else ref)
                await self.client.send_message(ent, post["text"], link_preview=False)
                out[str(ref)] = "ok"
            except errors.FloodWaitError as e:
                out[str(ref)] = f"FloodWait {e.seconds}s"
            except Exception as e:  # noqa: BLE001
                out[str(ref)] = f"{type(e).__name__}: {e}"[:200]
            await asyncio.sleep(random.uniform(2, 5))
        return out

    def apply_link(self, post_id: int) -> str:
        """Nomzod bosganda agent bilan chat ochiladi va kod bilan birinchi xabar tayyor turadi."""
        if not self.me or not self.me.username:
            return ""
        return f"https://t.me/{self.me.username}?text=%23P{post_id}%20Salom"

    async def search_chats(self, query: str, limit: int = 20) -> list[dict]:
        """Telegram global qidiruvi: ish e'lonlari uchun ommaviy kanal/guruhlar (a'zolar soni bilan)."""
        res = await self.client(functions.contacts.SearchRequest(q=query, limit=limit))
        out = []
        for ch in res.chats:
            if not isinstance(ch, (Channel, Chat)):
                continue
            uname = getattr(ch, "username", None)
            out.append({"id": ch.id, "title": ch.title, "username": f"@{uname}" if uname else "",
                        "members": getattr(ch, "participants_count", None) or 0,
                        "kind": "group" if getattr(ch, "megagroup", False) or isinstance(ch, Chat) else "channel",
                        "can_post": bool(getattr(ch, "megagroup", False) or getattr(ch, "creator", False)
                                         or getattr(ch, "admin_rights", None))})
        out.sort(key=lambda d: -d["members"])
        return out

    async def chat_info(self, ref: str, sample: int = 30) -> dict:
        """2.6.0: kanal/guruh tavsifi, a'zolar soni, oxirgi postlar (faollikni AI'siz baholash uchun)."""
        ent = await self.client.get_entity(ref)
        about, members, admins = "", getattr(ent, "participants_count", None) or 0, []
        if isinstance(ent, Channel):
            full = await self.client(functions.channels.GetFullChannelRequest(ent))
            about = full.full_chat.about or ""
            members = full.full_chat.participants_count or members
            if getattr(ent, "megagroup", False):
                try:
                    async for u in self.client.iter_participants(ent, limit=10,
                                                                 filter=types.ChannelParticipantsAdmins()):
                        if isinstance(u, User) and not u.bot and u.username:
                            admins.append(f"@{u.username}")
                except Exception:  # noqa: BLE001 — a'zo bo'lmasak adminlar ro'yxati yopiq bo'lishi mumkin
                    pass
        msgs = await self.client.get_messages(ent, limit=sample)
        return {"about": about, "members": members, "admins": admins,
                "texts": [m.message or "" for m in msgs if m], "dates": [m.date for m in msgs if m and m.date]}

    async def send_admin(self, ref, text: str) -> int:
        """2.6.0: kanal adminiga xabar. → adminning Telegram ID si."""
        ent = await self.client.get_entity(int(ref) if str(ref).lstrip("-").isdigit() else ref)
        await self.client.send_message(ent, text, link_preview=False)
        return int(ent.id)

    def ad_admin_channel(self, sender: User) -> dict | None:
        """2.6.2: biz yozgan kanal admini — muzokara tugagan bo'lsa ham nomzod oqimiga tushmaydi.
        ID bo'yicha topilsa (agent o'zi yozgan) — har doim admin. Faqat username bo'yicha — nomzod bo'lmasa."""
        db = self.rec.db
        ad = db.find_ad_admin(sender.id, None, adplace.ACTIVE + adplace.CLOSED)
        if ad is not None:
            return ad
        ad = db.find_ad_admin(None, sender.username, adplace.ACTIVE)
        if ad is not None and db.find_candidate("telegram", sender.id) is None:
            return ad
        return None

    AD_QUIET = 20.0   # s: admin ketma-ket yozsa (narx, karta, izoh) — hammasiga bitta javob
    PAUSE_POLL = 30.0  # s: 2.6.5 — pauza tugaganini tekshirish oralig'i

    async def _on_ad_admin(self, event, sender: User, ch: dict) -> None:
        text = (event.raw_text or "").strip()
        if not text:
            return
        if not hasattr(self, "_ad_buf"):
            self._ad_buf: dict[int, list[str]] = {}
            self._ad_last: dict[int, float] = {}
            self._ad_tasks: dict[int, asyncio.Task] = {}
        cand = self.rec.db.find_candidate("telegram", sender.id)
        if cand is not None and cand["stage"] != "not_candidate":   # oldin xato nomzod bo'lib qolgan bo'lsa
            self.rec.db.set_stage(cand["id"], "not_candidate", f"e'lon kanali admini ({ch['ref']})")
            self.rec.db.update_candidate(cand["id"], ai_paused=True)
        key = int(ch["id"])
        self._ad_buf.setdefault(key, []).append(text)
        self._ad_last[key] = time.monotonic()
        task = self._ad_tasks.get(key)
        if task is None or task.done():
            self._ad_tasks[key] = asyncio.create_task(self._ad_flush(key, sender))

    async def _ad_flush(self, key: int, peer) -> None:
        try:
            while (wait := self.AD_QUIET - (time.monotonic() - self._ad_last[key])) > 0:
                await asyncio.sleep(wait)
            while self.rec.paused:   # 2.6.5: AI pauzada — admin xabarlari saqlanadi, javob pauzadan keyin
                await asyncio.sleep(self.PAUSE_POLL)
            texts = self._ad_buf.pop(key, [])
            ch = self.rec.db.get_ad_channel(key)
            if not texts or ch is None:
                return
            reply = await adplace.on_admin_message(self.rec, self, ch, "\n\n".join(texts))
            if reply:
                await self.client.send_message(peer, reply, link_preview=False)
        except Exception:  # noqa: BLE001
            log.exception("Kanal admini xabarini qayta ishlashda xato")

    async def outreach_step(self) -> None:
        """Topilgan va tasdiqlangan nomzodlarga birinchi xabar (kunlik limit, tasodifiy pauza bilan)."""
        rec, src = self.rec, self.rec.cfg.sources
        c = rec.cfg.company
        if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end):
            return
        paused = parse_iso(rec.db.kv_get("outreach_paused_until"))
        if paused and paused > datetime.now(timezone.utc):
            return
        lo, hi = (list(src.outreach_interval_seconds) + [120, 300])[:2]
        if time.time() - self._last_outreach < random.uniform(lo, hi):
            return
        day_start = local_now(c.utc_offset_hours).replace(hour=0, minute=0, second=0, microsecond=0)
        if rec.db.count_events_since("outreach", day_start) >= src.daily_outreach_limit:
            return
        queue = rec.sourcer.outreach_queue(1)
        if not queue:
            return
        cand = queue[0]
        self._last_outreach = time.time()
        try:
            result = await rec.interviewer.opening(cand)
            if not result.reply:
                return
            await rec.deliver(rec.db.get_candidate(cand["id"]), result.reply, kind="outreach")  # type: ignore[arg-type]
            rec.db.log(cand["id"], "outreach", cand.get("source") or "")
        except errors.PeerFloodError:
            rec.db.kv_set("outreach_paused_until", (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat())
            await rec.notify("⛔ Telegram notanish odamlarga yozishni vaqtincha chekladi (PeerFlood). Outreach 24 soatga "
                             "to'xtatildi. Kunlik limitni kamaytirish tavsiya etiladi.")
        except (LLMError, ValueError, errors.RPCError) as e:
            log.error("Outreach #%s: %s", cand["id"], e)
            rec.db.update_candidate(cand["id"], outreach_approved=False)
            rec.db.log(cand["id"], "outreach_error", str(e)[:300])


def store_file(rec: Recruiter, cid: int, path: Path, kind: str, name: str) -> int:
    safe = re.sub(r"[^\w.\-]+", "_", Path(name).name)[:80] or path.name
    folder = rec.settings.files_dir / str(cid)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / safe
    n = 1
    while dest.exists():
        dest = folder / f"{Path(safe).stem}_{n}{Path(safe).suffix}"
        n += 1
    shutil.move(str(path), dest)
    return rec.db.add_file(cid, kind, name, str(dest.relative_to(rec.settings.files_dir)), dest.stat().st_size)
