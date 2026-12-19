"""Agent + panel (AI soxta serverda): kalit yo'qligi, kalitni panelda kiritish, ovozli javob, nutq yordamchilari.

Ishga tushirish:  python -m pytest tests/test_web.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from recruiter import media  # noqa: E402
from recruiter.gemini import GeminiBackend  # noqa: E402

TURN = {"reply": "Rahmat! Qaysi tumanda yashaysiz?", "language": "uz_latn", "vacancy": None, "facts": [],
        "covered": [], "test_asked": [], "test_answers": [], "status": "continue", "hr_note": ""}


def setup_agent():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "HR", "username": "admin", "password": "parol123",
                                                   "company": "ALCANA", "template": "alcana"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    return client, app.state.runtime.agents[ws].rec


def mock_gemini(rec, key: str = "TEST-KEY") -> list[dict]:
    """Haqiqiy API o'rniga soxta Gemini server (testlar internetga chiqmaydi)."""
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append({"key": req.headers.get("x-goog-api-key"), "body": json.loads(req.content)})
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(TURN)}]},
                                                          "finishReason": "STOP"}], "usageMetadata": {}})

    async def no_sleep(_s):
        return None
    rec.llm.gemini = GeminiBackend(key, rpm=6000, record=rec.llm._record, transport=httpx.MockTransport(handler),
                                   sleep=no_sleep, key_loader=rec.settings.refresh_gemini_key)
    return seen


def test_missing_key_reported_and_message_kept():
    client, rec = setup_agent()
    mock_gemini(rec, key="")
    sid = client.post("/api/sim/new", json={}).json()["id"]
    r = client.post(f"/api/sim/{sid}/say", json={"text": "Salom"})
    assert r.status_code == 503
    cand = rec.db.get_candidate(sid)
    assert not cand["ai_paused"] and not (cand["progress"] or {}).get("fails")   # nomzod "aybdor" emas
    assert rec.has_unanswered(sid)                                                 # xabar saqlangan
    assert client.get("/api/settings").json()["ai"]["has_key"] is False


def test_key_saved_in_panel_is_picked_up_without_restart():
    client, rec = setup_agent()
    seen = mock_gemini(rec, key="")
    sid = client.post("/api/sim/new", json={}).json()["id"]
    assert client.post(f"/api/sim/{sid}/say", json={"text": "Salom"}).status_code == 503
    key = "AIza" + "k" * 35
    assert client.post("/api/settings/ai", json={"api_key": key}).status_code == 200
    _c, rec2 = client, client.app.state.runtime.agents[client.get("/api/me").json()["user"]["workspace"]].rec
    seen = mock_gemini(rec2, key="")                      # agent qayta yaratildi — soxta serverni qayta ulaymiz
    rec2.llm.blocked_until = 0
    r = client.post(f"/api/sim/{sid}/say", json={"text": "Salom, pechatnik ishi bo'yicha"})
    assert r.status_code == 200, r.text
    assert r.json()["reply"] == TURN["reply"] and seen[-1]["key"] == key


def test_simulator_voice_reply():
    client, rec = setup_agent()
    mock_gemini(rec)

    async def fake_tts(_s, text, voice="Kore", _db=None, speed=None):  # 3.13.0: speed
        assert voice == rec.cfg.company.voice.voice
        return b"\x00\x00" * 2400, 24000
    orig = media.synthesize
    media.synthesize = fake_tts
    try:
        sid = client.post("/api/sim/new", json={"vacancy": "pechatnik"}).json()["id"]
        d = client.post(f"/api/sim/{sid}/say", json={"text": "Salom", "voice": True}).json()
        assert d["reply"] == TURN["reply"] and d["audio"].startswith("data:audio/wav;base64,")
        typed = client.post(f"/api/sim/{sid}/say", json={"text": "Olmazorda", "voice": False}).json()
        assert typed["audio"] is None
    finally:
        media.synthesize = orig


def test_speech_helpers():
    t = media.speech_text("**Salom!** 😊 Batafsil: https://example.com\n\n- 1-savol\n- 2-savol")
    assert "*" not in t and "😊" not in t and "https" not in t and "havola" in t
    pcm = b"\x00\x08" * 24000
    assert media.pcm_to_wav(pcm, 24000)[:4] == b"RIFF"
    assert media.pcm_to_ogg_opus(pcm, 24000)[:4] == b"OggS"        # Telegram ovozli xabar formati
    assert abs(media.pcm_seconds(pcm, 24000) - 1.0) < 1e-6
