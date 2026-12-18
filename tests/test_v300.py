"""3.0.0 (7b-faza): «Ustoz» yo'riqchisi va «Kontaktlar» sahifasi.

Tekshiriladi: Ustoz qadamlari haqiqiy ma'lumotdan hisoblanishi, yopish/rollarni tasdiqlash, sinov xabari (oddiy rol va
HR simulyatori, AI soxta), huquqlar; kontaktlarni telefon / kanal ID / qo'ng'iroq bo'yicha birlashtirish, qidiruv,
kanal filtri, tafsilot va xronologiya, qo'ng'iroqlar faqat adminga. Tarmoqqa chiqmaydi.

Ishga tushirish:  python -m pytest tests/test_v300.py -q
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recruiter.billing import license as lic
from recruiter.billing import limits
from recruiter.web.contacts_api import norm_phone

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"


@pytest.fixture()
def panel(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    r = client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                               "company": "Nur Print", "template": "gift-master"})
    assert r.status_code == 200, r.text
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    agent = app.state.runtime.agents[ws]
    yield client, app, ws, agent
    limits.invalidate()


def _ai_on(agent, monkeypatch, on=True, telegram="off"):
    real = agent.status

    def fake():
        return {**real(), "ai": on, "telegram": telegram}
    monkeypatch.setattr(agent, "status", fake)


def _staff(client, app):
    r = client.post("/api/users", json={"name": "Ali", "username": "ali", "password": "parol123", "role": "hr",
                                        "workspace": client.get("/api/me").json()["user"]["workspace"]})
    assert r.status_code == 200, r.text
    c2 = TestClient(app, base_url="https://panel.test")
    assert c2.post("/api/auth/login", json={"username": "ali", "password": "parol123"}).status_code == 200
    return c2


# ------------------------------------------------------------------ Ustoz
def test_ustoz_steps_follow_real_data(panel, monkeypatch):
    client, app, ws, agent = panel
    _ai_on(agent, monkeypatch, on=False)
    d = client.get("/api/ustoz").json()
    assert [s["id"] for s in d["steps"]] == ["company", "roles", "ai", "channel", "test"]
    assert d["total"] == 5 and d["complete"] is False and d["dismissed"] is False
    done = {s["id"]: s["done"] for s in d["steps"]}
    assert done["roles"] is False                     # HR o'zi yoqilgan, lekin admin hali ko'rmagan
    assert done["ai"] is False and done["channel"] is False and done["test"] is False

    r = client.post("/api/settings/company", json={"name": "Nur Print", "industry": "Poligrafiya",
                                                   "address": "Toshkent, Chilonzor 5"})
    assert r.status_code == 200, r.text
    assert client.post("/api/ustoz", json={"roles_ok": True}).status_code == 200
    _ai_on(agent, monkeypatch, on=True, telegram="on")
    d = client.get("/api/ustoz").json()
    done = {s["id"]: s["done"] for s in d["steps"]}
    assert done == {"company": True, "roles": True, "ai": True, "channel": True, "test": False}
    assert d["next"] == "test" and d["done_count"] == 4

    d = client.post("/api/ustoz", json={"dismissed": True}).json()
    assert d["dismissed"] is True
    assert client.post("/api/ustoz", json={"dismissed": False}).json()["dismissed"] is False


def test_ustoz_roles_step_done_when_more_roles_enabled(panel, monkeypatch):
    client, app, ws, agent = panel
    assert client.post("/api/roles/savdo-menejeri/enabled", json={"enabled": True}).status_code == 200
    d = client.get("/api/ustoz").json()
    assert {s["id"]: s["done"] for s in d["steps"]}["roles"] is True
    assert "savdo-menejeri" in d["enabled_roles"]


def test_ustoz_test_message_role_and_hr(panel, monkeypatch):
    client, app, ws, agent = panel
    rec = agent.rec
    _ai_on(agent, monkeypatch, on=False)
    r = client.post("/api/ustoz/test", json={"slug": "", "text": "Salom"})
    assert r.status_code == 400 and r.json()["detail"] == "us_no_ai"

    _ai_on(agent, monkeypatch, on=True)
    seen = {}

    class Turn:
        reply = "Assalomu alaykum! Qanday yordam bera olaman?"

    async def preview(role, dialog):
        seen["role"], seen["dialog"] = role.slug, dialog
        return Turn()
    monkeypatch.setattr(rec.role_agent, "preview", preview)
    assert client.post("/api/roles/savdo-menejeri/enabled", json={"enabled": True}).status_code == 200
    r = client.post("/api/ustoz/test", json={"slug": "savdo-menejeri", "text": "Narx qancha?"})
    assert r.status_code == 200, r.text
    assert r.json()["reply"].startswith("Assalomu") and seen == {"role": "savdo-menejeri",
                                                                  "dialog": [{"direction": "in", "text": "Narx qancha?"}]}
    assert {s["id"]: s["done"] for s in r.json()["state"]["steps"]}["test"] is True

    calls = []

    async def process(cid, *, voice=None):
        calls.append(cid)
        return "Salom! Qaysi vakansiya qiziqtiradi?"
    monkeypatch.setattr(rec, "process", process)
    r = client.post("/api/ustoz/test", json={"slug": "hr-rekruter", "text": "Ish bormi?"})
    assert r.status_code == 200, r.text and calls
    c = rec.db.get_candidate(calls[0])
    assert c["channel"] == "simulator"                 # haqiqiy nomzodlar ro'yxatiga tushmaydi
    assert all(x["id"] != c["id"] for x in client.get("/api/candidates").json())

    async def silent(cid, *, voice=None):
        return None
    monkeypatch.setattr(rec, "process", silent)
    r = client.post("/api/ustoz/test", json={"slug": "hr-rekruter", "text": "Ish bormi?"})
    assert r.status_code == 502 and r.json()["detail"].startswith("us_no_reply")


def test_ustoz_is_admin_only(panel):
    client, app, ws, agent = panel
    c2 = _staff(client, app)
    assert c2.get("/api/ustoz").status_code == 403
    assert c2.post("/api/ustoz", json={"dismissed": True}).status_code == 403
    assert c2.post("/api/ustoz/test", json={"text": "x"}).status_code == 403


# ------------------------------------------------------------------ Kontaktlar
def test_norm_phone():
    assert norm_phone("+998 (90) 123-45-67") == norm_phone("901234567") == "901234567"
    assert norm_phone("12345") == "" and norm_phone(None) == ""


def _seed(agent):
    rec = agent.rec
    db = rec.db
    a = db.create_candidate("telegram", 1001, full_name="Aziza Karimova", phone="+998 90 123-45-67", stage="new")
    db.add_message(a["id"], "candidate", "Assalomu alaykum, dizayner vakansiyasi bo'yicha")
    db.add_message(a["id"], "agent", "Va alaykum assalom! Portfoliongiz bormi?")
    db.add_message(a["id"], "note", "ichki eslatma")
    b = db.create_candidate("whatsapp", "998901234567", full_name="", phone="901234567")   # o'sha odam, boshqa kanal
    db.create_candidate("simulator", "sim-1", full_name="Sinov")
    ch = rec.role_chats.open("telegram", 1001, "savdo-menejeri", name="Aziza")       # o'sha Telegram akkaunt
    rec.role_chats.add_message(ch["id"], "in", "Banner narxi qancha?")
    other = rec.role_chats.open("instagram", "ig-77", "savdo-menejeri", name="Bobur Usmonov", username="bobur.u")
    from recruiter.phone.book import PhoneBook
    book = PhoneBook(db, rec.settings.workspace_dir)
    book.add_outbound("conv-1", "+998901234567", a["id"], "suhbat", "hr")
    book.add_outbound("conv-2", "+998935550011", None, "", "hr")
    return a, b, ch, other


def test_contacts_merge_and_filters(panel):
    client, app, ws, agent = panel
    a, b, ch, other = _seed(agent)
    d = client.get("/api/contacts").json()
    names = {c["name"] for c in d["contacts"]}
    assert "Sinov" not in names                                            # simulyator ko'rinmaydi
    az = next(c for c in d["contacts"] if c["name"] == "Aziza Karimova")
    assert az["key"] == f"c{a['id']}" and az["sources"] == 4               # 2 nomzod + rol suhbati + qo'ng'iroq
    assert az["channels"] == ["phone", "telegram", "whatsapp"]
    assert d["all"] == 3 and set(d["channels"]) >= {"instagram", "phone", "telegram", "whatsapp"}
    lone = next(c for c in d["contacts"] if c["channels"] == ["phone"])
    assert lone["phones"] == ["+998935550011"] and lone["name"] == ""

    assert [c["name"] for c in client.get("/api/contacts", params={"q": "bobur"}).json()["contacts"]] == ["Bobur Usmonov"]
    assert client.get("/api/contacts", params={"q": "@bobur.u"}).json()["total"] == 1
    assert client.get("/api/contacts", params={"q": "123 45"}).json()["contacts"][0]["name"] == "Aziza Karimova"
    assert [c["name"] for c in client.get("/api/contacts", params={"channel": "instagram"}).json()["contacts"]] == ["Bobur Usmonov"]


def test_contact_detail_timeline(panel):
    client, app, ws, agent = panel
    a, b, ch, other = _seed(agent)
    r = client.get(f"/api/contacts/r{ch['id']}")                           # istalgan manba havolasi bilan ochiladi
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["contact"]["key"] == f"c{a['id']}"
    texts = [e["text"] for e in d["timeline"]]
    assert "ichki eslatma" not in texts
    assert "Banner narxi qancha?" in texts and "Va alaykum assalom! Portfoliongiz bormi?" in texts
    kinds = {e["kind"] for e in d["timeline"]}
    assert "call" in kinds
    srcs = {e["source"] for e in d["timeline"] if e["kind"] != "call"}
    assert srcs == {"hr", "savdo-menejeri"}
    assert all("external_id" not in i for i in d["contact"]["items"])
    for bad in ("x1", "c", "c99999", "../c1", "c1;drop"):
        assert client.get(f"/api/contacts/{bad}").status_code == 404


def test_contacts_calls_only_for_admin(panel):
    client, app, ws, agent = panel
    a, *_ = _seed(agent)
    c2 = _staff(client, app)
    d = c2.get("/api/contacts").json()
    assert all("phone" not in c["channels"] for c in d["contacts"])
    az = next(c for c in d["contacts"] if c["name"] == "Aziza Karimova")
    assert az["sources"] == 3
    assert c2.get("/api/contacts/p1").status_code == 404
    tl = c2.get(f"/api/contacts/c{a['id']}").json()["timeline"]
    assert all(e["kind"] != "call" for e in tl)


def test_contacts_on_db_without_phone_table(panel):
    client, app, ws, agent = panel
    agent.rec.db.create_candidate("telegram", 5, full_name="Faqat nomzod")
    agent.rec.db._x("DROP TABLE IF EXISTS phone_calls")
    d = client.get("/api/contacts").json()
    assert [c["name"] for c in d["contacts"]] == ["Faqat nomzod"]


# ------------------------------------------------------------------ panel tarjimalari va qo'llanma
STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"


def _blocks() -> dict[str, dict[str, str]]:
    js = (STATIC / "i18n.js").read_text(encoding="utf-8")
    out = {}
    for name in ("UZ", "RU", "EN"):
        m = re.search(r"const " + name + r" = \{(.*?)\r?\n\};", js, re.S)
        assert m, name
        pairs = re.findall(r'"([A-Za-z0-9_.]+)":\s*"((?:[^"\\]|\\.)*)"', m.group(1))
        keys = [k for k, _ in pairs]
        assert len(keys) == len(set(keys)), name  # takror kalit yo'q
        out[name] = dict(pairs)
    return out


def test_panel_translations_complete():
    blocks = _blocks()
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    used = {k for k in re.findall(r't\("((?:ust|ct)\.[A-Za-z0-9_.]+)"', app_js) if not k.endswith("_")}
    used |= {"nav.ustoz", "nav.contacts"}
    used |= {"ust.s_" + s for s in ("company", "roles", "ai", "channel", "test")}
    src = (ROOT / "recruiter/web/ustoz_api.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'"(us_[a-z_]+)', src))
    assert {"us_no_ai", "us_no_roles", "us_empty", "us_no_reply"} <= codes
    used |= {"err." + c for c in codes}
    assert len(used) > 40
    for name, keys in blocks.items():
        missing = sorted(used - set(keys))
        assert not missing, (name, missing)
    # foydalanuvchilar bo'limining eski kalitlari o'zgarmagan
    assert blocks["UZ"]["us.title"] == "Foydalanuvchilar"


def test_pages_and_router():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '["contacts", "user", "nav.contacts"]' in app_js and '["ustoz", "check", "nav.ustoz"]' in app_js
    assert "ustoz: pageUstoz" in app_js and "contacts: pageContacts" in app_js
    assert 'id !== "ustoz" || isAdmin()' in app_js            # 3.3.0: guruhlangan menyu


def _texts(obj, lang):
    if isinstance(obj, dict):
        v = obj.get(lang)
        if isinstance(v, str):
            yield v
        elif isinstance(v, list):
            yield from (x for x in v if isinstance(x, str))
        for k, x in obj.items():
            if k != lang:
                yield from _texts(x, lang)
    elif isinstance(obj, list):
        for x in obj:
            yield from _texts(x, lang)


def test_guides_quote_real_buttons():
    """Qo'llanmadagi «tugma» nomlari panelda haqiqatan bor bo'lsin."""
    from recruiter.help import center, content
    assert set(content.OWN) <= set(center.slugs())  # har bir yo'riqnoma yordam markazida ko'rinadi
    blocks = _blocks()
    for slug, route in (("ustoz", "#/ustoz"), ("contacts", "#/contacts")):
        g = content.OWN[slug]
        assert g["route"] == route
        for lang, block, pat in (("uz", "UZ", r"«([^»]+)»"), ("ru", "RU", r"«([^»]+)»"), ("en", "EN", r"“([^”]+)”")):
            quotes = set()
            for s in _texts(g, lang):
                quotes |= set(re.findall(pat, s))
            assert len(quotes) >= 3, (slug, lang)
            values = set(blocks[block].values())
            missing = sorted(q for q in quotes if q not in values)
            assert not missing, (slug, lang, missing)


# ------------------------------------------------------------------ 2.6.5 -> 3.0.0 ko'chish
def _old_panel(monkeypatch, tmp_path):
    """2.6.5 kodi yaratgan haqiqiy ma'lumot papkasi (tests/fixtures/data_265.zip) ustida yangi panel."""
    import zipfile
    data = tmp_path / "data"
    with zipfile.ZipFile(ROOT / "tests" / "fixtures" / "data_265.zip") as z:
        z.extractall(data)
    monkeypatch.setenv("HR_AGENT_DATA", str(data))
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    r = client.post("/api/auth/login", json={"username": "eski", "password": "parol123"})
    assert r.status_code == 200, r.text
    return client, app, data


def test_migration_from_265_keeps_data(monkeypatch, tmp_path):
    import sqlite3
    client, app, data = _old_panel(monkeypatch, tmp_path)
    me = client.get("/api/me").json()["user"]
    assert me["workspace"] == "eski-print" and me["role"] == "admin"
    client.get("/api/overview")
    company = client.get("/api/settings").json()["company"]
    assert company["name"] == "Eski Print" and company["address"] == "Toshkent, Yunusobod 3"

    d = client.get("/api/contacts").json()
    assert d["total"] == 2
    names = {c["name"] for c in d["contacts"]}
    assert names == {"Dilnoza Karimova", "Jasur Aliyev"}
    dil = next(c for c in d["contacts"] if c["name"] == "Dilnoza Karimova")
    det = client.get(f"/api/contacts/{dil['key']}").json()
    assert [e["dir"] for e in det["timeline"]] == ["in", "out"]
    assert det["contact"]["phones"] == ["+998901112233"]

    roles = client.get("/api/roles").json()["roles"]
    assert [r["slug"] for r in roles if r["enabled"]] == ["hr-rekruter"]
    us = client.get("/api/ustoz").json()
    assert {s["id"]: s["done"] for s in us["steps"]}["company"] is True and us["dismissed"] is False
    assert client.get("/api/settings/providers").status_code == 200
    assert client.get("/api/billing").status_code == 200

    db = sqlite3.connect(data / "workspaces" / "eski-print" / "data" / "recruiter.db")
    try:
        assert db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
    finally:
        db.close()


def test_migration_runs_twice(monkeypatch, tmp_path):
    client, app, data = _old_panel(monkeypatch, tmp_path)
    client.get("/api/overview")
    from recruiter.web.app import create_app
    app2 = create_app()
    c2 = TestClient(app2, base_url="https://panel.test")
    assert c2.post("/api/auth/login", json={"username": "eski", "password": "parol123"}).status_code == 200
    c2.get("/api/overview")
    assert c2.get("/api/contacts").json()["total"] == 2
