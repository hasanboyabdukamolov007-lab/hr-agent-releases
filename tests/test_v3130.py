"""3.13.0: agent tezroq va tabiiyroq gapiradi — ElevenLabs kalitisiz ham (Gemini ovozida).

- «Gapirish tezligi» (Sekin / Odatiy / Tez, standart Tez): Gemini ovozi tembri o'zgarmasdan tezlatiladi (WSOLA),
  ElevenLabs'da API'ning voice_settings.speed parametri ishlatiladi;
- ovozli javoblarda uzun jimliklar qisqartiriladi;
- Telegram qo'ng'irog'ida javobdan oldingi pauza 1000 → 700 ms, ulanganda kutish 2.0 → 1.2 s,
  promptdagi yozishma qisqartirildi, ElevenLabs ovozida har navbatning birinchi gapi tezroq boshlanadi.

Ishga tushirish:  python -m pytest tests/test_v3130.py
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from recruiter import __version__, media, tempo, voicecall  # noqa: E402
from recruiter.config import Voice  # noqa: E402
from recruiter.phone.eleven import ElevenClient  # noqa: E402
from recruiter.voicecall import ElevenSpeaker  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RATE = 24000


def sine(seconds: float, freq: float = 220.0, amp: int = 8000) -> bytes:
    t = np.arange(int(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype("<i2").tobytes()


def secs(pcm: bytes, rate: int = RATE) -> float:
    return len(pcm) / 2 / rate


def pitch(pcm: bytes) -> float:
    a = np.frombuffer(pcm, "<i2").astype(float)
    return ((a[:-1] < 0) & (a[1:] >= 0)).sum() / secs(pcm)


# ------------------------------------------------------------------ tezlatgich (recruiter/tempo.py)
@pytest.mark.parametrize("speed", [0.9, 1.15])
def test_stretch_changes_length_not_pitch(speed):
    x = sine(3.0)
    y = tempo.stretch(x, RATE, speed)
    assert abs(secs(y) - 3.0 / speed) < 0.05
    assert abs(pitch(y) - 220) < 3              # ovoz balandligi (tembri) o'zgarmaydi — "chipmunk" emas


def test_normal_speed_is_untouched():
    x = sine(1.0)
    assert tempo.stretch(x, RATE, 1.0) == x
    t = tempo.Tempo(RATE, 1.0)
    assert not t.active and t.push(x) == x and t.flush() == b""


def test_streaming_matches_whole_and_handles_odd_chunks():
    x = sine(2.0)
    whole = tempo.stretch(x, RATE, 1.15)
    t = tempo.Tempo(RATE, 1.15)
    out = b"".join(t.push(x[i:i + 1555]) for i in range(0, len(x), 1555)) + t.flush()   # toq baytli bo'laklar
    assert abs(secs(out) - secs(whole)) < 0.01
    assert abs(pitch(out) - 220) < 3


def test_reset_drops_leftover():
    t = tempo.Tempo(RATE, 1.15)
    t.push(sine(0.2))
    t.reset()
    assert t.flush() == b""


def test_shorten_pauses_keeps_speech():
    gap = bytes(2 * RATE)                       # 1 s jimlik
    z = sine(0.5) + gap + sine(0.5)
    y = tempo.shorten_pauses(z, RATE, 300)
    assert abs(secs(y) - 1.3) < 0.02
    assert tempo.shorten_pauses(z, RATE, None) == z
    assert tempo.shorten_pauses(sine(1.0), RATE, 300) == sine(1.0)   # jimlik yo'q — o'zgarmaydi


def test_speed_names_and_defaults():
    assert tempo.SPEEDS == {"slow": 0.9, "normal": 1.0, "fast": 1.15}
    assert tempo.speed_name("FAST") == "fast" and tempo.speed_name("x") == "fast" and tempo.speed_name(None) == "fast"
    assert Voice().speed == "fast"              # rahbar «juda sekin» degani uchun standart — Tez
    assert Voice(**{"replies": "mirror", "voice": "Kore", "owner": "mirror"}).speed == "fast"   # eski sozlama
    assert tempo.speed_of(None) == "fast"
    assert tempo.speed_of(SimpleNamespace(cfg=SimpleNamespace(company=SimpleNamespace(voice=Voice(speed="slow"))))) == "slow"


# ------------------------------------------------------------------ ElevenLabs: voice_settings.speed
def eleven_capture():
    seen = []

    def handler(req: httpx.Request):
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=b"\x00\x00" * 10)
    return ElevenClient("k" * 20, transport=httpx.MockTransport(handler)), seen


def test_eleven_tts_sends_speed_only_when_not_normal():
    client, seen = eleven_capture()

    async def main():
        await client.tts("v1", "salom", speed=1.15)
        await client.tts("v1", "salom")
        await client.tts("v1", "salom", speed=5)
        async for _ in client.tts_stream("v1", "salom", speed=0.9):
            pass
    asyncio.run(main())
    assert seen[0]["voice_settings"] == {"speed": 1.15}
    assert "voice_settings" not in seen[1]
    assert seen[2]["voice_settings"] == {"speed": 1.2}        # ElevenLabs chegarasi 0.7–1.2
    assert seen[3]["voice_settings"] == {"speed": 0.9}


# ------------------------------------------------------------------ Gemini TTS: ovozli javoblar
def gemini_tts(monkeypatch, pcm: bytes):
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        data = base64.b64encode(pcm).decode()
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": data}}]}}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, transport=httpx.MockTransport(handler), **kw))
    settings = SimpleNamespace(gemini_api_key="g" * 20, refresh_gemini_key=lambda: "g" * 20,
                               tts_model="gemini-3.8-flash-tts", workspace=None, daily_budget_usd=0)
    return settings, calls


def test_gemini_voice_reply_is_faster_with_speed(monkeypatch):
    speech = sine(0.5) + bytes(2 * RATE) + sine(0.5)          # 2 s: gap, 1 s jimlik, gap
    settings, calls = gemini_tts(monkeypatch, speech)

    def run(speed):
        pcm, rate = asyncio.run(media.synthesize(settings, "Salom, qalaysiz?", "Kore", None, speed=speed))
        return secs(pcm, rate)
    plain, normal, fast, slow = run(None), run("normal"), run("fast"), run("slow")
    tail = 0.15                                                 # polish_pcm oxiriga qo'shadigan jimlik
    assert abs(plain - (2.0 + tail)) < 0.02                     # tezlik berilmasa (qo'llanma ovozi) — o'zgarmaydi
    assert abs(normal - (1.45 + tail)) < 0.03                   # faqat uzun jimlik 450 ms gacha
    assert abs(fast - (1.3 / 1.15 + tail)) < 0.03               # jimlik 300 ms va 1.15× tez
    assert abs(slow - (2.0 / 0.9 + tail)) < 0.03
    assert fast < normal < plain < slow
    assert len(calls) == 4


# ------------------------------------------------------------------ panel API
def fresh_client():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from fastapi.testclient import TestClient
    from recruiter.web.app import create_app
    client = TestClient(create_app())
    r = client.post("/api/auth/register", json={"name": "Admin", "username": "admin", "password": "parol123",
                                                "company": "ALCANA", "template": "", "lang": "uz"})
    assert r.status_code == 200, r.text
    return client


def test_voice_settings_save_speed_and_preview_uses_it(monkeypatch):
    c = fresh_client()
    assert c.get("/api/settings").json()["voice"]["speed"] == "fast"
    body = {"replies": "mirror", "voice": "Kore", "owner": "mirror"}
    assert c.post("/api/settings/voice", json={**body, "speed": "turbo"}).status_code == 400
    assert c.post("/api/settings/voice", json={**body, "speed": "slow"}).status_code == 200
    assert c.get("/api/settings").json()["voice"]["speed"] == "slow"
    assert c.post("/api/settings/voice", json=body).status_code == 200      # speed yuborilmasa — o'zgarmaydi
    assert c.get("/api/settings").json()["voice"]["speed"] == "slow"

    got = []

    async def fake_synth(settings, text, voice="Kore", db=None, speed=None):
        got.append(speed)
        return b"\x00\x00" * 100, 24000
    monkeypatch.setattr(media, "synthesize", fake_synth)
    assert c.post("/api/voice/preview", json={"voice": "Kore", "speed": "fast"}).status_code == 200
    assert c.post("/api/voice/preview", json={"voice": "Kore"}).status_code == 200
    assert got == ["fast", "slow"]               # tanlangan (saqlanmagan) tezlik, bo'lmasa saqlangani


def test_panel_chat_and_telegram_voice_pass_speed():
    src = (ROOT / "recruiter" / "panelchat.py").read_text(encoding="utf-8")
    assert 'speed=getattr(rec.cfg.company.voice, "speed", None)' in src
    src = (ROOT / "recruiter" / "telegram_agent.py").read_text(encoding="utf-8")
    assert 'speed=getattr(v, "speed", None)' in src


def test_old_call_pause_moves_to_700_once():
    from recruiter.settings import DEFAULT_LIVE_SILENCE_MS, get_store, live_settings
    assert DEFAULT_LIVE_SILENCE_MS == 700
    c = fresh_client()
    ws = c.get("/api/me").json()["user"]["workspace"]
    get_store().set(ws, "live_silence_ms", 1000)             # 3.12.x panelida saqlangan eski standart
    get_store().set(ws, "live_silence_v3130", None)
    assert live_settings(ws)["live_silence_ms"] == 700
    assert c.post("/api/settings/live", json={"live_silence_ms": 1000}).status_code == 200
    assert live_settings(ws)["live_silence_ms"] == 1000       # keyin rahbar o'zi tanlasa — saqlanadi
    get_store().set(ws, "live_silence_ms", 1500)
    assert live_settings(ws)["live_silence_ms"] == 1500


# ------------------------------------------------------------------ Telegram qo'ng'irog'i
def test_call_gemini_voice_is_sped_up():
    from test_voicecall import Harness, accept, model_msg, tone, until

    async def main(speed):
        h = Harness()
        h.rec.cfg.company.voice.speed = speed
        task, s, live = await accept(h)
        assert s.tempo.active is (speed != "normal")
        live.q.put_nowait(model_msg(tone(1.0, RATE, 1000), said="Assalomu alaykum!", turn_complete=True))
        await until(lambda: not s.out and len(h.loud_frames()) > 50 and s._turn_complete, 4)
        await asyncio.sleep(0.05)
        n = len(h.loud_frames())
        s.end("test")
        await asyncio.wait_for(task, 3)
        return n
    normal, fast = asyncio.run(main("normal")), asyncio.run(main("fast"))
    assert 98 <= normal <= 102                       # 1 s = 100 ta 10 ms kadr
    assert abs(fast - 100 / 1.15) <= 4               # ~87 kadr: 1.15× tezroq


def test_call_barge_in_resets_tempo():
    s = voicecall.CallSession(SimpleNamespace(rec=None), 1, {"id": 1}, "m", 5)
    assert s.tempo.active                            # standart — Tez
    s.gemini_audio(sine(0.3))
    s.flush()
    assert not s.out and s.tempo.flush() == b""


def test_slow_speed_overrides_fast_rule_in_prompt():
    from test_voicecall import Harness
    h = Harness()
    cand = h.rec.db.create_candidate("telegram", 781, full_name="Ali", stage="new", source="inbound")
    h.rec.cfg.company.voice.speed = "fast"
    assert voicecall.SLOW_PACE not in voicecall.live_config(h.rec, cand, 5)["system_instruction"]
    h.rec.cfg.company.voice.speed = "slow"
    assert voicecall.SLOW_PACE in voicecall.live_config(h.rec, cand, 5)["system_instruction"]


def test_call_history_is_short():
    hist = [{"role": "user" if i % 2 else "assistant", "content": f"xabar {i} " + "so'z " * 30} for i in range(60)]
    text = voicecall.call_history(hist)
    assert len(text) <= voicecall.CALL_HISTORY_CHARS + 50
    assert "xabar 59" in text and "xabar 40" not in text      # eng yangisi qoladi
    assert voicecall.call_history([{"role": "user", "content": "x" * 9000}])   # bitta uzun xabar ham qisqartiriladi
    assert voicecall.OPENING_WAIT_S <= 1.2


def test_eleven_first_part_of_every_turn_starts_early():
    s = voicecall.CallSession(SimpleNamespace(rec=None), 1, {"id": 1}, "m", 5)

    async def stream(vid, text):
        yield b""

    async def voice():
        return "v"
    sp = ElevenSpeaker(s, stream, voice)
    first = "Yaxshi, Ali aka, rahmat sizga, endi keyingi savol"
    sp.on_text(first)
    assert sp.q.get_nowait()[1].endswith(",")              # 1-navbat: vergulda bo'lindi
    sp.on_text(" bor.")
    sp.on_turn_complete()
    while not sp.q.empty():
        sp.q.get_nowait()
    sp.spoken = 3                                          # avval faqat suhbatning eng birinchi gapida edi
    sp.on_text(first)
    assert sp.q.get_nowait()[1].endswith(",")              # 2-navbat ham tez boshlanadi


def test_speaker_factory_passes_speed():
    src = (ROOT / "recruiter" / "voicecall.py").read_text(encoding="utf-8")
    assert "model, speed=speed)" in src


# ------------------------------------------------------------------ panel, versiya
def test_ui_and_i18n():
    js = (ROOT / "recruiter" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="vsp"' in js and "owner, speed}" in js and 'text: $("#v-text").value, speed}' in js
    i18n = (ROOT / "recruiter" / "web" / "static" / "i18n.js").read_text(encoding="utf-8")
    for k in ("voice.speed", "voice.speed_hint", "voice.sp_slow", "voice.sp_normal", "voice.sp_fast"):
        assert i18n.count(f'"{k}"') == 3, k


def test_version_and_changelog():
    assert tuple(map(int, __version__.split("."))) >= (3, 13, 0)
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert log.index("## 3.13.0") < log.index("## 3.12.1")


def test_tempo_holding_flag():
    t = tempo.Tempo(RATE, 1.15)
    assert not t.holding
    t.push(sine(0.1))
    assert t.holding
    t.flush()
    assert not t.holding
    assert not tempo.Tempo(RATE, 1.0).holding
