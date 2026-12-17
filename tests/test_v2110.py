"""2.11.0 (3.0 yo'lidagi 4-faza): kanallar — Telegram bot, WhatsApp, Instagram, Messenger, YouTube izohlari,
e-pochta va sayt chati; webhook'lar, 24 soatlik oyna, anketa faqat fayl qabul qiladigan kanalga, tunnel va panel API.
Tarmoqqa chiqmaydi: Meta/Telegram/Google — httpx.MockTransport, SMTP — soxta yuboruvchi.

Ishga tushirish:  python -m pytest tests/test_v2110.py -q
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from test_v260 import rec, run  # noqa: F401  (rec — fixture)

from recruiter.channels.base import (MAX_FILE, ChannelError, DailyCap, Hold, Inbound, WindowClosed, clip_bytes,
                                     file_bytes, split_text)
from recruiter.channels.hub import CHAT_KINDS, ChannelHub
from recruiter.channels.mail import MailChannel, is_automatic, parse_message, strip_quote
from recruiter.channels.meta import verify_signature
from recruiter.channels.tgbot import TgBot
from recruiter.channels.tunnel import TUNNEL, Tunnel, clean_public_url
from recruiter.channels.webchat import RATE, WebChat, widget_js
from recruiter.channels.youtube import YouTube
from recruiter.core import FILE_CHANNELS
from recruiter.scheduler import Scheduler

WA_SECRET = "wa-app-secret"
WA = {"phone_number_id": "1001", "waba_id": "2002", "access_token": "EAAwhatsapptoken123", "app_secret": WA_SECRET}
IG = {"ig_user_id": "3003", "access_token": "IGQwinstagramtoken12", "app_secret": "ig-secret"}
MS = {"page_id": "4004", "page_token": "EAApagetoken1234567", "app_secret": "ms-secret"}


# ------------------------------------------------------------------ soxta Graph / Telegram / Google
class Fake:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.reply: dict[tuple[str, str], httpx.Response] = {}

    def on(self, method: str, path: str, status: int = 200, **json_body):
        self.reply[(method, path)] = httpx.Response(status, json=json_body)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        key = (req.method, urlsplit(str(req.url)).path)
        if key in self.reply:
            return self.reply[key]
        return httpx.Response(404, json={"error": {"code": 100, "message": "not mocked"}})

    def paths(self, method: str | None = None) -> list[str]:
        return [urlsplit(str(r.url)).path for r in self.requests if method is None or r.method == method]


def make_hub(rec, fake: Fake | None = None) -> ChannelHub:
    hub = ChannelHub(rec, transport=httpx.MockTransport((fake or Fake()).handle))
    hub.scheduled = []
    hub._schedule = hub.scheduled.append          # AI chaqirilmaydi — faqat navbatga qo'yilgani tekshiriladi
    return hub


async def enable(hub: ChannelHub, kind: str, fields: dict) -> bool:
    hub.book.save(kind, fields)
    hub.book.set_enabled(kind, True)
    return await hub.start_kind(kind)


def signed(secret: str, payload: dict) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    return body, "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def wa_payload(text: str, frm: str = "998901234567", mid: str = "wamid.1", pnid: str = "1001") -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": pnid},
        "contacts": [{"wa_id": frm, "profile": {"name": "Ali Valiyev"}}],
        "messages": [{"from": frm, "id": mid, "type": "text", "text": {"body": text}}]}}]}]}


# ================================================================== 1. yordamchilar
def test_split_and_clip_limits():
    long = ("Salom dunyo. " * 400).strip()
    parts = split_text(long, 1000)
    assert 1 < len(parts) <= 5 and all(len(p) <= 1000 for p in parts)
    cyr = "Ўзбекистон " * 300
    bparts = split_text(cyr, 1000, by_bytes=True)
    assert all(len(p.encode()) <= 1000 for p in bparts)
    assert len(clip_bytes(cyr, 1000).encode()) <= 1000 and clip_bytes(cyr, 1000).endswith("…")
    assert split_text("", 100) == [] and split_text("qisqa", 100) == ["qisqa"]
    assert len(split_text("so'z " * 5000, 100)) == 5          # suhbatdoshga 5 tadan ortiq xabar ketmaydi


def test_file_bytes_too_large(tmp_path):
    big = tmp_path / "katta.pdf"
    with open(big, "wb") as f:
        f.truncate(MAX_FILE + 1)
    with pytest.raises(ChannelError) as e:
        file_bytes(big)
    assert e.value.code == "file_too_large"
    small = tmp_path / "a.pdf"
    small.write_bytes(b"%PDF")
    assert file_bytes(small) == b"%PDF"


# ================================================================== 2. ChannelBook
def test_book_validation_and_sealed_secrets(rec):
    hub = make_hub(rec)
    b = hub.book
    with pytest.raises(ChannelError) as e:
        b.save("webchat", {"origins": ["ftp://bad.uz"]})
    assert e.value.code == "bad_origin"
    with pytest.raises(ChannelError) as e:
        b.save("whatsapp", {"phone_number_id": "12 3; drop"})
    assert e.value.code == "bad_field"
    with pytest.raises(ChannelError) as e:
        b.save("email", {"imap_port": 70000})
    assert e.value.code == "bad_field"
    with pytest.raises(ChannelError) as e:
        b.save("whatsapp", {"access_token": "bo'sh joy bor"})
    assert e.value.code == "bad_field"
    with pytest.raises(ChannelError) as e:
        b.save("whatsapp", {"window_hours": 48})               # WhatsApp oynasi 24 soatdan oshmaydi
    assert e.value.code == "bad_field"
    with pytest.raises(ChannelError):
        b.public("imo")

    p = b.save("whatsapp", WA)
    assert p["missing"] == [] and p["secret"]["access_token"] == {"set": True, "last4": "n123"}
    assert p["config"]["verify_token"]                         # webhook uchun avtomatik
    raw = rec.db._q("SELECT secret FROM channels WHERE kind='whatsapp'")[0]["secret"]
    assert "EAAwhatsapp" not in raw and WA_SECRET not in raw  # bazada ochiq holda saqlanmaydi
    p = b.save("whatsapp", {"access_token": ""})               # bo'sh — eskisi qoladi
    assert b.secret("whatsapp")["access_token"] == WA["access_token"]

    with pytest.raises(ChannelError) as e:
        b.set_enabled("instagram", True)
    assert e.value.code == "missing_fields" and "ig_user_id" in e.value.detail
    assert b.set_enabled("whatsapp", True)["enabled"] is True
    off = b.disconnect("whatsapp")
    assert off["enabled"] is False and b.secret("whatsapp") == {} and off["config"]["phone_number_id"] == "1001"


def test_book_window_events_and_token(rec):
    b = make_hub(rec).book
    assert b.window_open("tgbot", "1")                         # Telegram botda oyna yo'q
    assert not b.window_open("whatsapp", "998")                # hech qachon yozmagan — birinchi bo'lib yozilmaydi
    b.touch_in("whatsapp", "998", "Ali")
    now = datetime.now(timezone.utc)
    assert b.window_open("whatsapp", "998", now=now)
    assert not b.window_open("whatsapp", "998", now=now + timedelta(hours=23, minutes=58))   # 5 daqiqa zaxira
    assert b.contact("whatsapp", "998")["name"] == "Ali"
    assert b.window_hours("email") == 72
    b.save("email", {"window_hours": 720})
    assert b.window_hours("email") == 720

    assert b.seen("whatsapp", "wamid.1") is False and b.seen("whatsapp", "wamid.1") is True
    tok = b.hook_token()
    assert tok == b.hook_token() and b.rotate_hook_token() != tok


# ================================================================== 3. Meta: imzo, parse, yuborish, xatolar
def test_verify_signature():
    body = b'{"a":1}'
    sig = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert verify_signature("s", body, sig)
    assert not verify_signature("s", body + b" ", sig)
    assert not verify_signature("s", body, None) and not verify_signature("", body, sig)
    assert not verify_signature("s", body, sig.replace("sha256=", "sha1="))


def test_whatsapp_parse_and_send(rec):
    fake = Fake()
    fake.on("GET", "/v25.0/1001", verified_name="Nur Print")
    fake.on("POST", "/v25.0/1001/messages", messages=[{"id": "wamid.out"}])

    async def go():
        hub = make_hub(rec, fake)
        assert await enable(hub, "whatsapp", WA)
        assert hub.book.public("whatsapp")["status"] == "on"
        a = hub.adapters["whatsapp"]
        body, sig = signed(WA_SECRET, wa_payload("Salom, ish bormi?"))
        items = a.parse(body, sig)
        assert len(items) == 1 and items[0].text == "Salom, ish bormi?" and items[0].name == "Ali Valiyev"
        assert items[0].phone == "+998901234567"
        with pytest.raises(ChannelError) as e:
            a.parse(body, "sha256=" + "0" * 64)
        assert e.value.code == "bad_signature"
        other, sig2 = signed(WA_SECRET, wa_payload("x", pnid="9999"))   # boshqa raqamga kelgan xabar
        assert a.parse(other, sig2) == []
        wrong, sig3 = signed(WA_SECRET, {"object": "page", "entry": []})
        assert a.parse(wrong, sig3) == []

        assert a.verify("subscribe", hub.book.config("whatsapp")["verify_token"], "12345") == "12345"
        assert a.verify("subscribe", "boshqa", "12345") is None
        assert a.verify("subscribe", hub.book.config("whatsapp")["verify_token"], "<script>") is None

        with pytest.raises(WindowClosed):                   # oyna yopiq — so'rov ham yuborilmaydi
            await hub.send("whatsapp", "998901234567", "Salom")
        assert fake.paths("POST") == []
        hub.book.touch_in("whatsapp", "998901234567")
        assert await hub.send("whatsapp", "998901234567", "Salom") == "wamid.out"
        sent = json.loads(fake.requests[-1].content)
        assert sent["to"] == "998901234567" and sent["text"]["body"] == "Salom" and sent["type"] == "text"
        assert fake.requests[-1].headers["authorization"] == "Bearer " + WA["access_token"]
        assert hub.book.contact("whatsapp", "998901234567")["last_out_at"]

        fake.on("POST", "/v25.0/1001/messages", 400, error={"code": 131047, "message": "Re-engagement message"})
        with pytest.raises(WindowClosed):
            await hub.send("whatsapp", "998901234567", "Salom")
        fake.on("POST", "/v25.0/1001/messages", 401, error={"code": 190, "message": "expired"})
        with pytest.raises(ChannelError) as e:
            await hub.send("whatsapp", "998901234567", "Salom")
        assert e.value.code == "bad_token" and hub.book.public("whatsapp")["status"] == "error"
        fake.on("POST", "/v25.0/1001/messages", 400, error={"code": 131042, "message": "payment"})
        with pytest.raises(Hold) as e:
            await hub.send("whatsapp", "998901234567", "Salom")
        assert e.value.code == "payment_required"
        await hub.stop()
    run(go())


def test_bad_token_on_start_marks_error(rec):
    fake = Fake()
    fake.on("GET", "/v25.0/1001", 401, error={"code": 190, "message": "Invalid OAuth access token"})

    async def go():
        hub = make_hub(rec, fake)
        assert await enable(hub, "whatsapp", WA) is False
        p = hub.book.public("whatsapp")
        assert p["status"] == "error" and "bad_token" in p["last_error"] and "whatsapp" not in hub.adapters
        with pytest.raises(ChannelError) as e:
            await hub.send("whatsapp", "1", "x")
        assert e.value.code == "channel_off"
        await hub.stop()
    run(go())


def test_instagram_and_messenger(rec):
    fake = Fake()
    fake.on("GET", "/v25.0/me", user_id="3003", username="nurprint")
    fake.on("POST", "/v25.0/3003/messages", message_id="m_ig")
    fake.on("GET", "/v25.0/4004", name="Nur Print")
    fake.on("POST", "/v25.0/4004/messages", message_id="m_fb")
    fake.on("GET", "/v25.0/77", first_name="Vali", last_name="Aliyev")

    async def go():
        hub = make_hub(rec, fake)
        assert await enable(hub, "instagram", IG) and await enable(hub, "messenger", MS)
        assert hub.book.config("instagram")["ig_username"] == "nurprint"
        ig = hub.adapters["instagram"]
        echo = {"object": "instagram", "entry": [{"messaging": [
            {"sender": {"id": "3003"}, "message": {"mid": "e1", "text": "o'zimiz", "is_echo": True}},
            {"sender": {"id": "55"}, "message": {"mid": "e2", "text": "Salom"}}]}]}
        body, sig = signed(IG["app_secret"], echo)
        items = ig.parse(body, sig)
        assert [i.text for i in items] == ["Salom"] and items[0].external_id == "55"

        hub.book.touch_in("instagram", "55")
        await hub.send("instagram", "55", "Ўзбекистон " * 200)      # 1000 baytdan uzun — bo'laklarga
        ig_posts = [json.loads(r.content) for r in fake.requests if urlsplit(str(r.url)).path == "/v25.0/3003/messages"]
        assert len(ig_posts) > 1 and all(len(p["message"]["text"].encode()) <= 1000 for p in ig_posts)

        hub.book.touch_in("messenger", "77")
        await hub.send("messenger", "77", "Salom")
        last = json.loads(fake.requests[-1].content)
        assert last["messaging_type"] == "RESPONSE" and last["recipient"] == {"id": "77"}
        assert await hub.adapters["messenger"].profile_name("77") == "Vali Aliyev"

        fake.on("POST", "/v25.0/4004/messages", 400,
                error={"code": 10, "error_subcode": 2018278, "message": "outside of allowed window"})
        with pytest.raises(WindowClosed):
            await hub.send("messenger", "77", "Salom")
        await hub.stop()
    run(go())


# ================================================================== 4. kiruvchi xabar → nomzod
def test_dispatch_creates_candidate_and_dedups(rec):
    fake = Fake()
    fake.on("GET", "/v25.0/1001", verified_name="Nur Print")

    async def go():
        hub = make_hub(rec, fake)
        inb = Inbound("whatsapp", "998901112233", "wamid.9", "Salom, ishga qiziqaman", "Ali", "", [],
                      "+998901112233", {})
        assert await hub.dispatch(inb) == "off"                    # kanal yoqilmagan
        assert await enable(hub, "whatsapp", WA)
        assert await hub.dispatch(inb) == "hr"
        cand = rec.db.find_candidate("whatsapp", "998901112233")
        assert cand and cand["phone"] and cand["full_name"] == "Ali"
        assert hub.scheduled == [cand["id"]]
        assert await hub.dispatch(inb) == "dup"                    # Meta bir xabarni qayta yuborsa
        assert hub.book.window_open("whatsapp", "998901112233")
        await hub.stop()
    run(go())


def test_hold_pauses_then_resumes_on_new_message(rec):
    fake = Fake()
    fake.on("GET", "/v25.0/1001", verified_name="Nur Print")

    async def go():
        hub = make_hub(rec, fake)
        assert await enable(hub, "whatsapp", WA)
        cand = rec.ingest("whatsapp", "998905556677", "Salom")
        with pytest.raises(WindowClosed):                          # 24 soatdan keyin agent yoza olmaydi
            await rec.senders["whatsapp"](cand, "Ertaga suhbat bo'ladi")
        c = rec.db.get_candidate(cand["id"])
        assert c["ai_paused"] and c["progress"]["channel_hold"] == "window_closed"
        assert any(n.startswith("⏸") and "WhatsApp" in n for n in rec.notes)

        inb = Inbound("whatsapp", "998905556677", "wamid.new", "Uzr, kech yozdim", "", "", [], "", {})
        assert await hub.dispatch(inb) == "hr"
        c = rec.db.get_candidate(cand["id"])
        assert not c["ai_paused"] and "channel_hold" not in c["progress"] and hub.scheduled == [cand["id"]]

        assert await rec.role_senders["whatsapp"]("998900000000", "x") is False   # rol suhbati: jimgina False
        await hub.stop()
    run(go())


def test_ref_code_from_ad_link(rec):
    async def go():
        hub = make_hub(rec)
        assert await enable(hub, "webchat", {"origins": ["https://nurprint.uz"]})
        seen = []

        async def apply_ref(cand, ref):
            seen.append(ref)
            return cand
        rec.apply_ref = apply_ref
        inb = Inbound("webchat", "w:" + "a" * 20, "w:1", "#P12 Salom", "", None, [], "", {})
        assert await hub.dispatch(inb) == "hr" and seen == [12]
        cand = rec.db.find_candidate("webchat", "w:" + "a" * 20)
        assert "#P12" not in rec.db.get_messages(cand["id"])[-1]["text"]
        await hub.stop()
    run(go())


# ================================================================== 5. fayl (anketa) yuborish
def test_file_send_per_channel(rec, tmp_path):
    pdf = tmp_path / "anketa.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    fake = Fake()
    fake.on("GET", "/v25.0/1001", verified_name="Nur Print")
    fake.on("POST", "/v25.0/1001/media", id="media-1")
    fake.on("POST", "/v25.0/1001/messages", messages=[{"id": "wamid.doc"}])
    fake.on("GET", "/v25.0/4004", name="Nur Print")
    fake.on("POST", "/v25.0/4004/messages", message_id="m_file")
    fake.on("GET", "/v25.0/me", user_id="3003", username="nurprint")
    fake.on("POST", "/bot123:ABCdef/sendDocument", ok=True, result={"message_id": 7})

    async def go():
        hub = make_hub(rec, fake)
        assert await enable(hub, "whatsapp", WA) and await enable(hub, "messenger", MS)
        assert await enable(hub, "instagram", IG)
        for kind, ext in (("whatsapp", "998901"), ("messenger", "77"), ("instagram", "55")):
            hub.book.touch_in(kind, ext)

        assert await hub.send_file("whatsapp", "998901", pdf, "Anketani to'ldiring") == "wamid.doc"
        doc = json.loads(fake.requests[-1].content)
        assert fake.paths("POST")[-2:] == ["/v25.0/1001/media", "/v25.0/1001/messages"]
        assert doc["type"] == "document" and doc["document"] == {"id": "media-1", "filename": "anketa.pdf",
                                                                  "caption": "Anketani to'ldiring"}

        n = len(fake.requests)
        assert await hub.send_file("messenger", "77", pdf, "") == "m_file"
        up = fake.requests[n]
        assert b'name="filedata"' in up.content and b"%PDF-1.4 test" in up.content and len(fake.requests) == n + 1

        with pytest.raises(ChannelError) as e:
            await hub.send_file("instagram", "55", pdf)
        assert e.value.code == "not_supported"

        hub.book.save("tgbot", {"token": "123:ABCdef"})
        hub.adapters["tgbot"] = TgBot(hub)                   # getUpdates sikli ishga tushirilmaydi
        assert await hub.send_file("tgbot", "42", pdf, "Anketa") == "7"
        assert b'name="document"' in fake.requests[-1].content
        fake.on("POST", "/bot123:ABCdef/sendDocument", ok=False, error_code=403, description="blocked")
        with pytest.raises(Hold) as e:
            await hub.send_file("tgbot", "42", pdf)
        assert e.value.code == "blocked"
        await hub.stop()
    run(go())


def test_mail_send_file_and_reply_headers(rec, tmp_path, monkeypatch):
    pdf = tmp_path / "anketa.pdf"
    pdf.write_bytes(b"%PDF")
    sent: list[EmailMessage] = []
    monkeypatch.setattr(MailChannel, "_send_sync", lambda self, msg: sent.append(msg))

    async def go():
        hub = make_hub(rec)
        hub.book.save("email", {"imap_host": "imap.nur.uz", "smtp_host": "smtp.nur.uz", "username": "hr@nur.uz",
                                "password": "parol bilan bo'sh joy", "from_name": "Nur Print HR"})
        assert hub.book.secret("email")["password"] == "parol bilan bo'sh joy"   # parolda bo'sh joy bo'lishi mumkin
        hub.adapters["email"] = MailChannel(hub)
        hub.book.touch_in("email", "ali@mail.uz", "Ali", {"subject": "Vakansiya", "message_id": "<m1@mail.uz>",
                                                         "references": "<m1@mail.uz>"})
        await hub.send("email", "ali@mail.uz", "Rahmat, ko'rib chiqamiz")
        m = sent[-1]
        assert m["To"] == "ali@mail.uz" and m["Subject"] == "Re: Vakansiya"
        assert m["In-Reply-To"] == "<m1@mail.uz>" and m["Auto-Submitted"] == "auto-replied"
        assert "Nur Print HR" in m["From"] and "hr@nur.uz" in m["From"]
        meta = hub.book.contact("email", "ali@mail.uz")["meta"]
        assert meta["message_id"] == m["Message-ID"] and "<m1@mail.uz>" in meta["references"]

        await hub.send_file("email", "ali@mail.uz", pdf, "Anketa ilova qilindi")
        att = list(sent[-1].iter_attachments())
        assert [a.get_filename() for a in att] == ["anketa.pdf"] and att[0].get_payload(decode=True) == b"%PDF"
        await hub.stop()
    run(go())


def test_form_only_to_file_capable_channels(rec):
    from recruiter import screening
    rec.cfg.company.screening.form_file = screening.save_form(rec.settings.config_dir, "anketa.pdf", b"%PDF")
    rec.interviewer.form_file = screening.form_path(rec.cfg, rec.settings.config_dir)
    rec.cfg.company.screening.form_enabled = True
    assert {"tgbot", "whatsapp", "messenger", "email"} <= FILE_CHANNELS
    assert not {"instagram", "webchat", "youtube"} & FILE_CHANNELS
    assert rec.interviewer.form_due({}, "telegram") and rec.interviewer.form_due({}, "whatsapp")
    assert not rec.interviewer.form_due({}, "instagram") and not rec.interviewer.form_due({}, "webchat")

    async def go():
        ig = rec.ingest("instagram", "55", "Salom")
        assert await rec.send_form(ig["id"]) == "no_file_channel"
        assert not await rec.send_file(ig, rec.interviewer.form_file)
        c = rec.db.get_candidate(ig["id"])
        assert c["progress"]["form"] == "skipped" and c["progress"]["form_unsent"]
        assert not any("[Fayl yuborildi" in m["text"] for m in rec.db.get_messages(ig["id"]))

        wa = rec.ingest("whatsapp", "998901", "Salom")          # fayl yubora oladi, lekin ulanmagan
        rec.file_senders.pop("whatsapp", None)
        prog = dict(wa["progress"] or {}, form="sent")
        rec.db.update_candidate(wa["id"], progress=prog)
        assert not await rec.send_file(rec.db.get_candidate(wa["id"]), rec.interviewer.form_file)
        assert "form" not in rec.db.get_candidate(wa["id"])["progress"]   # ulanganda qayta yuboriladi

        async def too_big(cand, path, caption=""):
            raise ChannelError("file_too_large", "25 MB")
        rec.file_senders["whatsapp"] = too_big
        assert not await rec.send_file(rec.db.get_candidate(wa["id"]), rec.interviewer.form_file)
        assert rec.db.get_candidate(wa["id"])["progress"]["form"] == "skipped"
    run(go())


# ================================================================== 6. Telegram bot, e-pochta, sayt chati
def test_tgbot_parse(rec):
    bot = TgBot(make_hub(rec))
    me = {"id": 42, "first_name": "Ali", "last_name": "Valiyev", "username": "ali"}
    msg = lambda **kw: {"message": {"message_id": 5, "chat": {"id": 42, "type": "private"}, "from": me, **kw}}  # noqa: E731
    assert bot.parse(msg(text="/start")).text == "Salom"
    inb = bot.parse(msg(text="/start P12"))
    assert inb.text == "#P12" and inb.event_id == "42:5" and inb.name == "Ali Valiyev" and inb.username == "ali"
    assert bot.parse(msg(text="/start hack")).text == "Salom"
    group = {"message": {"message_id": 1, "chat": {"id": -1, "type": "group"}, "from": me, "text": "hi"}}
    assert bot.parse(group) is None
    own = bot.parse(msg(contact={"user_id": 42, "phone_number": "998901234567"}))
    assert own.phone == "998901234567" and own.text
    other = bot.parse(msg(contact={"user_id": 99, "phone_number": "998900000000"}))
    assert other is None                                      # boshqa odamning raqami qabul qilinmaydi
    assert bot.parse(msg(document={"file_id": "f1", "file_name": "cv.pdf"})).media[0].kind == "document"


def _raw_mail(**headers) -> bytes:
    m = EmailMessage()
    m["From"] = headers.pop("From", "Ali <ali@mail.uz>")
    m["To"] = "hr@nur.uz"
    m["Subject"] = headers.pop("Subject", "Dizayner vakansiyasi")
    m["Message-ID"] = "<m1@mail.uz>"
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    m.set_content("Salom, ishga topshirmoqchiman.\n\nOn Mon, HR wrote:\n> eski xat")
    return m.as_bytes()


def test_mail_parse_rules():
    inb = parse_message(_raw_mail(), 1, "hr@nur.uz")
    assert inb.external_id == "ali@mail.uz" and inb.name == "Ali"
    assert inb.text.startswith("Mavzu: Dizayner vakansiyasi\n") and "eski xat" not in inb.text
    assert parse_message(_raw_mail(Subject="Re: Dizayner"), 2, "hr@nur.uz").text.startswith("Salom")
    assert parse_message(_raw_mail(Auto_Submitted="auto-replied"), 3, "hr@nur.uz") is None
    assert parse_message(_raw_mail(From="noreply@bank.uz"), 4, "hr@nur.uz") is None
    assert parse_message(_raw_mail(List_Id="<news.list>"), 5, "hr@nur.uz") is None
    assert parse_message(_raw_mail(From="hr@nur.uz"), 6, "hr@nur.uz") is None      # o'zimizning xat
    assert strip_quote("Javob\n-----Original Message-----\neski") == "Javob"
    assert not is_automatic(EmailMessage(), "ali@mail.uz", "hr@nur.uz")


def test_webchat_receive_rate_limit_and_widget(rec):
    async def go():
        hub = make_hub(rec)
        with pytest.raises(ChannelError):
            await WebChat(hub).start()                           # saytlar ro'yxati bo'sh
        assert await enable(hub, "webchat", {"origins": "https://nurprint.uz/, http://localhost:8080"})
        wc = hub.adapters["webchat"]
        assert wc.origin_ok("https://nurprint.uz") and wc.origin_ok("http://localhost:8080")
        assert not wc.origin_ok("https://evil.uz") and not wc.origin_ok(None)
        sid = "s" * 20
        with pytest.raises(ChannelError):
            wc.receive("qisqa", "salom", "1.1.1.1")
        with pytest.raises(ChannelError):
            wc.receive(sid, "   ", "1.1.1.1")
        inb = wc.receive(sid, "Salom", "1.1.1.1")
        assert inb.external_id == "w:" + sid and inb.kind == "webchat"
        for _ in range(RATE["sid"][0] - 1):
            wc.receive(sid, "x", "1.1.1.1")
        with pytest.raises(ChannelError) as e:
            wc.receive(sid, "x", "1.1.1.1")
        assert e.value.code == "rate_limited"

        hub.book.touch_in("webchat", "w:" + sid)
        await hub.send("webchat", "w:" + sid, "Javob")
        assert [i["text"] for i in wc.poll(sid, 0)] == ["Javob"]
        await hub.stop()
    run(go())
    js = widget_js("https://x.uz/w/a/b", {"title": "</script><script>alert(1)</script>"}, "ru")
    assert "</script>" not in js and "Отправить" in js


# ================================================================== 7. YouTube izohlari (xavfsiz rejim)
def _yt_comment(cid: str, text: str, at: str, author: str = "UCuser") -> dict:
    return {"snippet": {"videoId": "v1", "topLevelComment": {"id": cid, "snippet": {
        "textOriginal": text, "authorDisplayName": "Ali", "authorChannelId": {"value": author}, "publishedAt": at}}}}


def test_youtube_approve_mode_and_daily_cap(rec):
    fake = Fake()
    fake.on("POST", "/token", access_token="ya29.x", expires_in=3600)
    fake.on("GET", "/youtube/v3/channels", items=[{"id": "UCown", "snippet": {"title": "Nur Print"}}])
    fake.on("POST", "/youtube/v3/comments", id="reply-1")

    async def go():
        hub = make_hub(rec, fake)
        hub.book.save("youtube", {"client_id": "cid.apps.googleusercontent.com", "client_secret": "GOCSPX-s",
                                  "reply_cap": 1})
        hub.book.set_secret("youtube", refresh_token="1//r")
        yt = YouTube(hub)
        assert await yt.poll_once() == 0                         # birinchi marta: eski izohlarga javob yo'q
        since = rec.db.kv_get("youtube_since")
        later = (datetime.fromisoformat(since) + timedelta(minutes=1)).isoformat(timespec="seconds")
        fake.on("GET", "/youtube/v3/commentThreads", items=[
            _yt_comment("c1", "Ish bormi? Maosh qancha?", later),
            _yt_comment("c2", "Zo'r video", later, author="UCother"),
            _yt_comment("c3", "Vakansiya bormi?", later, author="UCown"),     # o'zimizniki
            _yt_comment("c4", "Ish haqida savol?", "2000-01-01T00:00:00+00:00", author="UCold")])
        assert await yt.poll_once() == 1
        items = {i["id"]: i for i in yt.recent()}
        assert items["c1"]["status"] == "pending" and items["c2"]["reason"] == "no_match"
        assert "c3" not in items and "c4" not in items
        assert "/youtube/v3/comments" not in fake.paths("POST")   # approve rejimi — o'zi javob bermaydi

        done = await yt.reply("c1")
        assert done["status"] == "replied" and yt.replies_today() == 1
        body = json.loads(fake.requests[-1].content)
        assert body["snippet"]["parentId"] == "c1" and body["snippet"]["textOriginal"]
        with pytest.raises(ChannelError):
            await yt.reply("c1")                                 # allaqachon javob berilgan
        yt._remember({"id": "c9", "author_id": "UCz", "status": "pending", "at": later, "text": "?"})
        with pytest.raises(DailyCap):
            await yt.reply("c9")                                 # kunlik chegara (1)
        assert yt.dismiss("c9")["status"] == "dismissed"
        with pytest.raises(ChannelError) as e:
            await yt.send("x", "y", {})
        assert e.value.code == "not_supported"
        assert "youtube.force-ssl" in yt.auth_url("https://panel.test/cb", "st")
        await hub.stop()
    run(go())


# ================================================================== 8. tunnel va jadval
def test_tunnel_settings():
    assert clean_public_url("https://hr.nur.uz/") == "https://hr.nur.uz"
    assert clean_public_url("https://hr.nur.uz:8443") == "https://hr.nur.uz:8443"
    assert clean_public_url("") == ""
    for bad in ("http://hr.nur.uz", "https://hr.nur.uz/panel", "https://u:p@hr.nur.uz", "https://x.uz/?a=1"):
        with pytest.raises(ValueError):
            clean_public_url(bad)
    before = Tunnel.settings()
    try:
        with pytest.raises(ValueError):
            Tunnel.save(mode="ngrok")
        with pytest.raises(ValueError):
            Tunnel.save(token="bo'sh joy")
        Tunnel.save(mode="manual", public_url="https://hr.nur.uz/", token="eyJtoken")
        s = Tunnel.settings()
        assert s == {**s, "mode": "manual", "public_url": "https://hr.nur.uz", "token_set": True}
        assert TUNNEL.public_base() == "https://hr.nur.uz" and TUNNEL.public_host() == "hr.nur.uz"
        st = TUNNEL.status()
        assert {"installed", "binary", "running", "url", "public_base", "error", "log"} <= set(st)
        assert "eyJtoken" not in json.dumps(st)                  # tunnel kaliti panelga qaytmaydi
    finally:
        Tunnel.save(mode=before["mode"], public_url=before["public_url"])


def test_scheduler_reachable(rec):
    hub = make_hub(rec)
    sch = Scheduler(rec, hub=hub)
    assert sch._reachable({"channel": "telegram", "external_id": "1"})        # Telethon — oynasi yo'q
    assert not sch._reachable({"channel": "whatsapp", "external_id": "998"})  # kanal ishlamayapti
    hub.adapters["whatsapp"] = object()
    assert not sch._reachable({"channel": "whatsapp", "external_id": "998"})  # oyna yopiq
    hub.book.touch_in("whatsapp", "998")
    assert sch._reachable({"channel": "whatsapp", "external_id": "998"})
    assert set(CHAT_KINDS) >= {"whatsapp", "instagram", "messenger", "email", "webchat", "tgbot"}
    assert not Scheduler(rec)._reachable({"channel": "instagram", "external_id": "5"})


# ================================================================== 9. panel API va tashqi so'rovlar
@pytest.fixture()
def api(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    agent = app.state.runtime.agents[ws]
    agent.rec.notes = []

    async def note(text, files=None):
        agent.rec.notes.append(text)
    monkeypatch.setattr(agent.rec, "notify", note)
    fake = Fake()
    if agent.hub is None:                     # TestClient lifespan'siz — markazni API kabi yaratamiz
        agent.hub = ChannelHub(agent.rec)
    agent.hub.transport = httpx.MockTransport(fake.handle)
    agent.hub._http = None
    agent.hub.scheduled = []
    agent.hub._schedule = agent.hub.scheduled.append
    return client, agent, app, ws, fake


def test_api_inbox_list_and_save(api):
    client, agent, app, ws, fake = api
    d = client.get("/api/inbox").json()
    kinds = [c["kind"] for c in d["channels"]]
    assert kinds == ["tgbot", "whatsapp", "instagram", "messenger", "youtube", "email", "webchat"]
    tok = agent.hub.book.hook_token()
    assert d["urls"]["hooks"]["whatsapp"] == f"https://panel.test/hook/{ws}/{tok}/whatsapp"
    assert d["urls"]["youtube_redirect"] == "https://panel.test/api/inbox/youtube/callback"
    assert f"/w/{ws}/{tok}/widget.js" in d["urls"]["widget"] and d["tunnel"]["mode"]
    r = client.put("/api/inbox/webchat", json={"fields": {"origins": ["javascript:alert(1)"]}})
    assert r.status_code == 400 and r.json()["detail"].startswith("ch_bad_origin")
    assert client.put("/api/inbox/imo", json={"fields": {}}).status_code == 400
    r = client.post("/api/inbox/instagram/enable", json={"enabled": True})
    assert r.status_code == 400 and r.json()["detail"].startswith("ch_missing_fields")
    p = client.put("/api/inbox/whatsapp", json={"fields": WA}).json()
    assert p["secret"]["access_token"]["set"] and "EAAwhatsapp" not in json.dumps(p)
    new = client.post("/api/inbox/rotate-token").json()
    assert new != tok and agent.hub.book.hook_token() != tok


def test_api_webhook_verify_and_signature(api):
    client, agent, app, ws, fake = api
    fake.on("GET", "/v25.0/1001", verified_name="Nur Print")
    client.put("/api/inbox/whatsapp", json={"fields": WA})
    vt = agent.hub.book.config("whatsapp")["verify_token"]
    tok = agent.hub.book.hook_token()
    anon = TestClient(app, base_url="https://abc.trycloudflare.com")       # internetdan, seanssiz
    url = f"/hook/{ws}/{tok}/whatsapp"
    ok = anon.get(url, params={"hub.mode": "subscribe", "hub.verify_token": vt, "hub.challenge": "8812"})
    assert ok.status_code == 200 and ok.text == "8812"                    # kanal yoqilmasdan ham tasdiqlanadi
    assert anon.get(url, params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"}
                    ).status_code == 403
    assert anon.get(f"/hook/{ws}/notright/whatsapp", params={"hub.mode": "subscribe"}).status_code == 404
    assert anon.get(f"/hook/nosuchws/{tok}/whatsapp").status_code == 404

    body, sig = signed(WA_SECRET, wa_payload("Salom", frm="998907770000", mid="wamid.api"))
    assert anon.post(url, content=body, headers={"x-hub-signature-256": sig}).text == "ok"   # o'chiq — jim
    assert client.post("/api/inbox/whatsapp/enable", json={"enabled": True}).json()["running"] is True
    assert anon.post(url, content=body, headers={"x-hub-signature-256": "sha256=00"}).status_code == 401
    assert anon.post(url, content=body, headers={"x-hub-signature-256": sig}).text == "ok"
    for _ in range(50):
        if agent.rec.db.find_candidate("whatsapp", "998907770000"):
            break
        anon.get("/w/x/y/poll")                                   # fon vazifasiga navbat berish
    assert agent.rec.db.find_candidate("whatsapp", "998907770000")
    assert anon.post(url, content=b"x" * 1_000_001, headers={"x-hub-signature-256": sig}).status_code == 413


def test_public_gate_hides_panel(api):
    client, agent, app, ws, fake = api
    assert client.get("/api/me").status_code == 200
    assert client.get("/api/me", headers={"cf-ray": "abc"}).status_code == 404
    assert client.get("/", headers={"cf-connecting-ip": "1.2.3.4"}).status_code == 404
    anon = TestClient(app, base_url="https://abc.trycloudflare.com")
    assert anon.get("/api/me").status_code == 404 and anon.post("/api/auth/login", json={}).status_code == 404
    tok = agent.hub.book.hook_token()
    assert anon.get(f"/w/{ws}/{tok}/widget.js").text == "/* chat off */"   # ochiq yo'l — ishlaydi


def test_api_webchat_flow(api):
    client, agent, app, ws, fake = api
    client.put("/api/inbox/webchat", json={"fields": {"origins": ["https://nurprint.uz"], "title": "HR"}})
    assert client.post("/api/inbox/webchat/enable", json={"enabled": True}).json()["running"] is True
    tok = agent.hub.book.hook_token()
    anon = TestClient(app, base_url="https://abc.trycloudflare.com")
    js = anon.get(f"/w/{ws}/{tok}/widget.js?lang=en")
    assert js.status_code == 200 and "Send" in js.text and js.headers["x-content-type-options"] == "nosniff"
    sid = "b" * 24
    bad = anon.post(f"/w/{ws}/{tok}/send", json={"sid": sid, "text": "Salom"}, headers={"origin": "https://evil.uz"})
    assert bad.status_code == 403 and "access-control-allow-origin" not in bad.headers
    good = anon.post(f"/w/{ws}/{tok}/send", json={"sid": sid, "text": "Salom"},
                     headers={"origin": "https://nurprint.uz"})
    assert good.status_code == 200 and good.headers["access-control-allow-origin"] == "https://nurprint.uz"
    assert anon.post(f"/w/{ws}/{tok}/send", json={"sid": "x", "text": "a"},
                     headers={"origin": "https://nurprint.uz"}).status_code == 400
    pre = anon.options(f"/w/{ws}/{tok}/send", headers={"origin": "https://nurprint.uz"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "https://nurprint.uz"
    poll = anon.get(f"/w/{ws}/{tok}/poll", params={"sid": sid, "after": 0}, headers={"origin": "https://nurprint.uz"})
    assert poll.status_code == 200 and poll.json() == {"items": []}
    assert client.post("/api/inbox/webchat/disconnect").json()["enabled"] is False
    assert anon.get(f"/w/{ws}/{tok}/widget.js").text == "/* chat off */"


# ------------------------------------------------------------------ yo'riqnomalar va panel tarjimalari
def test_guides_localized_every_language():
    import re as _re

    from recruiter.channels.base import KINDS
    from recruiter.channels.guides import CHECKED, GUIDES, localized
    assert set(GUIDES) == set(KINDS)
    out = {lang: localized(lang) for lang in ("uz", "uz_cyrl", "ru", "en")}
    for lang, g in out.items():
        assert set(g["channels"]) == set(KINDS) and g["tunnel"]["steps"] and g["unavailable"]
        for kind, c in {**g["channels"], "tunnel": g["tunnel"]}.items():
            assert c["checked"] == CHECKED and c["price"] and c["steps"], (lang, kind)
            assert all(u.startswith("https://") for u in c["links"]), (lang, kind)
            assert len(c["steps"]) == len(out["uz"]["channels"].get(kind, out["uz"]["tunnel"])["steps"]), (lang, kind)
    cyr = _re.compile("[А-Яа-яЁёЎўҚқҒғҲҳ]")
    assert all(cyr.search(s) for s in out["uz_cyrl"]["channels"]["whatsapp"]["steps"])
    all_cyrl = json.dumps(out["uz_cyrl"], ensure_ascii=False)
    for bad in ("ҳттп", "ВҳатсАпп", "ЁуТубе", "Ҳттп", "Тҳе", "ҳр@"):       # brend va texnik so'zlar lotinchada qoladi
        assert bad not in all_cyrl, bad
    assert all(cyr.search(s) for s in out["ru"]["channels"]["whatsapp"]["steps"])
    assert not cyr.search(" ".join(out["en"]["channels"]["whatsapp"]["steps"]))
    assert localized("de") == out["uz"]                     # noma'lum til — o'zbekcha


def test_api_inbox_returns_guides_in_language(api):
    client, agent, app, ws, fake = api
    d = client.get("/api/inbox?lang=ru").json()
    assert set(d["guides"]["channels"]) == {c["kind"] for c in d["channels"]}
    assert "Telegram" in " ".join(d["guides"]["channels"]["tgbot"]["steps"])
    en = client.get("/api/inbox?lang=en").json()["guides"]
    assert en["channels"]["tgbot"]["steps"] != d["guides"]["channels"]["tgbot"]["steps"]


def test_channel_codes_and_fields_have_translations():
    import re as _re
    from pathlib import Path

    from recruiter.channels.base import KINDS
    root = Path(__file__).resolve().parents[1] / "recruiter"
    i18n = (root / "web" / "static" / "i18n.js").read_text(encoding="utf-8")
    keys = {n: set(_re.findall(r'"([a-z_]+\.[a-z0-9_]+)":', _re.search(r"const " + n + r" = \{(.*?)\n\};", i18n, _re.S).group(1)))
            for n in ("UZ", "RU", "EN")}
    codes = set()
    for f in (root / "channels").glob("*.py"):
        codes |= set(_re.findall(r'ChannelError\("([a-z_]+)"', f.read_text(encoding="utf-8")))
    tunnel = (root / "channels" / "tunnel.py").read_text(encoding="utf-8")
    codes |= set(_re.findall(r'ValueError\("([a-z_]+)"\)', tunnel)) | set(_re.findall(r'"(tn_[a-z_]+)', tunnel))
    codes |= set(_re.findall(r'"ch_([a-z_]+)', (root / "web" / "channels_api.py").read_text(encoding="utf-8")))
    codes |= {"window_closed", "daily_cap"}
    assert {"bad_token", "tn_no_url", "tn_exit", "check_failed"} <= codes
    for code in codes:
        assert f"err.ch_{code}" in keys["UZ"], code
    js = (root / "web" / "static" / "app.js").read_text(encoding="utf-8")
    fields = _re.search(r"const CH_FIELDS = \{(.*?)\n\};", js, _re.S).group(1)
    names = set(_re.findall(r'(?:\[|\], |^\s+)\["([a-z_]+)"', fields, _re.M))
    assert {"token", "phone_number_id", "client_secret", "origins", "window_hours"} <= names
    for name in names:
        assert f"ib.f_{name}" in keys["UZ"], name
    for kind in KINDS:
        assert f"ib.d_{kind}" in keys["UZ"] and f"ib.k_{kind}" in keys["UZ"], kind
    assert {f"ib.meta_fields_{k}" for k in ("whatsapp", "instagram", "messenger")} <= keys["UZ"]
    assert keys["UZ"] == keys["RU"] == keys["EN"]
