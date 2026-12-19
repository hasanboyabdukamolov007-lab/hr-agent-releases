"""Panel ichidagi agent suhbati: matn, ovozli savol (mikrofon → matn) va ovozli javob. Internetga chiqmaydi."""
from __future__ import annotations

import io
import os
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from recruiter import media, panelchat  # noqa: E402
from recruiter.admin import AdminReply  # noqa: E402


def _wav(secs: float = 1.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * secs))
    return buf.getvalue()


def _setup(monkeypatch, reply=None, tts_ok=True, transcript="bugun nima o'zgardi"):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    rec = app.state.runtime.agents[ws].rec
    seen: dict = {"handled": [], "spoken": [], "heard": []}

    async def fake_handle(owner, text):
        seen["handled"].append((owner, text))
        return reply(text) if callable(reply) else (reply or AdminReply("3 ta yangi nomzod bor."))

    async def fake_tts(_s, text, voice="Kore", _db=None, speed=None):  # 3.13.0: speed
        seen["spoken"].append(text)
        return (b"\x01\x00" * 2400, 24000) if tts_ok else None

    async def fake_stt(_s, path, _db=None):
        seen["heard"].append(Path(path).read_bytes()[:4])
        return transcript

    monkeypatch.setattr(rec.admin, "handle", fake_handle)
    monkeypatch.setattr(media, "synthesize", fake_tts)
    monkeypatch.setattr(media, "transcribe", fake_stt)
    return client, rec, seen


def test_text_chat_roundtrip_and_history(monkeypatch):
    client, _rec, seen = _setup(monkeypatch)
    r = client.post("/api/chat", json={"text": "holat qanday?"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user"]["text"] == "holat qanday?" and d["user"]["role"] == "user"
    assert d["agent"]["text"] == "3 ta yangi nomzod bor." and d["agent"]["audio"] is None
    assert seen["handled"][0][0].startswith("panel:") and seen["spoken"] == []    # oddiy matn — ovozsiz
    h = client.get("/api/chat").json()
    assert [m["role"] for m in h["messages"]] == ["user", "agent"] and h["voice_mode"] == "mirror"


def test_voice_question_gets_voice_answer(monkeypatch):
    client, _rec, seen = _setup(monkeypatch)
    r = client.post("/api/chat/voice", content=_wav(), headers={"Content-Type": "audio/wav"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert seen["heard"] == [b"RIFF"]
    assert d["user"]["spoke"] is True and d["user"]["text"] == "bugun nima o'zgardi" and d["user"]["audio"]
    assert d["agent"]["audio"] and seen["spoken"] == ["3 ta yangi nomzod bor."]
    a = client.get(d["agent"]["audio"])
    assert a.status_code == 200 and a.headers["content-type"] == "audio/wav" and a.content[:4] == b"RIFF"
    assert client.get(d["user"]["audio"]).status_code == 200            # o'z ovozini qayta tinglash


def test_text_asking_for_voice_and_never_mode(monkeypatch):
    client, rec, _seen = _setup(monkeypatch, reply=lambda t: AdminReply("Hisobot tayyor.", voice="ovoz" in t))
    assert client.post("/api/chat", json={"text": "hisobotni ovozli ayt"}).json()["agent"]["audio"]
    assert client.post("/api/chat/voice_mode", json={"mode": "never"}).json()["voice_mode"] == "never"
    assert rec.cfg.company.voice.owner == "never"
    r = client.post("/api/chat/voice", content=_wav(), headers={"Content-Type": "audio/wav"}).json()
    assert r["agent"]["audio"] is None                                  # "hech qachon": ovozli savolga ham matn
    assert client.post("/api/chat/voice_mode", json={"mode": "always"}).status_code == 200
    assert client.post("/api/chat", json={"text": "holat"}).json()["agent"]["audio"]


def test_listen_button_and_tts_failure(monkeypatch):
    client, _rec, _seen = _setup(monkeypatch, tts_ok=False, reply=AdminReply("Natija.", voice=True))
    d = client.post("/api/chat", json={"text": "ovozli yubor"}).json()
    assert d["agent"]["audio"] is None and d["agent"]["voice_error"] is True
    r = client.post(f"/api/chat/{d['agent']['id']}/speak", json={})
    assert r.status_code == 400 and r.json()["detail"] == "chat_tts_failed"
    monkeypatch.setattr(media, "synthesize", lambda *a, **k: _ok_tts())
    r = client.post(f"/api/chat/{d['agent']['id']}/speak", json={})
    assert r.status_code == 200 and r.json()["audio"] and r.json()["voice_error"] is False
    assert client.get("/api/chat").json()["messages"][-1]["audio"] == r.json()["audio"]
    assert client.post(f"/api/chat/{d['user']['id']}/speak", json={}).status_code == 404   # faqat agent xabari


async def _ok_tts():
    return b"\x01\x00" * 2400, 24000


def test_voice_upload_validation(monkeypatch):
    client, rec, _seen = _setup(monkeypatch, transcript=None)
    r = client.post("/api/chat/voice", content=_wav(), headers={"Content-Type": "audio/wav"})
    assert r.status_code == 400 and r.json()["detail"] == "chat_stt_failed"
    assert not list(panelchat.audio_dir(rec).iterdir())                 # tushunarsiz ovoz saqlanmaydi
    r = client.post("/api/chat/voice", content=b"x", headers={"Content-Type": "text/plain"})
    assert r.status_code == 400 and r.json()["detail"] == "chat_audio_type"
    big = b"\x00" * (panelchat.MAX_AUDIO_BYTES + 1)
    assert client.post("/api/chat/voice", content=big, headers={"Content-Type": "audio/wav"}).status_code == 413
    assert client.get("/api/chat").json()["messages"] == []


def test_audio_files_are_private_and_clear_removes_all(monkeypatch):
    client, rec, _seen = _setup(monkeypatch)
    d = client.post("/api/chat/voice", content=_wav(), headers={"Content-Type": "audio/wav"}).json()
    name = d["agent"]["audio"].rsplit("/", 1)[1]
    for bad in ("..%2F..%2Frecruiter.db", "x.wav", name.replace(name.split("-")[0], "999", 1)):
        assert client.get(f"/api/chat/audio/{bad}").status_code == 404
    rec.db.kv_set("admin_history:panel:1", [{"role": "user", "content": "x"}])
    assert client.delete("/api/chat").json() == {"ok": True}
    assert client.get("/api/chat").json()["messages"] == []
    assert not list(panelchat.audio_dir(rec).iterdir())
    assert rec.db.kv_get("admin_history:panel:1") == []
    assert client.get(d["agent"]["audio"]).status_code == 404


def test_command_bar_writes_to_chat(monkeypatch):
    client, _rec, _seen = _setup(monkeypatch)
    r = client.post("/api/command", json={"text": "bugun kimlar saralandi?"}).json()
    assert r["text"] == "3 ta yangi nomzod bor." and r["files"] == [] and r["audio"] is None
    assert [m["text"] for m in client.get("/api/chat").json()["messages"]] == ["bugun kimlar saralandi?",
                                                                             "3 ta yangi nomzod bor."]


def test_chat_requires_login():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    client = TestClient(create_app())
    assert client.get("/api/chat").status_code == 401
    assert client.post("/api/chat", json={"text": "x"}).status_code == 401
