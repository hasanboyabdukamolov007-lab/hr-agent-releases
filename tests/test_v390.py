"""3.9.0: «Tabrikchi» (bayram va shaxsiy sanalar tabrigi), Telegram bot orqali tabrik buyurtmasi → 3 variant →
belgilangan vaqtda telefon qo'ng'irog'i, va tezroq javob. Tarmoqqa chiqmaydi, AI soxta yoki o'chiq.

Ishga tushirish:  python -m pytest tests/test_v390.py -q
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_v260 import rec, run  # noqa: F401  (rec — fixture)
from test_v280 import FakeLLM, turn
from test_v383 import panel  # noqa: F401  (fixture)

from recruiter import greet_orders as go
from recruiter import greetings as gr
from recruiter.textutil import local_tz

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"


def at(rec, y, mo, d, h, mi=0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=local_tz(rec.cfg.company.utc_offset_hours))


def no_ai(rec):
    gr.save_settings(rec.db, {"use_ai": False})
    go.save_settings(rec.db, {"use_ai": False})


def tg(rec, ok=True):
    sent: list[tuple[str, str]] = []

    async def send(ext, text):
        sent.append((ext, text))
        return ok

    async def resolve(ref, name):
        return (4242, name) if ref else None
    rec.role_senders["telegram"] = send
    rec.greet_resolver = resolve
    return sent


# ------------------------------------------------------------------ bayram taqvimi
def test_lunar_dates_and_holidays():
    assert gr.lunar_date(10, 1, 2026) == date(2026, 3, 20)
    assert gr.lunar_date(12, 10, 2026) == date(2026, 5, 27)
    assert gr.lunar_date(10, 1, 2027) == date(2027, 3, 10)
    hol = {h["key"]: h for h in gr.holidays(gr.default_settings(), 2027, "uz")}
    assert hol["navroz"]["date"] == "2027-03-21" and hol["navroz"]["enabled"]
    assert not hol["konstitutsiya"]["enabled"]                     # standartda o'chiq
    assert hol["ramazon-hayiti"]["kind"] == "lunar"


def test_occasions_audience_birthday_and_skip(rec):
    s = gr.default_settings()
    ali = {"name": "Ali", "gender": "m", "birthday": "03-08", "skip": [], "work_since": ""}
    lola = {"name": "Lola", "gender": "f", "birthday": "", "skip": [], "work_since": ""}
    assert gr.occasions_for(lola, date(2027, 3, 8), s) == ["xotin-qizlar"]
    assert gr.occasions_for(ali, date(2027, 3, 8), s) == ["birthday"]     # 8-mart faqat ayollarga
    assert gr.occasions_for({**lola, "skip": ["navroz"]}, date(2027, 3, 21), s) == []
    s2 = gr.save_settings(rec.db, {"holidays": {"navroz": False}})
    assert gr.occasions_for(lola, date(2027, 3, 21), s2) == []
    with pytest.raises(ValueError):
        gr.save_settings(rec.db, {"hour": "25:00"})


# ------------------------------------------------------------------ tayyorlash va yuborish
def test_prepare_template_idempotent_and_auto(rec):
    rec.roles.set_enabled(gr.GREET_SLUG, True)
    no_ai(rec)
    rec.greet.add_contact({"name": "Dilnoza Karimova", "telegram": "@dilnoza", "gender": "f", "lang": "ru"})
    now = at(rec, 2027, 3, 7, 12)
    assert run(rec.greeter.prepare(now)) == 1
    assert run(rec.greeter.prepare(now)) == 0                     # ikkinchi marta qayta yozilmaydi
    row = rec.greet.sends()[0]
    assert row["status"] == "draft" and row["source"] == "template" and row["day"] == "2027-03-08"
    assert "8 марта" in row["text"] and "Dilnoza" in row["text"]
    assert any("tabrik tayyor" in n for n in rec.notes)
    gr.save_settings(rec.db, {"mode": "auto"})
    rec.greet.add_contact({"name": "Madina", "telegram": "@madina", "gender": "f"})
    run(rec.greeter.prepare(now))
    assert any(s["status"] == "approved" for s in rec.greet.sends())


def test_send_due_hour_pause_and_role_chat(rec):
    rec.roles.set_enabled(gr.GREET_SLUG, True)
    no_ai(rec)
    gr.save_settings(rec.db, {"mode": "auto"})
    sent = tg(rec)
    rec.greet.add_contact({"name": "Akmal", "telegram": "@akmal"})
    run(rec.greeter.prepare(at(rec, 2027, 3, 21, 7)))
    assert run(rec.greeter.send_due(at(rec, 2027, 3, 21, 8), gap=0)) == 0       # soat 09:00 dan oldin
    rec.paused = True
    assert run(rec.greeter.send_due(at(rec, 2027, 3, 21, 10), gap=0)) == 0
    rec.paused = False
    assert run(rec.greeter.send_due(at(rec, 2027, 3, 21, 10), gap=0)) == 1
    assert sent and sent[0][0] == "4242" and "Akmal" in sent[0][1]
    row = rec.greet.sends()[0]
    assert row["status"] == "sent" and row["chat_id"]
    chat = rec.role_chats.get(row["chat_id"])
    assert chat["role"] == gr.GREET_SLUG and rec.role_chats.messages(chat["id"])[-1]["direction"] == "out"
    assert rec.greet.contact(row["contact_id"])["tg_id"] == 4242


def test_past_day_skipped_and_no_telegram_notice(rec):
    rec.roles.set_enabled(gr.GREET_SLUG, True)
    no_ai(rec)
    gr.save_settings(rec.db, {"mode": "auto"})
    rec.greet.add_contact({"name": "Akmal", "telegram": "@akmal"})
    run(rec.greeter.prepare(at(rec, 2027, 3, 21, 7)))
    assert run(rec.greeter.send_due(at(rec, 2027, 3, 21, 10), gap=0)) == 0
    assert any("Telegrami ulanmagan" in n for n in rec.notes)
    run(rec.greeter.send_due(at(rec, 2027, 3, 22, 10), gap=0))
    assert rec.greet.sends()[0]["status"] == "skipped"


def test_greeter_reply_uses_context_note(rec):
    rec.roles.set_enabled(gr.GREET_SLUG, True)
    tg(rec)
    c = rec.greet.add_contact({"name": "Akmal", "telegram": "@akmal", "relation": "hamkor"})
    chat = rec.role_chats.open("telegram", "4242", gr.GREET_SLUG, name="Akmal")
    rec.greet.set_tg(c["id"], 4242)
    rec.role_chats.add_message(chat["id"], "in", "Rahmat! Sizni ham tabriklayman")
    fake = FakeLLM(turn(reply="Rahmat, Akmal aka!"))
    rec.llm.parse = fake
    assert run(rec.role_process(chat["id"])) == "Rahmat, Akmal aka!"
    kw = fake.calls[0]
    assert kw.get("fast") is True                                  # tezkor model
    note = json.dumps(kw["messages"], ensure_ascii=False)
    assert "hamkor" in note and "AI" in note


def test_router_outbound_only_and_order_role_routable(rec):
    from recruiter.router import keyword_match
    rec.roles.set_enabled(gr.GREET_SLUG, True)
    rec.roles.set_enabled(go.ORDER_SLUG, True)
    slugs = [r.slug for r in rec.router.routable()]
    assert gr.GREET_SLUG not in slugs and go.ORDER_SLUG in slugs
    assert keyword_match("Onamni tabriklab qo'ying, iltimos", rec.router.routable()) == go.ORDER_SLUG
    assert rec.accepts_new()


# ------------------------------------------------------------------ buyurtma (bot)
def order_chat(rec, channel="tgbot", ext="900"):
    sent: list[tuple[str, str]] = []

    async def send(e, text):
        sent.append((e, text))
        return True
    rec.role_senders[channel] = send
    rec.roles.set_enabled(go.ORDER_SLUG, True)
    chat = rec.role_chats.open(channel, ext, go.ORDER_SLUG, name="Sardor")
    return chat, sent


def say(rec, chat, text):
    rec.role_chats.add_message(chat["id"], "in", text)
    return run(rec.role_process(chat["id"]))


def tomorrow_10(rec) -> str:
    d = datetime.now(local_tz(rec.cfg.company.utc_offset_hours)) + timedelta(days=1)
    return d.strftime("%d.%m.%Y") + " 10:00"


def fill_order(rec, chat, phone="90 111 22 33"):
    say(rec, chat, "Salom")
    say(rec, chat, "Onam Gulnora")
    say(rec, chat, phone)
    say(rec, chat, "1")
    say(rec, chat, "o'g'li Sardor")
    say(rec, chat, "-")
    say(rec, chat, tomorrow_10(rec))
    return say(rec, chat, "1")


def test_order_flow_without_ai(rec):
    no_ai(rec)
    chat, sent = order_chat(rec)
    rec.llm.parse = FakeLLM()                                     # AI chaqirilsa — xato
    out = fill_order(rec, chat)
    assert "3 ta variant" in out and "Gulnora" in out and "Sardor" in out
    order = rec.greet_orders.book.draft_for(chat["id"])
    assert order["phone"] == "+998901112233" and order["occasion"] == "birthday" and len(order["variants"]) == 3
    assert order["source"] == "template"
    out = say(rec, chat, "2")
    assert "Tekshiring" in out and order["variants"][1] in out
    out = say(rec, chat, "ha")
    assert "qabul qilindi" in out
    order = rec.greet_orders.book.get(order["id"])
    assert order["status"] == "new" and order["text"] == order["variants"][1]
    assert any("Tabrik buyurtmasi" in n and "tasdiq kutmoqda" in n for n in rec.notes)
    assert len(sent) == 10 and all(e == "900" for e, _ in sent)


def test_order_flow_ai_variants_and_custom_text(rec):
    go.save_settings(rec.db, {"use_ai": True})
    chat, _ = order_chat(rec)
    rec.greet_orders._ai_ok = lambda s: True
    fake = FakeLLM(go.Variants(variants=["A tabrik matni.", "B tabrik matni.", "C tabrik matni."]),
                   go.Variants(variants=["D", "E", "F"]))
    rec.llm.parse = fake
    out = fill_order(rec, chat)
    assert "1. A tabrik matni." in out and fake.calls[0]["fast"] is True and fake.calls[0]["purpose"] == "greet:order"
    out = say(rec, chat, "qayta")
    assert "1. D" in out and len(fake.calls) == 2
    mine = "Aziz onajonim, tug'ilgan kuningiz bilan! Sizni juda yaxshi ko'raman."
    out = say(rec, chat, mine)
    assert mine in out
    order = rec.greet_orders.book.draft_for(chat["id"])
    assert order["source"] == "customer"


def test_order_validation_dnc_window_cancel(rec):
    no_ai(rec)
    from recruiter.phone import service
    service(rec).book.set_consent("+998901112233", False)
    chat, _ = order_chat(rec)
    say(rec, chat, "Salom")
    say(rec, chat, "Gulnora")
    assert "tushunmadim" in say(rec, chat, "12345")
    assert "qo'ng'iroq qilinmasligi" in say(rec, chat, "+998 90 111 22 33")
    say(rec, chat, "+998 90 111 22 34")
    say(rec, chat, "Yubiley")
    say(rec, chat, "Sardor")
    say(rec, chat, "-")
    d = datetime.now(local_tz(rec.cfg.company.utc_offset_hours)) + timedelta(days=1)
    assert "09:00–21:00" in say(rec, chat, d.strftime("%d.%m.%Y") + " 23:30")
    assert "bekor qilindi" in say(rec, chat, "bekor")
    assert rec.greet_orders.book.draft_for(chat["id"]) is None
    out = say(rec, chat, "Здравствуйте")                             # yangi buyurtma, ruscha
    assert "Кого поздравляем" in out


def test_order_per_customer_limit(rec):
    no_ai(rec)
    go.save_settings(rec.db, {"per_customer": 1})
    chat, _ = order_chat(rec)
    fill_order(rec, chat)
    say(rec, chat, "1")
    say(rec, chat, "ha")
    assert "faol buyurtma" in say(rec, chat, "Yana bitta")


def test_approve_call_and_result(rec, monkeypatch):
    no_ai(rec)
    chat, sent = order_chat(rec)
    fill_order(rec, chat)
    say(rec, chat, "1")
    say(rec, chat, "ha")
    order = rec.greet_orders.book.list()[0]
    calls = []

    from recruiter.phone import service
    svc = service(rec)

    async def fake_call(to, purpose="", name="", by="", **kw):
        calls.append({"to": to, "purpose": purpose, "name": name, "by": by, **kw})
        return svc.book.add_outbound("conv-1", to, None, purpose, by)
    monkeypatch.setattr(svc, "call", fake_call)
    due = datetime.fromisoformat(order["due_at"])
    assert run(rec.greet_orders.tick(due + timedelta(minutes=1))) == 0          # tasdiqlanmagan
    run(rec.greet_orders.approve(order["id"]))
    assert "tasdiqlandi" in sent[-1][1]
    assert run(rec.greet_orders.tick(due - timedelta(minutes=5))) == 0          # vaqti kelmagan
    assert run(rec.greet_orders.tick(due + timedelta(minutes=1))) == 1
    c = calls[0]
    assert c["to"] == "+998901112233" and c["greeting"] == order["text"] and c["allow_new"] is True
    assert c["hours"] == ("09:00", "21:00") and c["name"] == "Onam Gulnora"
    assert rec.greet_orders.book.get(order["id"])["status"] == "calling"
    svc.book.mark("conv-1", status="done")
    run(rec.greet_orders.tick(due + timedelta(minutes=3)))
    assert rec.greet_orders.book.get(order["id"])["status"] == "done"
    assert "yakunlandi" in sent[-1][1]


def test_late_order_fails_and_phone_error_reported(rec, monkeypatch):
    no_ai(rec)
    go.save_settings(rec.db, {"mode": "auto"})
    chat, sent = order_chat(rec)
    fill_order(rec, chat)
    say(rec, chat, "1")
    assert "rejaga qo'yildi" in say(rec, chat, "ha")
    order = rec.greet_orders.book.list()[0]
    assert order["status"] == "approved"
    due = datetime.fromisoformat(order["due_at"])
    run(rec.greet_orders.tick(due + timedelta(hours=3)))
    assert rec.greet_orders.book.get(order["id"])["status"] == "failed"
    assert "amalga oshmadi" in sent[-1][1]
    # qayta tasdiqlash → telefon sozlanmagan → xato sababi saqlanadi
    run(rec.greet_orders.approve(order["id"]))
    run(rec.greet_orders.tick(due + timedelta(minutes=1)))
    o = rec.greet_orders.book.get(order["id"])
    assert o["status"] == "failed" and o["error"].startswith("outbound_off")


def test_phone_call_greeting_variables(rec, monkeypatch):
    from test_v2120 import CAND, make_svc, ready, service_mod
    svc, fake = make_svc(rec)
    run(ready(svc))
    seen = {}

    def within(offset, start, end):
        seen["win"] = (start, end)
        return True
    monkeypatch.setattr(service_mod, "within_hours", within)
    from recruiter.phone import PhoneError
    with pytest.raises(PhoneError) as e:
        run(svc.call(CAND, "Tabrik", "Gulnora", greeting="Tabriklayman!"))
    assert e.value.code == "no_consent"
    run(svc.call(CAND, "Tabrik", "Gulnora", greeting="  Tabriklayman,   onajon! ", hours=("09:00", "21:00"),
                 allow_new=True))
    assert seen["win"] == ("09:00", "21:00")
    body = fake.body(fake.calls_to("POST", "/v1/convai/twilio/outbound-call")[0])
    assert body["conversation_initiation_client_data"]["dynamic_variables"] == {
        "call_purpose": "Tabrik", "contact_name": "Gulnora", "greeting_text": "Tabriklayman, onajon!"}
    svc.book.set_consent(CAND, False)
    with pytest.raises(PhoneError) as e:
        run(svc.call(CAND, "Tabrik", greeting="x", allow_new=True))
    assert e.value.code == "do_not_call"
    assert "greeting_text" in svc.agent_payload()["conversation_config"]["agent"]["dynamic_variables"][
        "dynamic_variable_placeholders"]
    assert "{{greeting_text}}" in svc.agent_payload()["conversation_config"]["agent"]["prompt"]["prompt"]


# ------------------------------------------------------------------ tezlik
def test_reply_delays_capped(rec):
    t = rec.cfg.company.reply_timing
    t.debounce_seconds, t.typing_max_seconds, t.typing_min_seconds = 12, 12, 2
    assert rec.reply_delay() == 4.0 and rec.reply_delay(role=True) == 2.0
    assert rec.typing_delay("x" * 2000) == 4.0 and rec.typing_delay("ok") == 1.0
    t.debounce_seconds = 1
    assert rec.reply_delay() == 1


def test_interview_and_admin_use_low_effort():
    src = (ROOT / "recruiter" / "interviewer.py").read_text(encoding="utf-8")
    assert re.search(r'purpose="interview", effort="low"', src)
    assert 'purpose="admin", effort="low"' in (ROOT / "recruiter" / "admin.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------ panel
def test_greet_api(panel):
    client, _ = panel
    d = client.get("/api/greet").json()
    assert d["orders"]["slug"] == go.ORDER_SLUG and d["orders"]["items"] == [] and not d["orders"]["bound"]
    r = client.post("/api/greet/contacts", json={"name": "Ali", "telegram": "t.me/ali_v", "birthday": "14.05"})
    assert r.status_code == 200 and r.json()["contact"]["telegram"] == "@ali_v"
    assert client.post("/api/greet/contacts", json={"name": ""}).json()["detail"] == "gr_name_required"
    assert client.post("/api/greet/orders/settings", json={"call_start": "20:00", "call_end": "10:00"}).status_code == 400
    r = client.post("/api/greet/orders/settings", json={"call_start": "10:00", "call_end": "20:00", "mode": "auto"})
    assert r.json()["settings"]["call_end"] == "20:00"
    assert client.post("/api/greet/orders/99/approve").status_code == 404


def test_i18n_keys_in_all_languages():
    s = (STATIC / "i18n.js").read_text(encoding="utf-8")
    keys = []
    for name in ("UZ", "RU", "EN"):
        start = s.index(f"const {name} = {{")
        block = s[start:s.index("\n};", start)]
        keys.append({k for k in re.findall(r'"((?:gr|err\.gr)[a-z_.]*)":', block)})
    assert keys[0] == keys[1] == keys[2] and "gr.tab_orders" in keys[0] and "gr.st_o_new" in keys[0]
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for k in re.findall(r't\("(gr\.[a-z_]*[a-z])"', js):
        assert k in keys[0], k
