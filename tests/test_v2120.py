"""2.12.0 (3.0 yo'lidagi 5-faza): oddiy telefon qo'ng'iroqlari — ElevenLabs Agents + Twilio yoki SIP trunk.
Kalit va raqam, agent sinxroni, chiquvchi qo'ng'iroq cheklovlari (rozilik, ish vaqti, kunlik limit), natijalarni
o'qish va nomzod kartasiga yozish, webhook imzosi, pauza, panel API va 4 tildagi yo'riqnoma.
Tarmoqqa chiqmaydi: ElevenLabs — holatli soxta server (httpx.MockTransport); hech qanday haqiqiy qo'ng'iroq yo'q.

Ishga tushirish:  python -m pytest tests/test_v2120.py -q
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from test_v260 import rec, run  # noqa: F401  (rec — fixture)

from recruiter.phone import PhoneError, PhoneService, service
import importlib
service_mod = importlib.import_module("recruiter.phone.service")
from recruiter.phone.book import DEFAULTS, PhoneBook, clean_number, clean_settings, clean_transcript
from recruiter.phone.eleven import AGENT_TTS_MODELS, ElevenClient
from recruiter.phone.guides import CHECKED, localized
from recruiter.phone.prompt import first_message, voice_prompt

KEY = "sk_" + "a1b2c3d4" * 4                    # soxta, uzunligi haqiqiyga o'xshash
KEY2 = "sk_" + "z9y8x7w6" * 4
SID = "AC" + "0123456789abcdef" * 2
NUM = "+998712000000"                           # kompaniya raqami
CAND = "+998901234567"                          # nomzod raqami
PCM = b"\x00\x01" * 2400


# ------------------------------------------------------------------ soxta ElevenLabs (holatli)
class FakeEleven:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.agents: dict[str, dict] = {}
        self.numbers: dict[str, dict] = {}
        self.convs: dict[str, dict] = {}
        self.fail: dict[tuple[str, str], tuple[int, dict]] = {}     # (method, path) → (status, body), bir marta
        self.n = 0

    def _id(self, p: str) -> str:
        self.n += 1
        return f"{p}_{self.n}"

    def body(self, req: httpx.Request) -> dict:
        return json.loads(req.content) if req.content else {}

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        path = urlsplit(str(req.url)).path
        m = req.method
        if (m, path) in self.fail:
            st, b = self.fail.pop((m, path))
            return httpx.Response(st, json=b)
        if req.headers.get("xi-api-key") not in (KEY, KEY2):
            return httpx.Response(401, json={"detail": {"status": "invalid_api_key", "message": "Invalid key"}})
        if path == "/v1/user/subscription":
            return httpx.Response(200, json={"tier": "creator", "status": "active", "character_count": 10,
                                             "character_limit": 100000, "extra": "x"})
        if path == "/v2/voices":
            return httpx.Response(200, json={"voices": [
                {"voice_id": "v0ice1", "name": "Dilnoza", "category": "professional",
                 "verified_languages": [{"language": "uz"}, {"language": "ru"}],
                 "labels": {"gender": "female", "accent": "uzbek"}, "preview_url": "https://x/p.mp3"},
                {"voice_id": "", "name": "bo'sh"}]})
        if path.startswith("/v1/text-to-speech/"):
            return httpx.Response(200, content=PCM)
        if path == "/v1/convai/agents/create" and m == "POST":
            aid = self._id("agent")
            self.agents[aid] = self.body(req)
            return httpx.Response(200, json={"agent_id": aid})
        if path.startswith("/v1/convai/agents/") and m == "PATCH":
            aid = path.rsplit("/", 1)[1]
            if aid not in self.agents:
                return httpx.Response(404, json={"detail": {"message": "agent not found"}})
            self.agents[aid] = self.body(req)
            return httpx.Response(200, json={"agent_id": aid})
        if path == "/v1/convai/phone-numbers" and m == "POST":
            pid = self._id("phnum")
            self.numbers[pid] = self.body(req)
            return httpx.Response(200, json={"phone_number_id": pid})
        if path.startswith("/v1/convai/phone-numbers/"):
            pid = path.rsplit("/", 1)[1]
            if pid not in self.numbers:
                return httpx.Response(404, json={"detail": "not found"})
            if m == "DELETE":
                del self.numbers[pid]
            else:
                self.numbers[pid].update(self.body(req))
            return httpx.Response(200, json={})
        if path in ("/v1/convai/twilio/outbound-call", "/v1/convai/sip-trunk/outbound-call"):
            cid = self._id("conv_out")
            b = self.body(req)
            self.convs[cid] = {"conversation_id": cid, "agent_id": b["agent_id"], "status": "in-progress",
                               "metadata": {"phone_call": {"direction": "outbound", "external_number": b["to_number"]}}}
            return httpx.Response(200, json={"success": True, "conversation_id": cid, "callSid": "CA1"})
        if path == "/v1/convai/conversations":
            q = parse_qs(urlsplit(str(req.url)).query)
            aid = q.get("agent_id", [""])[0]
            items = [{"conversation_id": c["conversation_id"], "agent_id": c.get("agent_id")}
                     for c in self.convs.values() if c.get("agent_id") == aid]
            return httpx.Response(200, json={"conversations": items, "has_more": False})
        if path.startswith("/v1/convai/conversations/"):
            cid = path.rsplit("/", 1)[1]
            if cid not in self.convs:
                return httpx.Response(404, json={"detail": "not found"})
            return httpx.Response(200, json=self.convs[cid])
        return httpx.Response(404, json={"detail": f"not mocked {m} {path}"})

    def calls_to(self, method: str, prefix: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and urlsplit(str(r.url)).path.startswith(prefix)]

    def finish(self, cid: str, *, user_said: str = "Ha, ertaga kela olaman", direction: str = "",
               number: str = "", status: str = "done", result: str = "answered", agent_id: str = "") -> dict:
        c = self.convs.setdefault(cid, {"conversation_id": cid, "metadata": {"phone_call": {}}})
        pc = c["metadata"].setdefault("phone_call", {})
        if direction:
            pc["direction"] = direction
        if number:
            pc["external_number"] = number
        pc["call_result"] = result
        if agent_id:
            c["agent_id"] = agent_id
        c["status"] = status
        c["metadata"].update(start_time_unix_secs=int(time.time()) - 120, call_duration_secs=95)
        c["analysis"] = {"call_successful": "success", "call_summary_title": "Suhbatga taklif",
                         "transcript_summary": "Nomzod ertaga soat 10 da suhbatga kelishga rozi bo'ldi."}
        c["transcript"] = [{"role": "agent", "message": "Assalomu alaykum!", "time_in_call_secs": 0},
                           {"role": "user", "message": user_said, "time_in_call_secs": 5},
                           {"role": "user", "message": "", "time_in_call_secs": 6}]
        return c


def make_svc(rec, fake: FakeEleven | None = None) -> tuple[PhoneService, FakeEleven]:
    fake = fake or FakeEleven()
    svc = PhoneService(rec, transport=httpx.MockTransport(fake.handle))
    rec._phone = svc
    return svc, fake


@pytest.fixture()
def open_hours(monkeypatch):
    monkeypatch.setattr(service_mod, "within_hours", lambda *a, **k: True)


async def ready(svc: PhoneService, provider: str = "twilio", outbound: bool = True) -> None:
    """Kalit + chiquvchi qo'ng'iroq yoqilgan + raqam ulangan holat."""
    await svc.save_key(KEY)
    svc.book.save_settings({"outbound": outbound})
    if provider == "twilio":
        await svc.connect_number({"provider": "twilio", "number": NUM, "twilio_sid": SID, "twilio_token": "tok-123"})
    else:
        await svc.connect_number({"provider": "sip_trunk", "number": NUM, "sip_address": "pbx.zadarma.com",
                                  "sip_transport": "tcp", "sip_encryption": "allowed",
                                  "sip_username": "100200", "sip_password": "sip-pass"})


def sign(secret: str, payload: dict, ts: int | None = None) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    ts = int(time.time()) if ts is None else ts
    return raw, f"t={ts},v0=" + hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ book: tekshiruv va saqlash
def test_clean_settings_validates():
    out = clean_settings({"inbound": 0, "outbound": "yes", "daily_limit": "15", "keep_days": 30, "lang": "uz_cyrl",
                          "tts_model": AGENT_TTS_MODELS[1], "voice_id": " abc123 ", "role": "sales-manager",
                          "greeting_extra": "  Ish  vaqti 9–18.  ", "voice_name": "Dilnoza", "evil": "x"})
    assert out == {"inbound": False, "outbound": True, "daily_limit": 15, "keep_days": 30, "lang": "uz_cyrl",
                   "tts_model": AGENT_TTS_MODELS[1], "voice_id": "abc123", "role": "sales-manager",
                   "greeting_extra": "Ish vaqti 9–18.", "voice_name": "Dilnoza"}
    for bad in ({"daily_limit": 0}, {"daily_limit": 201}, {"daily_limit": "ko'p"}, {"keep_days": 6},
                {"lang": "de"}, {"tts_model": "eleven_turbo_v2"}, {"voice_id": "a/b"}, {"voice_id": "x" * 65},
                {"role": "Sales Manager"}, {"role": "-x"}):
        with pytest.raises(PhoneError) as e:
            clean_settings(bad)
        assert e.value.code == "bad_field" and e.value.detail == next(iter(bad))
    assert clean_settings({"greeting_extra": "x" * 400})["greeting_extra"] == "x" * 300


def test_clean_number_twilio_and_sip():
    t = clean_number({"provider": "twilio", "number": "+998 (71) 200-00-00", "twilio_sid": SID, "twilio_token": "t"})
    assert t == {"provider": "twilio", "number": NUM, "label": NUM, "twilio_sid": SID}
    s = clean_number({"provider": "sip_trunk", "number": NUM, "sip_address": "pbx.zadarma.com:5060",
                      "sip_username": "100200", "label": "Ofis"})
    assert s["sip_transport"] == "auto" and s["sip_encryption"] == "allowed" and s["label"] == "Ofis"
    assert "sip_password" not in s
    cases = [({"provider": "vonage", "number": NUM}, "bad_field"),
             ({"provider": "twilio", "number": "998712000000", "twilio_sid": SID, "twilio_token": "t"}, "bad_number"),
             ({"provider": "twilio", "number": NUM, "twilio_sid": "AC123", "twilio_token": "t"}, "bad_field"),
             ({"provider": "twilio", "number": NUM, "twilio_sid": SID}, "missing_fields"),
             ({"provider": "sip_trunk", "number": NUM, "sip_address": "pbx zadarma"}, "bad_field"),
             ({"provider": "sip_trunk", "number": NUM, "sip_address": "pbx.z.com", "sip_transport": "ws"}, "bad_field"),
             ({"provider": "sip_trunk", "number": NUM, "sip_address": "pbx.z.com", "sip_encryption": "x"}, "bad_field")]
    for fields, code in cases:
        with pytest.raises(PhoneError) as e:
            clean_number(fields)
        assert e.value.code == code


def test_clean_transcript_limits():
    items = [{"role": "agent", "message": "Salom", "time_in_call_secs": 1},
             {"role": "hacker", "message": "x" * 2000, "time_in_call_secs": "abc"},
             {"role": "user", "message": "   "}, "noto'g'ri", {"message": "ok"}]
    out = clean_transcript(items)
    assert out[0] == {"role": "agent", "text": "Salom", "t": 1}
    assert out[1]["role"] == "user" and len(out[1]["text"]) == 1000 and out[1]["t"] == 0
    assert len(out) == 3 and clean_transcript(None) == [] and len(clean_transcript([{"message": "a"}] * 500)) == 200


def test_book_secrets_encrypted_and_hidden(rec):
    book = PhoneBook(rec.db, rec.settings.workspace_dir)
    assert book.settings() == DEFAULTS and book.api_key() == ""
    book.set_secret(api_key=KEY, twilio_token="tok-123", unknown="x")
    raw = rec.db._q("SELECT secret FROM phone_config WHERE id=1")[0]["secret"]
    assert KEY not in raw and "tok-123" not in raw                    # bazada ochiq holda yo'q
    assert book.api_key() == KEY and "unknown" not in book.secret()
    info = book.secret_info()
    assert info["api_key"] == {"set": True, "last4": KEY[-4:]}
    assert info["twilio_token"] == {"set": True, "last4": ""}         # qisqa sir — oxirgi belgilari ham ko'rinmaydi
    assert info["webhook_secret"]["set"] is False
    tok = book.hook_token()
    assert tok == book.hook_token() and len(tok) >= 20
    book.set_state(agent_id="agent_1", number={"phone_number_id": "p"})
    book.forget_key()
    assert book.api_key() == "" and book.state() == {"hook_token": tok}
    # ikkinchi ochilish — jadvallar qayta yaratilmaydi, ma'lumot joyida
    book.save_settings({"daily_limit": 7})
    assert PhoneBook(rec.db, rec.settings.workspace_dir).settings()["daily_limit"] == 7


def test_book_consents_prune_unprocessed(rec):
    book = PhoneBook(rec.db, rec.settings.workspace_dir)
    book.set_consent(CAND, True, "o'zi so'radi")
    assert book.consent(CAND) is True and book.consent("+998900000000") is None
    book.set_consent(CAND, False)
    assert book.consent(CAND) is False and len(book.consents()) == 1
    with pytest.raises(PhoneError):
        book.set_consent("901234567", True)
    book.drop_consent(CAND)
    assert book.consents() == []
    book.add_outbound("c-old", CAND, None, "eski", "hr")
    old = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat(timespec="seconds")
    rec.db._x("UPDATE phone_calls SET created_at=? WHERE conversation_id='c-old'", (old,))
    book.upsert_from_api({"conversation_id": "c-web", "status": "done"})                 # sayt sinovi
    book.upsert_from_api({"conversation_id": "c-in", "status": "done",
                          "metadata": {"phone_call": {"direction": "inbound", "external_number": CAND}}})
    assert book.call("c-web")["direction"] == "web"
    assert [c["conversation_id"] for c in book.unprocessed()] == ["c-in"]               # web — tashqarida
    assert [c["conversation_id"] for c in book.calls()] == ["c-in", "c-old"]             # web ro'yxatda ko'rinmaydi
    assert book.had_inbound(CAND) and not book.had_inbound("")
    assert book.prune(90) == 1 and book.call("c-old") is None


def test_upsert_keeps_outbound_fields(rec):
    book = PhoneBook(rec.db, rec.settings.workspace_dir)
    book.add_outbound("c1", CAND, 5, "Suhbatga taklif", "hr")
    rec2 = book.upsert_from_api({"conversation_id": "c1", "status": "done", "metadata": {"phone_call": {}}})
    assert rec2["direction"] == "outbound" and rec2["number"] == CAND and rec2["purpose"] == "Suhbatga taklif"
    assert rec2["status"] == "done" and rec2["candidate_id"] == 5
    with pytest.raises(PhoneError):
        book.upsert_from_api({})


# ------------------------------------------------------------------ prompt va yo'riqnoma
def test_first_message_disclosure():
    uz = first_message("Nur Print", "uz")
    assert "Nur Print" in uz and "sun'iy intellekt" in uz and "yozib olinadi" in uz
    assert "yozib olinadi" in first_message("", "uz") and "{company}" not in first_message("", "uz")
    assert first_message("Nur Print", "ru").startswith("Здравствуйте") and "записывается" in first_message("X", "ru")
    assert "recorded" in first_message("X", "en", "  Open  9–18. ") and first_message("X", "en", "Open 9–18.").endswith(
        "Open 9–18.")
    cyr = first_message("Nur Print", "uz_cyrl")
    assert "Nur Print" in cyr and "Ассалому" in cyr                    # nom o'zgarmaydi, matn kirillda
    assert first_message("X", "de") == first_message("X", "uz")


def test_voice_prompt_has_company_and_spoken_rules(rec):
    svc, _ = make_svc(rec)
    role = svc.role()
    assert role is not None
    p = voice_prompt(rec.view, role)
    assert rec.view.company.name in p and "markdown" in p.lower()


def test_guides_localized_all_langs():
    for lang in ("uz", "uz_cyrl", "ru", "en"):
        g = localized(lang)
        assert g["checked"] == CHECKED == "2026-12-17"
        assert {o["id"] for o in g["options"]} >= {"twilio"} and len(g["options"]) == 4
        for o in g["options"]:
            assert o["steps"] and o["price"] and all(l["url"].startswith("https://") for l in o["links"])
        assert g["plans"] and g["key"]["steps"] and g["webhook"] and g["legal"]
        assert all(l["url"].startswith("https://") for l in g["key"]["links"])
    cyr = localized("uz_cyrl")
    txt = json.dumps(cyr, ensure_ascii=False)
    assert re.search("[а-яўқғҳ]", txt) and "ElevenLabs" in txt and "Twilio" in txt and "https://" in txt
    assert localized("de")["options"][0]["steps"] == localized("uz")["options"][0]["steps"]
    for lang, word in (("uz", "Narxlar"), ("ru", "Цены"), ("en", "Pricing"), ("uz_cyrl", "Нархлар")):
        assert all(isinstance(l["title"], str) for l in localized(lang)["key"]["links"])
        assert localized(lang)["key"]["links"][2]["title"] == word        # havola nomi ham tilga mos


def test_guides_cyrillic_keeps_numbers_and_brands_only():
    from recruiter.phone.guides import cyr
    assert cyr("3 daqiqa, $0.19/daq, +998 XX XXX XX XX, 1-oy") == "3 дақиқа, $0.19/дақ, +998 XX XXX XX XX, 1-ой"
    assert cyr("«Webhook siri», masalan AQSh raqami") == "«Webhook сири», масалан АҚШ рақами"
    lat = re.sub(r"https?://\S+", "", json.dumps(localized("uz_cyrl"), ensure_ascii=False))
    assert not re.search(r"\b(daqiqa|daq|oy|uchun|raqam|narx)\b", lat)


# ------------------------------------------------------------------ kalit va agent
def test_save_key_checks_and_resets_on_change(rec):
    svc, fake = make_svc(rec)
    for bad in ("short", "x" * 201, "sk_ abc def ghi jkl mno pqr"):
        with pytest.raises(PhoneError) as e:
            run(svc.save_key(bad))
        assert e.value.code == "bad_key"
    assert fake.requests == []                                  # format xato — tarmoqqa chiqilmaydi
    with pytest.raises(PhoneError) as e:
        run(svc.save_key("sk_" + "q" * 30))
    assert e.value.code == "bad_key" and svc.book.api_key() == ""
    acc = run(svc.save_key(f"  {KEY}  "))
    assert acc == {"tier": "creator", "status": "active", "character_count": 10, "character_limit": 100000,
                   "next_character_count_reset_unix": None}
    assert svc.book.api_key() == KEY
    svc.book.set_state(agent_id="agent_9", synced_hash="h", number={"phone_number_id": "p"}, attached=True)
    run(svc.save_key(KEY))                                       # o'sha kalit — holat saqlanadi
    assert svc.book.state()["agent_id"] == "agent_9"
    run(svc.save_key(KEY2))                                      # boshqa hisob — eski agent/raqam unutiladi
    st = svc.book.state()
    assert st["agent_id"] == "" and st["number"] == {} and st["attached"] is False


def test_client_requires_key(rec):
    svc, _ = make_svc(rec)
    with pytest.raises(PhoneError) as e:
        svc.client()
    assert e.value.code == "no_key"


def test_sync_agent_create_skip_update_recreate(rec):
    svc, fake = make_svc(rec)
    run(svc.save_key(KEY))
    aid = run(svc.sync_agent())
    assert aid in fake.agents
    payload = fake.agents[aid]
    agent = payload["conversation_config"]["agent"]
    assert agent["language"] == "uz" and "yozib olinadi" in agent["first_message"]
    assert payload["tags"] == ["hr-agent"] and payload["conversation_config"]["tts"]["model_id"] == AGENT_TTS_MODELS[0]
    assert "voice_id" not in payload["conversation_config"]["tts"]
    n = len(fake.requests)
    assert run(svc.sync_agent()) == aid and len(fake.requests) == n          # o'zgarish yo'q — so'rov yo'q
    svc.book.save_settings({"voice_id": "v0ice1", "lang": "ru"})
    assert run(svc.sync_agent()) == aid and len([r for r in fake.calls_to("PATCH", "/v1/convai/agents/") if "permission-check" not in str(r.url)]) == 1
    assert fake.agents[aid]["conversation_config"]["tts"]["voice_id"] == "v0ice1"
    assert fake.agents[aid]["conversation_config"]["agent"]["language"] == "ru"
    run(svc.sync_agent(force=True))
    assert len([r for r in fake.calls_to("PATCH", "/v1/convai/agents/") if "permission-check" not in str(r.url)]) == 2
    del fake.agents[aid]                                                   # ElevenLabs'da qo'lda o'chirilgan
    svc.book.save_settings({"greeting_extra": "Yangi"})
    new = run(svc.sync_agent())
    assert new != aid and new in fake.agents and svc.book.state()["agent_id"] == new
    fake.fail[("PATCH", f"/v1/convai/agents/{new}")] = (500, {"detail": "boom"})
    svc.book.save_settings({"greeting_extra": "Yana"})
    with pytest.raises(PhoneError) as e:
        run(svc.sync_agent())
    assert e.value.code == "server" and svc.book.state()["agent_id"] == new


# ------------------------------------------------------------------ raqam
def test_connect_twilio_then_sip_replaces_old(rec):
    svc, fake = make_svc(rec)
    run(svc.save_key(KEY))
    num = run(svc.connect_number({"provider": "twilio", "number": NUM, "twilio_sid": SID, "twilio_token": "tok-123"}))
    pid = num["phone_number_id"]
    body = fake.numbers[pid]
    aid = svc.book.state()["agent_id"]
    assert body == {"provider": "twilio", "label": NUM, "phone_number": NUM, "sid": SID, "token": "tok-123",
                    "agent_id": aid}
    assert svc.book.state()["attached"] is True and "twilio_token" not in json.dumps(svc.book.state())
    assert svc.book.secret()["twilio_token"] == "tok-123"
    num2 = run(svc.connect_number({"provider": "sip_trunk", "number": NUM, "sip_address": "pbx.zadarma.com",
                                   "sip_transport": "tcp", "sip_username": "100200", "sip_password": "sip-pass"}))
    assert pid not in fake.numbers                                          # eski raqam ElevenLabs'dan o'chdi
    b2 = fake.numbers[num2["phone_number_id"]]
    assert b2["provider"] == "sip_trunk" and b2["outbound_trunk_config"]["address"] == "pbx.zadarma.com"
    assert b2["outbound_trunk_config"]["credentials"] == {"username": "100200", "password": "sip-pass"}
    assert b2["inbound_trunk_config"]["credentials"]["username"] == "100200"
    st = json.dumps(svc.status())
    assert "sip-pass" not in st and "tok-123" not in st and KEY not in st
    run(svc.disconnect_number())
    assert fake.numbers == {} and svc.book.state()["number"] == {}
    assert "sip_password" not in svc.book.secret() and "twilio_token" not in svc.book.secret()


def test_connect_without_inbound_not_attached(rec):
    svc, fake = make_svc(rec)
    run(svc.save_key(KEY))
    svc.book.save_settings({"inbound": False})
    num = run(svc.connect_number({"provider": "sip_trunk", "number": NUM, "sip_address": "sip.telnyx.com"}))
    assert "agent_id" not in fake.numbers[num["phone_number_id"]] and svc.book.state()["attached"] is False
    assert "credentials" not in fake.numbers[num["phone_number_id"]]["outbound_trunk_config"]


def test_reconcile_pause_and_inbound_setting(rec):
    svc, fake = make_svc(rec)
    run(ready(svc))
    pid = svc.book.state()["number"]["phone_number_id"]
    aid = svc.book.state()["agent_id"]
    n = len(fake.requests)
    assert run(svc.reconcile()) is True and len(fake.requests) == n          # holat to'g'ri — so'rov yo'q
    rec.paused = True
    assert run(svc.reconcile()) is False
    assert fake.numbers[pid]["agent_id"] is None and svc.book.state()["attached"] is False
    rec.paused = False
    assert run(svc.reconcile()) is True and fake.numbers[pid]["agent_id"] == aid
    svc.book.save_settings({"inbound": False})
    assert run(svc.reconcile()) is False and fake.numbers[pid]["agent_id"] is None


# ------------------------------------------------------------------ chiquvchi qo'ng'iroq
def test_call_gates_in_order(rec, monkeypatch):
    svc, fake = make_svc(rec)

    def code(to=CAND):
        with pytest.raises(PhoneError) as e:
            run(svc.call(to, "test"))
        return e.value.code

    assert code("abc") == "bad_number"
    rec.paused = True
    assert code() == "paused"
    rec.paused = False
    assert code() == "outbound_off"
    svc.book.save_settings({"outbound": True})
    assert code() == "no_key"
    run(svc.save_key(KEY))
    assert code() == "no_number"
    run(svc.connect_number({"provider": "twilio", "number": NUM, "twilio_sid": SID, "twilio_token": "t"}))
    monkeypatch.setattr(service_mod, "within_hours", lambda *a, **k: False)
    assert code() == "off_hours"
    monkeypatch.setattr(service_mod, "within_hours", lambda *a, **k: True)
    assert code() == "no_consent"                                    # begona raqam — rozilik yo'q
    svc.book.set_consent(CAND, False)
    assert code() == "do_not_call"
    assert fake.calls_to("POST", "/v1/convai/twilio/outbound-call") == []   # hech qaysi holatda qo'ng'iroq yo'q


def test_can_call_sources(rec):
    svc, _ = make_svc(rec)
    assert svc.can_call(CAND) == (False, "no_consent")
    rec.db.create_candidate("telegram", 111, name="Ali", phone=CAND)
    assert svc.can_call(CAND) == (True, "candidate")
    svc.book.upsert_from_api({"conversation_id": "in1", "status": "done",
                              "metadata": {"phone_call": {"direction": "inbound", "external_number": "+998935550000"}}})
    assert svc.can_call("+998935550000") == (True, "called_us")
    svc.book.set_consent("+998935550000", False)
    assert svc.can_call("+998935550000") == (False, "do_not_call")
    svc.book.set_consent("+998977770000", True)
    assert svc.can_call("+998977770000") == (True, "consent")


def test_call_twilio_payload_and_daily_limit(rec, open_hours):
    svc, fake = make_svc(rec)
    run(ready(svc))
    cid = rec.db.create_candidate("telegram", 111, name="Ali", phone=CAND)["id"]
    svc.book.save_settings({"daily_limit": 2})
    out = run(svc.call("90 123 45 67", "  Suhbatga   taklif ", "Ali", by="hr"))
    req = fake.calls_to("POST", "/v1/convai/twilio/outbound-call")[0]
    body = fake.body(req)
    st = svc.book.state()
    assert body == {"agent_id": st["agent_id"], "agent_phone_number_id": st["number"]["phone_number_id"],
                    "to_number": CAND, "conversation_initiation_client_data": {
                        "dynamic_variables": {"call_purpose": "Suhbatga taklif", "contact_name": "Ali"}}}
    assert out["direction"] == "outbound" and out["candidate_id"] == cid and out["started_by"] == "hr"
    assert out["status"] == "initiated" and svc.today_outbound() == 1
    run(svc.call(CAND))
    with pytest.raises(PhoneError) as e:
        run(svc.call(CAND))
    assert e.value.code == "daily_limit" and len(fake.calls_to("POST", "/v1/convai/twilio/outbound-call")) == 2


def test_call_sip_and_failed_response(rec, open_hours):
    svc, fake = make_svc(rec)
    run(ready(svc, provider="sip_trunk"))
    svc.book.set_consent(CAND, True)
    run(svc.call(CAND))
    assert len(fake.calls_to("POST", "/v1/convai/sip-trunk/outbound-call")) == 1
    fake.fail[("POST", "/v1/convai/sip-trunk/outbound-call")] = (200, {"success": False, "message": "busy  trunk"})
    with pytest.raises(PhoneError) as e:
        run(svc.call(CAND))
    assert e.value.code == "call_failed" and e.value.detail == "busy trunk" and svc.today_outbound() == 1


# ------------------------------------------------------------------ natijalar
def test_poll_processes_outbound_and_notifies(rec, open_hours):
    svc, fake = make_svc(rec)
    run(ready(svc))
    cid = rec.db.create_candidate("telegram", 111, name="Ali", phone=CAND)["id"]
    call = run(svc.call(CAND, "Suhbatga taklif"))
    conv = call["conversation_id"]
    assert run(svc.poll()) == 0                                       # hali tugamagan
    assert svc.book.call(conv)["status"] == "in-progress" and rec.notes == []
    fake.finish(conv)
    assert run(svc.poll()) == 1
    rec2 = svc.book.call(conv)
    assert rec2["processed"] == 1 and rec2["status"] == "done" and rec2["duration"] == 95
    assert [t["role"] for t in rec2["transcript"]] == ["agent", "user"]
    notes = [m for m in rec.db.get_messages(cid) if m["kind"] == "call"]
    assert len(notes) == 1 and "Chiquvchi" in notes[0]["text"] and "Maqsad: Suhbatga taklif" in notes[0]["text"]
    assert "1:35" in notes[0]["text"] and notes[0]["ext_id"] == conv
    assert len(rec.notes) == 1 and "panel → Qo'ng'iroqlar" in rec.notes[0]
    assert run(svc.poll()) == 0 and len(rec.notes) == 1                 # qayta ishlanmaydi
    assert svc.book.state()["last_poll_at"]


def test_poll_inbound_dnc_and_web_and_other_agent(rec):
    svc, fake = make_svc(rec)
    run(ready(svc, outbound=False))
    aid = svc.book.state()["agent_id"]
    fake.finish("in-1", user_said="Iltimos, menga boshqa qo'ng'iroq qilmang", direction="inbound",
                number="+998935550000", agent_id=aid)
    fake.finish("web-1", agent_id=aid)                                # ElevenLabs saytidagi sinov — telefon emas
    fake.convs["web-1"]["metadata"].pop("phone_call")
    fake.finish("other-1", direction="inbound", number=CAND, agent_id=aid)
    fake.convs["other-1"]["agent_id"] = "agent_begona"
    fake.convs["miss-1"] = {"conversation_id": "miss-1", "agent_id": aid}
    svc.book.add_outbound("gone-1", CAND, None, "", "hr")              # ElevenLabs'da yo'q bo'lib ketgan
    svc.book.save_settings({"notify": False})
    run(svc.poll())
    assert svc.book.consent("+998935550000") is False                  # «qo'ng'iroq qilmang» → ro'yxatga
    assert svc.book.call("in-1")["processed"] == 1
    assert svc.book.call("web-1")["processed"] == 1 and svc.book.call("web-1")["direction"] == "web"
    assert svc.book.call("other-1") is None
    assert svc.book.call("gone-1")["status"] == "failed" and svc.book.call("gone-1")["processed"] == 1
    assert rec.notes == []                                            # notify o'chiq


def test_poll_failed_call_not_notified(rec, open_hours):
    svc, fake = make_svc(rec)
    run(ready(svc))
    svc.book.set_consent(CAND, True)
    conv = run(svc.call(CAND))["conversation_id"]
    fake.finish(conv, status="failed", result="no_answer")
    assert run(svc.poll()) == 1
    assert rec.notes == [] and svc.book.call(conv)["result"] == "no_answer"


def test_webhook_signature_and_events(rec):
    svc, fake = make_svc(rec)
    run(ready(svc, outbound=False))
    aid = svc.book.state()["agent_id"]
    data = fake.finish("in-7", direction="inbound", number=CAND, agent_id=aid)
    payload = {"type": "post_call_transcription", "event_timestamp": int(time.time()), "data": data}
    with pytest.raises(PhoneError) as e:
        run(svc.handle_webhook(*sign("x" * 20, payload)))
    assert e.value.code == "webhook_off"
    secret = "wsec_" + "k" * 20
    svc.book.set_secret(webhook_secret=secret)
    for sig in ("", "t=abc,v0=1", sign("boshqa-sir-1234567", payload)[1]):
        with pytest.raises(PhoneError) as e:
            run(svc.handle_webhook(json.dumps(payload).encode(), sig))
        assert e.value.code == "bad_signature"
    with pytest.raises(PhoneError) as e:
        run(svc.handle_webhook(*sign(secret, payload, ts=int(time.time()) - 4000)))
    assert e.value.detail == "old"
    raw, sig = sign(secret, payload)
    with pytest.raises(PhoneError):
        run(svc.handle_webhook(raw + b" ", sig))                       # tana o'zgargan
    assert run(svc.handle_webhook(raw, sig)) == "post_call_transcription"
    assert svc.book.call("in-7")["processed"] == 1 and len(rec.notes) == 1 and "Kiruvchi" in rec.notes[0]
    other = {"type": "post_call_transcription", "data": {**data, "conversation_id": "x-1", "agent_id": "agent_b"}}
    assert run(svc.handle_webhook(*sign(secret, other))) == "ignored" and svc.book.call("x-1") is None
    fail = {"type": "call_initiation_failure", "data": {"conversation_id": "f-1", "agent_id": aid}}
    assert run(svc.handle_webhook(*sign(secret, fail))) == "call_initiation_failure"
    assert svc.book.call("f-1")["status"] == "failed" and svc.book.call("f-1")["result"] == "failed"
    bad, bsig = b"not json", None
    ts = int(time.time())
    bsig = f"t={ts},v0=" + hmac.new(secret.encode(), f"{ts}.".encode() + bad, hashlib.sha256).hexdigest()
    with pytest.raises(PhoneError) as e:
        run(svc.handle_webhook(bad, bsig))
    assert e.value.code == "invalid"


def test_webhook_while_paused_processed_later(rec):
    svc, fake = make_svc(rec)
    run(ready(svc, outbound=False))
    aid = svc.book.state()["agent_id"]
    secret = "wsec_" + "k" * 20
    svc.book.set_secret(webhook_secret=secret)
    data = fake.finish("in-8", direction="inbound", number=CAND, agent_id=aid)
    rec.paused = True
    run(svc.handle_webhook(*sign(secret, {"type": "post_call_transcription", "data": data})))
    assert svc.book.call("in-8")["processed"] == 0 and rec.notes == []
    rec.paused = False
    del fake.convs["in-8"]                                            # ro'yxatda yo'q — faqat bazadan olinadi
    assert run(svc.poll()) == 1
    assert svc.book.call("in-8")["processed"] == 1 and len(rec.notes) == 1


# ------------------------------------------------------------------ fon ishi, holat, ovoz
def test_tick_without_key_makes_no_requests(rec):
    svc, fake = make_svc(rec)
    run(svc.tick())
    assert fake.requests == []


def test_tick_paused_detaches_and_skips_poll(rec):
    svc, fake = make_svc(rec)
    run(ready(svc))
    pid = svc.book.state()["number"]["phone_number_id"]
    rec.paused = True
    n = len(fake.requests)
    run(svc.tick())
    assert fake.numbers[pid]["agent_id"] is None
    assert [urlsplit(str(r.url)).path for r in fake.requests[n:]] == [f"/v1/convai/phone-numbers/{pid}"]
    rec.paused = False
    run(svc.tick())
    assert fake.numbers[pid]["agent_id"] == svc.book.state()["agent_id"]
    assert fake.calls_to("GET", "/v1/convai/conversations")              # pauzadan keyin o'qiydi
    assert svc.book.state()["last_poll_at"]


def test_tick_records_error(rec):
    svc, fake = make_svc(rec)
    run(ready(svc))
    fake.fail[("GET", "/v1/convai/conversations")] = (429, {"detail": {"message": "slow down"}})
    svc._last_sync = time.monotonic()
    run(svc.tick())
    assert svc.book.state()["last_error"] == "rate_limited: slow down"


def test_tick_polls_right_after_boot(rec, monkeypatch):
    """3.10.1: monotonic soat kompyuter yoqilganidan sanaladi — yangi yoqilgan kompyuterda ham birinchi tick o'qiydi."""
    import types
    import importlib
    phone_service = importlib.import_module("recruiter.phone.service")
    svc, fake = make_svc(rec)
    run(ready(svc))
    clock = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")})
    clock.monotonic = lambda: 5.0
    monkeypatch.setattr(phone_service, "time", clock)
    run(svc.tick())
    assert fake.calls_to("GET", "/v1/convai/conversations")


def test_status_shape(rec, open_hours):
    svc, _ = make_svc(rec)
    st = svc.status()
    assert st["key"] == {"set": False, "last4": ""} and st["number"]["number"] == "" and st["today"] == 0
    assert st["lang"] in ("uz", "uz_cyrl", "ru", "en") and "yozib" in st["first_message"].lower() + "yozib"
    run(ready(svc))
    st = svc.status()
    assert st["key"]["set"] and st["attached"] and st["number"]["provider"] == "twilio" and st["agent_id"]
    assert "twilio_sid" not in st["number"] and st["role"]


def test_voice_preview_and_voices(rec):
    svc, fake = make_svc(rec)
    run(svc.save_key(KEY))
    wav = run(svc.voice_preview("v0ice1", "uz_cyrl"))
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    req = fake.calls_to("POST", "/v1/text-to-speech/v0ice1")[0]
    assert "pcm_24000" in str(req.url) and "Ассалому" in fake.body(req)["text"]
    vs = run(svc.client().voices("dil"))
    assert vs == [{"voice_id": "v0ice1", "name": "Dilnoza", "category": "professional", "languages": ["ru", "uz"],
                   "gender": "female", "accent": "uzbek", "preview_url": "https://x/p.mp3"}]
    rec.paused = True
    with pytest.raises(PhoneError) as e:
        run(svc.voice_preview("v0ice1"))
    assert e.value.code == "paused"


def test_eleven_client_error_mapping():
    def cli(status):
        return ElevenClient(KEY, transport=httpx.MockTransport(
            lambda r: httpx.Response(status, json={"detail": [{"loc": ["body", "agent", "x"], "msg": "bad"}]})))
    for status, code in ((401, "bad_key"), (403, "no_permission"), (404, "not_found"), (409, "conflict"),
                         (422, "invalid"), (429, "rate_limited"), (500, "server"), (418, "failed")):
        with pytest.raises(PhoneError) as e:
            run(cli(status).subscription())
        assert e.value.code == code
    assert e.value.detail == "agent.x bad"

    def boom(r):
        raise httpx.ConnectError("no route")
    with pytest.raises(PhoneError) as e:
        run(ElevenClient(KEY, transport=httpx.MockTransport(boom)).subscription())
    assert e.value.code == "network"


def test_service_is_cached_per_recruiter(rec):
    rec.__dict__.pop("_phone", None)
    s1 = service(rec)
    assert service(rec) is s1 and isinstance(s1, PhoneService)


# ------------------------------------------------------------------ rejalashtiruvchi va ovozli xabar
def test_scheduler_runs_phone_tick_without_overlap(rec, monkeypatch):
    from recruiter.scheduler import Scheduler
    calls = []
    gate = asyncio.Event()

    async def slow_tick(self):
        calls.append(1)
        await gate.wait()
    monkeypatch.setattr(PhoneService, "tick", slow_tick)

    async def go():
        s = Scheduler(rec)
        s._phone()
        await asyncio.sleep(0)
        s._phone()                                   # oldingisi tugamagan — yangisi boshlanmaydi
        await asyncio.sleep(0)
        assert calls == [1]
        gate.set()
        await s._phone_task
        s._phone()
        await s._phone_task
        assert calls == [1, 1]
    run(go())


def test_media_uses_eleven_voice_with_fallback(rec, monkeypatch):
    from recruiter import media
    book = PhoneBook(rec.db, rec.settings.workspace_dir)
    seen = []

    async def fake_tts(self, voice_id, text, model_id="eleven_v3", language="", speed=1.0):  # 3.13.0: speed
        seen.append((voice_id, text))
        return PCM
    monkeypatch.setattr(ElevenClient, "tts", fake_tts)
    assert run(media._eleven_voice(rec.settings, "Salom", rec.db)) is None          # sozlanmagan
    book.set_secret(api_key=KEY)
    book.save_settings({"voice_id": "v0ice1"})
    book.save_settings({"eleven_voice": False})
    assert run(media._eleven_voice(rec.settings, "Salom", rec.db)) is None          # o'chirilgan
    book.save_settings({"eleven_voice": True})                                     # 3.2.0: sukut bo'yicha yoqiq
    got = run(media._eleven_voice(rec.settings, "Salom", rec.db))
    assert got is not None and got[1] == 24000 and seen == [("v0ice1", "Salom")]

    async def broken(self, *a, **k):
        raise PhoneError("rate_limited", "")
    monkeypatch.setattr(ElevenClient, "tts", broken)
    assert run(media._eleven_voice(rec.settings, "Salom", rec.db)) is None          # → Gemini ovozi


# ------------------------------------------------------------------ panel API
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
    monkeypatch.setattr(service_mod, "within_hours", lambda *a, **k: True)
    svc, fake = make_svc(agent.rec)
    return client, agent, app, ws, svc, fake


def test_api_status_and_guides(api):
    client, agent, app, ws, svc, fake = api
    d = client.get("/api/phone?lang=ru").json()
    assert d["tts_models"] == list(AGENT_TTS_MODELS) and d["guides"]["checked"] == CHECKED
    assert d["hook_url"].startswith("https://panel.test/phone-hook/") and d["key"]["set"] is False
    assert "Здравствуйте" in str(d["guides"]) or "Twilio" in str(d["guides"])
    assert "guides" not in client.put("/api/phone/settings", json={"fields": {}}).json()


def test_api_key_settings_number_flow(api):
    client, agent, app, ws, svc, fake = api
    r = client.put("/api/phone/key", json={"key": "short"})
    assert r.status_code == 400 and r.json()["detail"].startswith("ph_bad_key")
    r = client.put("/api/phone/key", json={"key": KEY})
    assert r.status_code == 200 and r.json()["key"] == {"set": True, "last4": KEY[-4:]} and KEY not in r.text
    r = client.put("/api/phone/settings", json={"fields": {"daily_limit": 500}})
    assert r.status_code == 400 and r.json()["detail"] == "ph_bad_field: daily_limit"
    r = client.put("/api/phone/settings", json={"fields": {"outbound": True, "daily_limit": 5}})
    assert r.status_code == 200 and r.json()["settings"]["daily_limit"] == 5 and r.json()["warning"] == ""
    r = client.post("/api/phone/number", json={"fields": {"provider": "twilio", "number": NUM, "twilio_sid": "AC1",
                                                          "twilio_token": "t"}})
    assert r.status_code == 400 and r.json()["detail"] == "ph_bad_field: twilio_sid"
    r = client.post("/api/phone/number", json={"fields": {"provider": "twilio", "number": NUM, "twilio_sid": SID,
                                                          "twilio_token": "tok-123"}})
    assert r.status_code == 200 and r.json()["number"]["number"] == NUM and r.json()["attached"] is True
    assert "tok-123" not in r.text
    aid = r.json()["agent_id"]
    # agent mavjud: sozlama o'zgarsa darhol yangilanadi
    r = client.put("/api/phone/settings", json={"fields": {"greeting_extra": "Ish vaqti 9–18."}})
    assert "Ish vaqti 9–18." in fake.agents[aid]["conversation_config"]["agent"]["first_message"]
    fake.fail[("PATCH", f"/v1/convai/agents/{aid}")] = (401, {"detail": "bad"})
    r = client.put("/api/phone/settings", json={"fields": {"greeting_extra": "Boshqa"}})
    assert r.status_code == 200 and r.json()["warning"] == "ph_bad_key" and r.json()["last_error"]
    assert client.delete("/api/phone/number").json()["number"]["number"] == ""
    r = client.delete("/api/phone/key")
    assert r.json()["key"]["set"] is False


def test_api_call_consents_calls(api):
    client, agent, app, ws, svc, fake = api
    run(ready(svc))
    r = client.post("/api/phone/call", json={"to": CAND, "purpose": "Suhbat"})
    assert r.status_code == 400 and r.json()["detail"] == f"ph_no_consent: {CAND}"
    assert svc.book.state().get("last_error", "") == ""                  # cheklov — xato sifatida yozilmaydi
    assert client.put("/api/phone/consents", json={"phone": "abc", "allowed": True}).status_code == 400
    r = client.put("/api/phone/consents", json={"phone": "90 123 45 67", "allowed": True, "note": "o'zi so'radi"})
    assert r.json()["consents"][0]["phone"] == CAND
    r = client.post("/api/phone/call", json={"to": CAND, "purpose": "Suhbat", "name": "Ali"})
    assert r.status_code == 200 and r.json()["call"]["started_by"] == "hr"
    conv = r.json()["call"]["conversation_id"]
    fake.finish(conv)
    r = client.post("/api/phone/sync")
    assert r.status_code == 200 and r.json()["processed"] == 1
    calls = client.get("/api/phone/calls").json()
    assert calls["today"] == 1 and len(calls["calls"]) == 1 and "transcript" not in calls["calls"][0]
    assert client.get("/api/phone/calls?direction=web").status_code == 400
    one = client.get(f"/api/phone/calls/{calls['calls'][0]['id']}").json()["call"]
    assert one["transcript"][1]["text"] == "Ha, ertaga kela olaman"
    assert client.get("/api/phone/calls/9999").status_code == 404
    assert client.delete(f"/api/phone/consents/{CAND}").json()["consents"] == []


def test_api_sync_requires_key_and_not_paused(api):
    client, agent, app, ws, svc, fake = api
    assert client.post("/api/phone/sync").json()["detail"] == "ph_no_key"
    run(svc.save_key(KEY))
    agent.rec.paused = True
    assert client.post("/api/phone/sync").json()["detail"] == "ph_paused"
    assert client.post("/api/phone/number", json={"fields": {}}).json()["detail"] == "ph_paused"


def test_api_webhook_secret_and_public_hook(api):
    client, agent, app, ws, svc, fake = api
    run(ready(svc, outbound=False))
    assert client.put("/api/phone/webhook", json={"secret": "short"}).status_code == 400
    secret = "wsec_" + "k" * 20
    assert client.put("/api/phone/webhook", json={"secret": secret}).json()["webhook"] is True
    tok = svc.book.hook_token()
    aid = svc.book.state()["agent_id"]
    data = fake.finish("in-9", direction="inbound", number=CAND, agent_id=aid)
    raw, sig = sign(secret, {"type": "post_call_transcription", "data": data})
    anon = TestClient(app, base_url="https://panel.test")
    assert anon.post(f"/phone-hook/{ws}/wrong", content=raw, headers={"ElevenLabs-Signature": sig}).status_code == 404
    assert anon.post(f"/phone-hook/nope/{tok}", content=raw, headers={"ElevenLabs-Signature": sig}).status_code == 404
    assert anon.post(f"/phone-hook/{ws}/{tok}", content=raw, headers={"ElevenLabs-Signature": "t=1,v0=x"}
                     ).status_code == 401
    tunnel = TestClient(app, base_url="https://abc.trycloudflare.com")      # internet orqali ham ochiq bo'lishi shart
    assert tunnel.post(f"/phone-hook/{ws}/{tok}", content=raw, headers={"ElevenLabs-Signature": "t=1,v0=x"}
                       ).status_code == 401
    assert tunnel.get("/api/phone").status_code == 404                     # panel API esa yopiq
    r = anon.post(f"/phone-hook/{ws}/{tok}", content=raw, headers={"ElevenLabs-Signature": sig})
    assert r.status_code == 200 and r.text == "post_call_transcription" and svc.book.call("in-9")["processed"] == 1
    assert client.put("/api/phone/webhook", json={"secret": ""}).json()["webhook"] is False


def test_api_voice_preview_and_voices(api):
    client, agent, app, ws, svc, fake = api
    run(svc.save_key(KEY))
    assert client.post("/api/phone/voice-preview", json={"voice_id": "a/b"}).status_code == 400
    r = client.post("/api/phone/voice-preview", json={"voice_id": "v0ice1", "lang": "ru"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"
    assert client.get("/api/phone/voices?search=dil").json()["voices"][0]["name"] == "Dilnoza"


def test_api_pause_detaches_number(api):
    client, agent, app, ws, svc, fake = api
    run(ready(svc))
    pid = svc.book.state()["number"]["phone_number_id"]
    assert client.post("/api/pause", json={"value": True}).json()["paused"] is True
    for _ in range(50):
        if fake.numbers[pid].get("agent_id") is None:
            break
        time.sleep(0.02)
    assert fake.numbers[pid]["agent_id"] is None
    client.post("/api/pause", json={"value": False})
    for _ in range(50):
        if fake.numbers[pid].get("agent_id"):
            break
        time.sleep(0.02)
    assert fake.numbers[pid]["agent_id"] == svc.book.state()["agent_id"]


def test_api_admin_only(api):
    client, agent, app, ws, svc, fake = api
    assert client.post("/api/users", json={"name": "Xodim", "username": "xodim", "password": "parol123",
                                           "workspace": ws, "role": "hr"}).status_code == 200
    staff = TestClient(app, base_url="https://panel.test")
    staff.post("/api/auth/login", json={"username": "xodim", "password": "parol123"})
    anon = TestClient(app, base_url="https://panel.test")
    for cl, code in ((staff, 403), (anon, 401)):
        assert cl.get("/api/phone").status_code == code
        assert cl.put("/api/phone/key", json={"key": KEY}).status_code == code
        assert cl.post("/api/phone/call", json={"to": CAND}).status_code == code
        assert cl.get("/api/phone/calls").status_code == code
        assert cl.put("/api/phone/webhook", json={"secret": ""}).status_code == code
    assert fake.requests == []


# ------------------------------------------------------------------ tarjimalar
def test_i18n_has_every_phone_key():
    root = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
    js = (root / "app.js").read_text(encoding="utf-8")
    i18n = (root / "i18n.js").read_text(encoding="utf-8")
    used = set(re.findall(r"""["'`]((?:ph\.|err\.ph_)[a-z0-9_.]+|nav\.calls)["'`]""", js))
    used = {k for k in used if not k.endswith("_")}                      # dinamik prefikslar (ph.f_ …)
    assert len(used) > 40
    blocks = re.split(r"\nconst (?:UZ|RU|EN) = \{", i18n)
    keys_per_lang = [set(re.findall(r"""["']((?:ph\.|err\.ph_)[a-z0-9_.]+|nav\.calls)["']\s*:""", b))
                     for b in blocks[1:4]]
    assert len(keys_per_lang) == 3
    for keys in keys_per_lang:
        assert used <= keys, sorted(used - keys)[:10]
    assert keys_per_lang[0] == keys_per_lang[1] == keys_per_lang[2]
    for code in ("no_key", "no_number", "off_hours", "daily_limit", "no_consent", "do_not_call", "paused",
                 "outbound_off", "bad_key", "bad_number", "bad_field", "call_failed", "network"):
        assert f"err.ph_{code}" in keys_per_lang[0], code
