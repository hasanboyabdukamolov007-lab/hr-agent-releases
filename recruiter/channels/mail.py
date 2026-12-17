"""Email kanali: IMAP orqali kiruvchi xatlarni o'qiydi (har daqiqada), SMTP orqali javob beradi.

Xatlar o'qilgan deb belgilanmaydi (BODY.PEEK) — pochtangiz odatdagidek qoladi. Ulanganda eski xatlar
o'qilmaydi, faqat yangi kelganlari. Avtomatik xatlar (rassilka, «noreply», avtojavob) e'tiborsiz qoldiriladi.
Agent faqat o'ziga yozgan odamga javob beradi — o'zi birinchi bo'lib hech kimga xat yubormaydi.
"""
from __future__ import annotations

import asyncio
import email
import email.policy
import imaplib
import logging
import mimetypes
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from html import unescape
from typing import TYPE_CHECKING

from .base import TEXT_LIMIT, ChannelError, Inbound, Media, SendError, clip, file_bytes

if TYPE_CHECKING:
    from .hub import ChannelHub

log = logging.getLogger("recruiter.channels.mail")
POLL_SECONDS = 60
TIMEOUT = 30
MAX_PER_POLL = 30
BODY_LIMIT = 6000
SKIP_SENDERS = re.compile(r"^(no-?reply|do-?not-?reply|mailer-daemon|postmaster|bounce|notifications?)[@+.\-]", re.I)
QUOTE_START = re.compile(
    r"^(>|-{2,}\s*(original message|исходное сообщение|asl xabar)|on .{3,120} wrote:|.{3,120} написал\(а\):|"
    r".{3,120} пишет:|.{3,120} yozdi:|from:\s|от:\s|kimdan:\s|sent from my )", re.I)


def own_address(cfg: dict) -> str:
    return str(cfg.get("address") or cfg.get("username") or "").strip().lower()


def strip_quote(text: str) -> str:
    """Javob xatidagi eski yozishmani (iqtibos) olib tashlaydi."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if QUOTE_START.match(line.strip()):
            break
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    text = unescape(html)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n\s*", "\n\n", text).strip()


def is_automatic(msg: email.message.Message, sender: str, own: str) -> bool:
    if not sender or sender == own or SKIP_SENDERS.match(sender):
        return True
    auto = str(msg.get("Auto-Submitted") or "no").strip().lower()
    if auto != "no":
        return True
    if str(msg.get("Precedence") or "").strip().lower() in ("bulk", "list", "junk", "auto_reply"):
        return True
    if msg.get("List-Id") or msg.get("List-Unsubscribe") or msg.get("X-Autoreply") or msg.get("X-Autorespond"):
        return True
    return False


def parse_message(raw: bytes, uid: int, own: str) -> Inbound | None:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, sender = parseaddr(str(msg.get("From") or ""))
    sender = sender.strip().lower()
    if is_automatic(msg, sender, own):
        return None
    subject = " ".join(str(msg.get("Subject") or "").split())[:200]
    mid = str(msg.get("Message-ID") or "").strip()
    refs = " ".join(str(msg.get("References") or "").split())
    body = ""
    media: list[Media] = []
    plain = msg.get_body(preferencelist=("plain",))
    if plain is not None:
        body = plain.get_content()
    else:
        html = msg.get_body(preferencelist=("html",))
        if html is not None:
            body = html_to_text(html.get_content())
    for part in msg.iter_attachments():
        fname = part.get_filename() or "fayl"
        ctype = part.get_content_type()
        data = part.get_payload(decode=True) or b""
        if not data:
            continue
        kind = "voice" if ctype.startswith("audio/") else "photo" if ctype.startswith("image/") else \
            "video" if ctype.startswith("video/") else "document"
        if kind == "photo" and part.get("Content-ID") and not part.get_filename():
            continue                       # imzodagi logotip va h.k.

        async def fetch(d: bytes = data) -> bytes:
            return d

        media.append(Media(kind, fname[:120], fetch, len(data)))
        break
    text = clip(strip_quote(body), BODY_LIMIT)
    if subject and not re.match(r"(?i)^(re|ответ|aw|sv)\s*:", subject):
        text = f"Mavzu: {subject}\n{text}".strip()
    if not text and not media:
        return None
    meta = {"subject": subject, "message_id": mid, "references": (refs + " " + mid).strip()[-1800:]}
    return Inbound("email", sender, mid or f"uid:{uid}", text, name.strip()[:120], None, media, "", meta)


class MailChannel:
    kind = "email"

    def __init__(self, hub: "ChannelHub"):
        self.hub = hub
        self._task: asyncio.Task | None = None

    @property
    def cfg(self) -> dict:
        return self.hub.book.config("email")

    @property
    def password(self) -> str:
        p = str(self.hub.book.secret("email").get("password") or "")
        if not p:
            raise ChannelError("missing_fields", "password")
        return p

    # ------------------------------------------------------------------ ulanish (bloklovchi — threadda)
    def _imap(self) -> imaplib.IMAP4:
        c = self.cfg
        port = int(c.get("imap_port") or 993)
        try:
            if port == 143:
                conn = imaplib.IMAP4(c["imap_host"], port, timeout=TIMEOUT)
                conn.starttls(ssl_context=ssl.create_default_context())
            else:
                conn = imaplib.IMAP4_SSL(c["imap_host"], port, ssl_context=ssl.create_default_context(),
                                         timeout=TIMEOUT)
        except (OSError, imaplib.IMAP4.error) as e:
            raise ChannelError("imap_connect", f"{c.get('imap_host')}:{port} — {type(e).__name__}") from None
        try:
            conn.login(c["username"], self.password)
        except imaplib.IMAP4.error:
            raise ChannelError("bad_login", "IMAP") from None
        return conn

    def _smtp(self) -> smtplib.SMTP:
        c = self.cfg
        port = int(c.get("smtp_port") or 465)
        ctx = ssl.create_default_context()
        try:
            if port == 465:
                conn: smtplib.SMTP = smtplib.SMTP_SSL(c["smtp_host"], port, timeout=TIMEOUT, context=ctx)
            else:
                conn = smtplib.SMTP(c["smtp_host"], port, timeout=TIMEOUT)
                conn.starttls(context=ctx)
        except (OSError, smtplib.SMTPException) as e:
            raise ChannelError("smtp_connect", f"{c.get('smtp_host')}:{port} — {type(e).__name__}") from None
        try:
            conn.login(c["username"], self.password)
        except smtplib.SMTPException:
            conn.close()
            raise ChannelError("bad_login", "SMTP") from None
        return conn

    def _check_sync(self) -> dict:
        conn = self._imap()
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
        s = self._smtp()
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            pass
        return {"address": own_address(self.cfg)}

    async def check(self) -> dict:
        return await asyncio.to_thread(self._check_sync)

    def _fetch_new(self) -> list[Inbound]:
        db = self.hub.rec.db
        own = own_address(self.cfg)
        conn = self._imap()
        try:
            typ, _ = conn.select("INBOX", readonly=True)
            if typ != "OK":
                raise ChannelError("imap_connect", "INBOX")
            validity = ""
            st, data = conn.response("UIDVALIDITY")
            if data and data[0]:
                validity = data[0].decode() if isinstance(data[0], bytes) else str(data[0])
            typ, data = conn.uid("search", None, "ALL")
            uids = [int(x) for x in (data[0] or b"").split()] if typ == "OK" else []
            top = max(uids) if uids else 0
            last = db.kv_get("mail_last_uid")
            if last is None or db.kv_get("mail_uidvalidity") != validity:
                db.kv_set("mail_uidvalidity", validity)       # birinchi ulanish: eski xatlar o'qilmaydi
                db.kv_set("mail_last_uid", str(top))
                return []
            new = [u for u in uids if u > int(last)][:MAX_PER_POLL]
            out: list[Inbound] = []
            for uid in new:
                typ, parts = conn.uid("fetch", str(uid), "(RFC822.SIZE BODY.PEEK[])")
                db.kv_set("mail_last_uid", str(uid))
                if typ != "OK" or not parts:
                    continue
                raw = b""
                for p in parts:
                    if isinstance(p, tuple) and len(p) == 2:
                        raw = p[1]
                        break
                if not raw or len(raw) > 25 * 1024 * 1024:
                    continue
                try:
                    inb = parse_message(raw, uid, own)
                except Exception:  # noqa: BLE001
                    log.exception("Email #%s o'qilmadi", uid)
                    continue
                if inb is not None:
                    out.append(inb)
            return out
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ sikl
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
        ok = True
        while True:
            try:
                for inb in await asyncio.to_thread(self._fetch_new):
                    try:
                        await self.hub.dispatch(inb)
                    except Exception:  # noqa: BLE001
                        log.exception("Email xabari ishlanmadi")
                if not ok:
                    self.hub.book.set_status("email", "on")
                    ok = True
            except asyncio.CancelledError:
                raise
            except ChannelError as e:
                ok = False
                self.hub.book.set_status("email", "error", str(e))
            except Exception as e:  # noqa: BLE001
                ok = False
                log.exception("Email sikli")
                self.hub.book.set_status("email", "error", type(e).__name__)
            await asyncio.sleep(POLL_SECONDS)

    # ------------------------------------------------------------------ yuborish
    def build(self, to: str, text: str, meta: dict) -> EmailMessage:
        c = self.cfg
        own = own_address(c)
        msg = EmailMessage()
        msg["From"] = formataddr((str(c.get("from_name") or ""), own))
        msg["To"] = to
        subj = str(meta.get("subject") or "").strip()
        msg["Subject"] = (subj if re.match(r"(?i)^re\s*:", subj) else f"Re: {subj}") if subj else "Javob"
        domain = own.split("@", 1)[-1] if "@" in own else None
        msg["Message-ID"] = make_msgid(domain=domain)
        if meta.get("message_id"):
            msg["In-Reply-To"] = meta["message_id"]
            msg["References"] = str(meta.get("references") or meta["message_id"])
        msg["Auto-Submitted"] = "auto-replied"        # RFC 3834: boshqa avtojavoblar bilan cheksiz zanjir bo'lmasin
        msg.set_content(clip(text, TEXT_LIMIT["email"]))
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        s = self._smtp()
        try:
            s.send_message(msg)
        except smtplib.SMTPRecipientsRefused:
            raise SendError("manzil qabul qilinmadi") from None
        except smtplib.SMTPException as e:
            raise SendError(type(e).__name__) from None
        finally:
            try:
                s.quit()
            except Exception:  # noqa: BLE001
                pass

    async def send_file(self, external_id: str, path, caption: str, contact: dict) -> str:
        meta = contact.get("meta") or {}
        blob = file_bytes(path)
        msg = self.build(external_id, caption or path.name, meta)
        mime = (mimetypes.guess_type(path.name)[0] or "application/octet-stream").split("/", 1)
        msg.add_attachment(blob, maintype=mime[0], subtype=mime[1], filename=path.name)
        await asyncio.to_thread(self._send_sync, msg)
        mid = str(msg["Message-ID"])
        refs = (str(meta.get("references") or "") + " " + mid).strip()[-1800:]
        self.hub.book.set_meta("email", external_id, message_id=mid, references=refs)
        return mid

    async def send(self, external_id: str, text: str, contact: dict) -> str:
        meta = contact.get("meta") or {}
        # Javob doim xatni yuborgan manzilning o'ziga (Reply-To orqali begona manzilga xat ketib qolmasin)
        msg = self.build(external_id, text, meta)
        await asyncio.to_thread(self._send_sync, msg)
        mid = str(msg["Message-ID"])
        refs = (str(meta.get("references") or "") + " " + mid).strip()[-1800:]
        self.hub.book.set_meta("email", external_id, message_id=mid, references=refs)
        return mid
