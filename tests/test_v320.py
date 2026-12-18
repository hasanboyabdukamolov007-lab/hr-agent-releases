"""3.2.0: rol xatosi, alohida agentlar (har biri o'z Telegrami va kanallari), ElevenLabs ovozi, kayfiyatlar.

Ishga tushirish:  python -m pytest tests/test_v320.py -q
"""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from recruiter import media, prompts
from recruiter.billing import license as lic
from recruiter.billing import limits
from recruiter.config import Persona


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
    yield client, app, ws
    limits.invalidate()


# ------------------------------------------------------------------------------------------ shaxs
def test_persona_clamps_moods_and_name():
    p = Persona(name="  Malika   opa ", gender="f", moods={"quvnoq": 140, "jahldor": -5, "noma'lum": 50, "xafa": "30"})
    assert p.name == "Malika opa" and p.moods == {"quvnoq": 100, "xafa": 30}


def test_persona_block_in_prompt(panel):
    client, app, ws = panel
    rec = app.state.runtime.agents[ws].rec
    rec.cfg.company.persona = Persona(name="Malika", moods={"quvnoq": 80, "jahldor": 40})
    block = prompts.persona_block(rec.cfg)
    assert "Malika" in block and "quvnoq" in block and "jahldor" in block
    assert "haqorat" in block or "qo'pol" in block            # salbiy kayfiyat chegarasi
    assert "Malika" in prompts.company_block(rec.cfg)
    rec.cfg.company.persona = Persona()
    assert prompts.persona_block(rec.cfg) == ""


# ------------------------------------------------------------------------------------- rol xatosi
def test_single_non_hr_role_routes_and_owner_identity(panel):
    client, app, ws = panel
    rec = app.state.runtime.agents[ws].rec
    assert not rec.routes_new() and rec.owner_identity() == ""      # HR — odatdagidek
    rec.roles.set_enabled("savdo-menejeri", True)
    rec.roles.set_enabled("hr-rekruter", False)
    assert rec.roles.enabled_slugs() == ["savdo-menejeri"]
    assert rec.routes_new()                                          # avval HR oqimiga tushardi
    ident = rec.owner_identity()
    assert "HR" in ident and "tanishtirma" in ident and rec.main_role().slug == "savdo-menejeri"
    assert "AI-rekruteri" not in rec.admin_prompt(chat=True).split("\n")[0]


# ---------------------------------------------------------------------------------- alohida agentlar
def test_agents_create_switch_and_isolation(panel):
    client, app, ws = panel
    from recruiter.settings import get_store
    store = get_store()
    store.set(ws, "tg_session", "HR-SESSIYA")
    store.set(ws, "tg_api_id", "12345")
    r = client.get("/api/agents")
    assert r.status_code == 200 and r.json()["active"] == ws and len(r.json()["agents"]) == 1
    assert r.json()["agents"][0]["telegram"] is True and r.json()["agents"][0]["home"] is True

    r = client.post("/api/agents", json={"name": "Dizayner Sardor", "role": "dizayner-yordamchisi", "gender": "m",
                                         "moods": {"juratli": 70}})
    assert r.status_code == 200, r.text
    data = r.json()
    new = data["active"]
    assert new != ws and len(data["agents"]) == 2
    card = next(a for a in data["agents"] if a["workspace"] == new)
    assert card["name"] == "Dizayner Sardor" and card["gender"] == "m" and card["moods"] == {"juratli": 70}
    assert card["roles"] == ["dizayner-yordamchisi"] and card["telegram"] is False
    # Telegram akkaunti ko'chmaydi, ilova kalitlari ko'chadi
    assert store.get(new, "tg_session", None, inherit=False) is None
    assert store.get(new, "tg_api_id", None, inherit=False) == "12345"
    rec = app.state.runtime.agents[new].rec
    assert rec.settings.tg_session is None and rec.cfg.company.voice.voice == "Charon"
    assert rec.routes_new() and "dizayner" in rec.owner_identity()
    assert "Dizayner Sardor" in rec.admin_prompt(chat=True)

    # panel endi yangi agent ustida ishlaydi
    assert client.get("/api/me").json()["workspace"] == new
    r = client.post(f"/api/agents/{ws}/activate")
    assert r.status_code == 200 and client.get("/api/me").json()["workspace"] == ws
    assert client.post("/api/agents/begona/activate").status_code == 404

    # shaxsni o'zgartirish
    r = client.put(f"/api/agents/{new}", json={"moods": {"jahldor": 20, "quvnoq": 60}, "gender": "f"})
    assert r.status_code == 200
    rec = app.state.runtime.agents[new].rec
    assert rec.cfg.company.persona.moods == {"jahldor": 20, "quvnoq": 60} and rec.cfg.company.voice.voice == "Kore"

    # uy agentini o'chirib bo'lmaydi; qo'shimchasi o'chadi (papka yashiriladi)
    assert client.delete(f"/api/agents/{ws}").status_code == 400
    r = client.delete(f"/api/agents/{new}")
    assert r.status_code == 200 and len(r.json()["agents"]) == 1 and new not in app.state.runtime.agents


def test_agents_bad_role_and_staff_cannot_create(panel):
    client, app, ws = panel
    assert client.post("/api/agents", json={"name": "X", "role": "yoq"}).status_code == 400
    r = client.post("/api/users", json={"name": "Ali", "username": "ali", "password": "parol123", "role": "hr",
                                        "workspace": ws})
    assert r.status_code == 200, r.text
    c2 = TestClient(app, base_url="https://panel.test")
    assert c2.post("/api/auth/login", json={"username": "ali", "password": "parol123"}).status_code == 200
    assert c2.post("/api/agents", json={"name": "X", "role": "kotib"}).status_code == 403
    assert c2.get("/api/agents").status_code == 200


# --------------------------------------------------------------------------------------- ElevenLabs
def test_eleven_voice_default_and_auto_pick(panel, monkeypatch):
    client, app, ws = panel
    rec = app.state.runtime.agents[ws].rec
    from recruiter.phone.book import PhoneBook
    book = PhoneBook(rec.db, rec.settings.workspace_dir)
    assert book.settings()["eleven_voice"] is True
    book.set_secret(api_key="el-kalit")
    calls = []

    class FakeClient:
        def __init__(self, key, *a, **k):
            assert key == "el-kalit"

        async def voices(self, search="", page_size=30):
            return [{"voice_id": "v-f", "name": "Ayol", "gender": "female"},
                    {"voice_id": "v-m", "name": "Erkak", "gender": "male"}]

        async def tts(self, voice_id, text, *a, **k):
            calls.append(voice_id)
            return b"\x00\x01" * 200

        async def aclose(self):
            pass
    import recruiter.phone.eleven as el
    monkeypatch.setattr(el, "ElevenClient", FakeClient)
    out = asyncio.run(media.synthesize(rec.settings, "Salom", voice="Charon", db=rec.db))
    assert out and calls == ["v-m"]                     # erkak ovozi avtomatik tanlandi
    book.save_settings({"eleven_voice": False})
    calls.clear()
    try:
        asyncio.run(media.synthesize(rec.settings, "Salom", voice="Charon", db=rec.db))
    except Exception:  # noqa: BLE001 — Gemini kaliti yo'q; muhimi ElevenLabs chaqirilmadi
        pass
    assert calls == []
