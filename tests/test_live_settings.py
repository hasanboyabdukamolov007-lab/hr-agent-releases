"""Jonli qo'ng'iroq sozlamalari (panel API): GET/POST /api/settings/live.

Ishga tushirish:  python -m pytest tests/test_live_settings.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from recruiter.settings import DEFAULT_LIVE_MAX_MINUTES, DEFAULT_LIVE_MODEL, get_store, live_settings  # noqa: E402


def fresh_client() -> TestClient:
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    client = TestClient(create_app())
    r = client.post("/api/auth/register", json={"name": "Admin", "username": "admin", "password": "parol123",
                                                "company": "ALCANA", "template": "", "lang": "uz"})
    assert r.status_code == 200, r.text
    return client


def test_defaults_and_availability_fields():
    c = fresh_client()
    d = c.get("/api/settings/live").json()
    assert d["live_calls"] is False
    assert d["live_model"] == DEFAULT_LIVE_MODEL
    assert d["live_max_minutes"] == DEFAULT_LIVE_MAX_MINUTES
    assert d["live_silence_ms"] == 700            # 3.13.0: 1000 → 700 (tezroq javob)
    assert isinstance(d["available"], bool)
    assert isinstance(d["reason"], str)
    assert d["available"] or d["reason"]   # yo'q bo'lsa — sababi ko'rsatiladi


def test_round_trip_and_store_values():
    c = fresh_client()
    ws = c.get("/api/me").json()["user"]["workspace"]
    r = c.post("/api/settings/live", json={"live_calls": True, "live_model": "gemini-live-x", "live_max_minutes": 25})
    assert r.status_code == 200, r.text
    assert r.json()["restarted"] is True
    d = c.get("/api/settings/live").json()
    assert (d["live_calls"], d["live_model"], d["live_max_minutes"]) == (True, "gemini-live-x", 25)
    assert get_store().get(ws, "live_calls", inherit=False) is True
    assert live_settings(ws)["live_model"] == "gemini-live-x"
    # o'chirish — omborda None (kalit o'chadi); faqat bitta maydon yuborilsa qolganlari saqlanadi
    r = c.post("/api/settings/live", json={"live_calls": False})
    assert r.status_code == 200 and r.json()["restarted"] is True
    assert get_store().get(ws, "live_calls", inherit=False) is None
    d = c.get("/api/settings/live").json()
    assert (d["live_calls"], d["live_model"], d["live_max_minutes"]) == (False, "gemini-live-x", 25)
    # o'zgarmagan yoqish holati — qayta ulanish shart emas
    assert c.post("/api/settings/live", json={"live_max_minutes": 5}).json()["restarted"] is False


def test_validation_400():
    c = fresh_client()
    for body in ({"live_max_minutes": 0}, {"live_max_minutes": 61}, {"live_model": "   "}):
        r = c.post("/api/settings/live", json=body)
        assert r.status_code == 400, (body, r.text)
        assert r.json()["detail"]
    d = c.get("/api/settings/live").json()
    assert d["live_max_minutes"] == DEFAULT_LIVE_MAX_MINUTES and d["live_model"] == DEFAULT_LIVE_MODEL


def test_requires_login():
    c = fresh_client()
    c.post("/api/auth/logout", json={})
    assert c.get("/api/settings/live").status_code == 401
    assert c.post("/api/settings/live", json={"live_calls": True}).status_code == 401


def test_silence_ms_round_trip_and_validation():
    c = fresh_client()
    ws = c.get("/api/me").json()["user"]["workspace"]
    r = c.post("/api/settings/live", json={"live_silence_ms": 1500})
    assert r.status_code == 200 and r.json()["live_silence_ms"] == 1500
    assert c.get("/api/settings/live").json()["live_silence_ms"] == 1500
    assert live_settings(ws)["live_silence_ms"] == 1500
    for bad in (499, 5001, 0):
        r = c.post("/api/settings/live", json={"live_silence_ms": bad})
        assert r.status_code == 400 and r.json()["detail"], (bad, r.text)
    assert c.get("/api/settings/live").json()["live_silence_ms"] == 1500
    get_store().set(ws, "live_silence_ms", 99999)      # ombordagi noto'g'ri qiymat chegaraga keltiriladi
    assert live_settings(ws)["live_silence_ms"] == 5000


def test_old_default_silence_moves_to_faster_default_once():
    c = fresh_client()
    ws = c.get("/api/me").json()["user"]["workspace"]
    get_store().set(ws, "live_silence_ms", 2000)          # 2.2.x panelida saqlangan eski standart
    get_store().set(ws, "live_silence_v230", None)        # yangilanishdan oldingi holat: belgi yo'q
    get_store().set(ws, "live_silence_v3130", None)
    assert live_settings(ws)["live_silence_ms"] == 700     # 2000 → 1000 → (3.13.0) 700
    assert get_store().get(ws, "live_silence_ms", inherit=False) == 700
    # keyin foydalanuvchi o'zi 2000 ni tanlasa — o'zgartirilmaydi
    assert c.post("/api/settings/live", json={"live_silence_ms": 2000}).status_code == 200
    assert live_settings(ws)["live_silence_ms"] == 2000


def test_custom_silence_is_kept():
    c = fresh_client()
    ws = c.get("/api/me").json()["user"]["workspace"]
    get_store().set(ws, "live_silence_ms", 1500)
    assert live_settings(ws)["live_silence_ms"] == 1500
