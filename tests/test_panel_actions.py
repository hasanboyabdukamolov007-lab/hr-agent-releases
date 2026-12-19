"""Paneldagi buyruq tugmalari: har bir amal AI'siz bajariladi, natija suhbatga yoziladi. Internetga chiqmaydi."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from fastapi.testclient import TestClient

from recruiter import media, panelchat


def _setup(monkeypatch, *, tts_ok=True, tg=True):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    rec = app.state.runtime.agents[ws].rec
    seen: dict = {"sent": [], "spoken": []}

    async def sender(cand, text, *, voice=False, **_kw):
        seen["sent"].append((cand["id"], text, voice))
        return (77, tts_ok) if voice else 77

    async def fake_tts(_s, text, voice="Kore", _db=None, speed=None):  # 3.13.0: speed
        seen["spoken"].append(text)
        return (b"\x01\x00" * 2400, 24000) if tts_ok else None

    async def no_llm(*_a, **_k):
        raise AssertionError("tugma AI'ga murojaat qilmasligi kerak")

    if tg:
        rec.senders["telegram"] = sender
    monkeypatch.setattr(media, "synthesize", fake_tts)
    monkeypatch.setattr(rec.admin, "handle", no_llm)
    c = rec.db.create_candidate("telegram", 5001, full_name="Aziza Karimova", stage="screening", source="inbound")
    return client, rec, seen, c


def _act(client, tool, args=None, label="tugma", voice=False):
    return client.post("/api/chat/action", json={"tool": tool, "args": args or {}, "label": label, "voice": voice})


def test_status_button_logs_to_chat_and_agent_memory(monkeypatch):
    client, rec, seen, _c = _setup(monkeypatch)
    r = _act(client, "pipeline_overview", label="Umumiy holat")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user"]["text"] == "Umumiy holat" and d["user"]["action"] == "pipeline_overview"
    assert d["agent"]["text"] and d["agent"]["audio"] is None and seen["spoken"] == []
    msgs = client.get("/api/chat").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "agent"] and msgs[0]["action"] == "pipeline_overview"
    hist = rec.db.kv_get(f"admin_history:{panelchat.owner_key(_uid(client))}", [])
    assert hist and hist[0]["content"] == "[Panel tugmasi] Umumiy holat"


def _uid(client):
    return client.get("/api/me").json()["user"]["id"]


def test_voice_report_button_speaks(monkeypatch):
    client, _rec, seen, _c = _setup(monkeypatch)
    d = _act(client, "pipeline_overview", label="Ovozli hisobot", voice=True).json()
    assert d["agent"]["audio"] and len(seen["spoken"]) == 1 and "Rekruting holati" in seen["spoken"][0]


def test_voice_message_to_candidate(monkeypatch):
    client, rec, seen, c = _setup(monkeypatch)
    d = _act(client, "message_candidate", {"candidate_id": f"#{c['id']}", "text": "Ertaga kuting", "voice": True}).json()
    assert seen["sent"] == [(c["id"], "Ertaga kuting", True)]
    assert d["agent"]["text"] == "Ovozli xabar yuborildi."
    last = rec.db.get_messages(c["id"])[-1]
    assert last["role"] == "hr" and last["kind"] == "voice"


def test_voice_message_falls_back_to_text(monkeypatch):
    client, _rec, seen, c = _setup(monkeypatch, tts_ok=False)
    d = _act(client, "message_candidate", {"candidate_id": c["id"], "text": "Salom", "voice": True}).json()
    assert seen["sent"] == [(c["id"], "Salom", True)] and "matn bo'lib yuborildi" in d["agent"]["text"]


def test_candidate_page_voice_send(monkeypatch):
    client, _rec, seen, c = _setup(monkeypatch)
    r = client.post(f"/api/candidates/{c['id']}/message", json={"text": "Salom", "voice": True})
    assert r.status_code == 200 and r.json()["voice"] is True and seen["sent"] == [(c["id"], "Salom", True)]
    r = client.post(f"/api/candidates/{c['id']}/message", json={"text": "Oddiy"})
    assert r.json()["voice"] is False and seen["sent"][-1] == (c["id"], "Oddiy", False)


def test_validation_and_whitelist(monkeypatch):
    client, _rec, seen, c = _setup(monkeypatch)
    assert _act(client, "delete_everything").json()["detail"] == "chat_action_bad"
    assert _act(client, "message_candidate", {"candidate_id": c["id"]}).json()["detail"] == "chat_action_bad"
    assert _act(client, "message_candidate", {"candidate_id": "abc", "text": "x"}).status_code == 400
    r = _act(client, "message_candidate", {"candidate_id": 99999, "text": "x"})
    assert r.status_code == 400 and r.json()["detail"] == "chat_no_candidate"
    assert _act(client, "schedule_call", {"target": "boss", "when": "ertaga 10:00"}).status_code == 400
    assert seen["sent"] == [] and client.get("/api/chat").json()["messages"] == []   # xato — suhbatga yozilmaydi


def test_telegram_off_is_409(monkeypatch):
    client, _rec, _seen, c = _setup(monkeypatch, tg=False)
    r = _act(client, "message_candidate", {"candidate_id": c["id"], "text": "Salom"})
    assert r.status_code == 409 and r.json()["detail"] == "telegram_off"


def test_stage_pause_and_task_buttons(monkeypatch):
    client, rec, _seen, c = _setup(monkeypatch)
    assert _act(client, "set_stage", {"candidate_id": c["id"], "stage": "reserve"}).status_code == 200
    assert rec.db.get_candidate(c["id"])["stage"] == "reserve"
    assert _act(client, "set_ai_paused", {"candidate_id": c["id"], "paused": True}).status_code == 200
    assert rec.db.get_candidate(c["id"])["ai_paused"]
    slug = next(iter(rec.cfg.vacancies))
    soon = (date.today() + timedelta(days=1)).isoformat()
    d = _act(client, "create_hiring_task", {"vacancy": slug, "headcount": "2", "deadline": soon}).json()
    assert "DIQQAT" not in d["agent"]["text"] and "muddatni uzaytirish" in d["agent"]["text"]
    t = _act(client, "list_hiring_tasks").json()["agent"]["text"]
    assert t.startswith("Topshiriqlar:") and "×2" in t


def test_owner_call_and_list(monkeypatch):
    client, rec, _seen, _c = _setup(monkeypatch)
    d = _act(client, "schedule_call", {"target": "owner", "when": "ertaga 10:00", "purpose": "hisobot"}).json()
    assert "Sozlamalar → Telegram" in d["agent"]["text"]              # rahbar ID yo'q — qayerga kiritish aytiladi
    rec.settings.tg_owner_ids = [4242]
    d = _act(client, "schedule_call", {"target": "owner", "when": "ertaga 10:00", "purpose": "hisobot"}).json()
    assert "Bajarib bo'lmadi" not in d["agent"]["text"] and "noma'lum" not in d["agent"]["text"], d["agent"]["text"]
    t = _act(client, "list_scheduled_calls").json()["agent"]["text"]
    assert t.startswith("Qo'ng'iroqlar:") and "hisobot" in t


def test_action_requires_login(monkeypatch):
    _setup(monkeypatch)
    from recruiter.web.app import create_app
    anon = TestClient(create_app())
    assert anon.post("/api/chat/action", json={"tool": "pipeline_overview", "args": {}, "label": "x"}).status_code == 401


def test_send_form_button(monkeypatch):
    client, rec, seen, c = _setup(monkeypatch)
    files = []

    async def fsender(cand, path, caption=""):
        files.append(Path(path).name)
    rec.file_senders["telegram"] = fsender
    d = _act(client, "send_form", {"candidate_id": c["id"]}).json()
    assert "yuklanmagan" in d["agent"]["text"] and files == []
    from recruiter import screening
    rec.cfg.company.screening.form_file = screening.save_form(rec.settings.config_dir, "anketa.pdf", b"%PDF")
    rec.interviewer.form_file = screening.form_path(rec.cfg, rec.settings.config_dir)
    d = _act(client, "send_form", {"candidate_id": c["id"]}).json()
    assert "anketa yuborildi" in d["agent"]["text"] and files == ["anketa.pdf"] and len(seen["sent"]) == 1
