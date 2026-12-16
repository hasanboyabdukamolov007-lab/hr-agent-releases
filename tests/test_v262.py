"""2.6.2: e'lon kanali admini nomzod oqimiga tushmaydi, ketma-ket xabarlarga bitta javob, to'lov rekvizitlari HR'ga."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from test_v260 import FakeTG, _approved, _llm, _reply, local, rec, run  # noqa: F401  (rec — fixture)

from recruiter import adplace
from recruiter.telegram_agent import TelegramAgent

CARD = "8600 1234 5678 9012"           # soxta raqam
TARIFF = "💰 Tariflar:\n1️⃣ 1 martalik — 160 000 soʻm\n2️⃣ 2 martalik — 240 000 soʻm\n💳 Click • Payme"
DETAILS = f"🏦 Karta raqami:\n{CARD} \n\n👤 Karta egasi:\nAliyeva Dilnoza"
RECEIPT = "📩 To‘lov amalga oshirilgandan so‘ng chek (skrinshot)ni admin ga yuborishni unutmang!"


def test_payment_details_parsed():
    d = adplace.payment_details(DETAILS + "\n" + RECEIPT)
    assert d == {"card": CARD, "holder": "Aliyeva Dilnoza", "receipt": True}
    assert adplace.payment_details("1 000 000 soʻm, tel +998 90 123 45 67") == {}
    assert adplace.payment_details("Karta: 8600123456789012")["card"] == CARD


def _contacted(rec, n, monkeypatch):
    tg = FakeTG(n)
    rec.ad_tg = tg
    _approved(rec)
    ch = run(adplace.contact_step(rec, tg, n))
    head = []

    async def notify_head(text):
        head.append(text)
        return True
    monkeypatch.setattr(rec, "notify_head_hr", notify_head)
    return tg, ch, head


def test_payment_request_includes_card_holder_and_receipt(rec, monkeypatch):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg, ch, head = _contacted(rec, n, monkeypatch)
    _llm(rec, _reply(price="1 martalik — 160 000 soʻm", amount=160000, currency="UZS", terms="Click/Payme",
                     reply="Rahmat, HR menejerimizga yetkazaman."))
    reply = run(adplace.on_admin_message(rec, tg, ch, "\n\n".join([TARIFF, DETAILS, RECEIPT]), n))
    assert reply.startswith("Rahmat")
    req, = head
    assert f"Karta: {CARD}" in req and "Karta egasi: Aliyeva Dilnoza" in req
    assert "chekni (skrinshot) @ish_reklama_admin ga yuborishni" in req and "tekshiring" in req
    assert rec.db.get_ad_channel(ch["id"])["meta"]["hold_sent"] is True


def test_offer_waits_for_decision_no_ai_and_late_details_go_to_hr(rec, monkeypatch):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg, ch, head = _contacted(rec, n, monkeypatch)
    _llm(rec, _reply(price="160 000 soʻm", amount=160000, currency="UZS", reply=""))
    assert run(adplace.on_admin_message(rec, tg, ch, TARIFF, n)) is None
    assert "admin hali yubormadi" in head[0]
    calls = _llm(rec, _reply(reply="Yana nimadir"))
    ch = rec.db.get_ad_channel(ch["id"])
    assert run(adplace.on_admin_message(rec, tg, ch, DETAILS, n)) == adplace.HOLD_REPLY   # bir marta
    assert "admin rekvizit yubordi" in head[-1] and f"Karta: {CARD}" in head[-1]
    ch = rec.db.get_ad_channel(ch["id"])
    assert run(adplace.on_admin_message(rec, tg, ch, "Tariflar sizga maqul bo'ldimi?", n)) is None
    assert not calls and len(head) == 2                                  # AI yo'q, takror so'rov yo'q


def test_after_nopay_admin_gets_no_more_replies(rec, monkeypatch):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg, ch, head = _contacted(rec, n, monkeypatch)
    rec.db.update_ad_channel(ch["id"], status="offer")
    out = run(adplace.command(rec, f"/tolamaymiz {ch['id']}", by="head_hr"))
    assert "o'tkazib yuborildi" in out and tg.sent[-1][1].startswith("Rahmat, javobingiz uchun")
    ch = rec.db.get_ad_channel(ch["id"])
    assert ch["status"] == "skipped" and ch["meta"]["skipped_by"] == "head_hr"
    calls = _llm(rec, _reply(reply="ok"))
    assert run(adplace.on_admin_message(rec, tg, ch, "Tariflar sizga maqul bo'ldimi?", n)) is None and not calls


def test_same_reply_not_repeated(rec, monkeypatch):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg, ch, head = _contacted(rec, n, monkeypatch)
    _llm(rec, _reply(reply="Assalomu alaykum! E'lon joylash narxi va shartlari haqida ma'lumot bersangiz."))
    assert run(adplace.on_admin_message(rec, tg, ch, "Assalomu alaykum", n))
    ch = rec.db.get_ad_channel(ch["id"])
    _llm(rec, _reply(reply="Assalomu alaykum! E'lon joylash narxi va shartlari haqida ma'lumot bersangiz"))
    assert run(adplace.on_admin_message(rec, tg, ch, "Kanallarimiz ro'yxati: ...", n)) is None


class FakeClient:
    def __init__(self):
        self.sent = []

    async def send_message(self, peer, text, **kw):
        self.sent.append((peer, text))


def _agent(rec):
    a = object.__new__(TelegramAgent)
    a.rec, a.client, a.AD_QUIET = rec, FakeClient(), 0.05
    return a


def test_admin_routing_never_candidate(rec):
    a = _agent(rec)
    ch = rec.db.add_ad_channel("@k", title="K", admin="@k_admin", status="skipped", admin_id=55)
    rec.db.create_candidate("telegram", 55, name="Admin", vacancy=next(iter(rec.cfg.vacancies)), stage="screening")
    assert a.ad_admin_channel(SimpleNamespace(id=55, username="k_admin"))["id"] == ch["id"]   # ID — har doim admin
    other = rec.db.add_ad_channel("@m", title="M", admin="@m_admin", status="contacted")
    assert a.ad_admin_channel(SimpleNamespace(id=66, username="m_admin"))["id"] == other["id"]
    rec.db.create_candidate("telegram", 66, name="Nomzod", vacancy=next(iter(rec.cfg.vacancies)))
    assert a.ad_admin_channel(SimpleNamespace(id=66, username="m_admin")) is None    # faqat username + nomzod
    assert a.ad_admin_channel(SimpleNamespace(id=77, username="k_admin")) is None    # yopilgan — faqat ID bilan


def test_burst_gets_one_reply_and_wrong_candidate_is_closed(rec, monkeypatch):
    a = _agent(rec)
    ch = rec.db.add_ad_channel("@k", title="K", admin="@k_admin", status="contacted", admin_id=55)
    cand = rec.db.create_candidate("telegram", 55, name="Admin", vacancy=next(iter(rec.cfg.vacancies)),
                                   stage="screening")
    seen = []

    async def on_admin(rec_, tg, ch_, text, now=None):
        seen.append(text)
        return "Rahmat, HR menejerimizga yetkazaman."
    monkeypatch.setattr(adplace, "on_admin_message", on_admin)
    sender = SimpleNamespace(id=55, username="k_admin")

    async def burst():
        for t in (TARIFF, DETAILS, RECEIPT):
            await a._on_ad_admin(SimpleNamespace(raw_text=t), sender, ch)
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)
    run(burst())
    assert seen == ["\n\n".join([TARIFF, DETAILS, RECEIPT])] and len(a.client.sent) == 1
    c = rec.db.get_candidate(cand["id"])
    assert c["stage"] == "not_candidate" and c["ai_paused"]
