"""Gemini kalit tekshiruvi: maydondagi kalit, models.list, Google xatolarining turlari (soxta server bilan).

Ishga tushirish:  python -m pytest tests/test_keycheck.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from recruiter import gemini  # noqa: E402
from test_panel import fresh_client  # noqa: E402

GOOD = "AIza" + "G" * 35
MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash-tts", "gemini-3.1-flash-lite",
          "text-embedding-004"]


def google(status: int = 200, error: dict | None = None, models=MODELS, ping_status: int = 200, seen: list | None = None):
    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((req.method, req.url.path, req.headers.get("x-goog-api-key")))
        if req.method == "GET":
            if status != 200:
                return httpx.Response(status, json={"error": error or {}})
            return httpx.Response(200, json={"models": [{"name": f"models/{m}"} for m in models]})
        if ping_status != 200:
            return httpx.Response(ping_status, json={"error": error or {}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
    return httpx.MockTransport(handler)


def run(coro):
    return asyncio.run(coro)


def test_ok_and_models_checked():
    seen: list = []
    r = run(gemini.check_key(GOOD, {"model": "gemini-3.8-flash", "chat_model": "gemini-3.5-flash-lite"},
                             transport=google(seen=seen)))
    assert r["ok"] and r["code"] == "ok" and r["check"]["model"]["ok"] and r["check"]["chat_model"]["ok"]
    assert seen[0][0] == "GET" and seen[0][1].endswith("/v1beta/models") and seen[0][2] == GOOD
    assert seen[1][0] == "POST" and "gemini-3.5-flash-lite:generateContent" in seen[1][1]
    assert "text-embedding-004" not in r["models"]


def test_missing_model_gets_suggestion():
    r = run(gemini.check_key(GOOD, {"chat_model": "gemini-3.5-flash-lite", "tts_model": "gemini-9-tts"},
                             transport=google(models=["gemini-3.1-flash-lite", "gemini-3.8-flash-lite-tts"])))
    assert r["ok"]                                    # kalit ishlaydi — ping o'tkazilmaydi, chunki model yo'q
    assert r["check"]["chat_model"] == {"model": "gemini-3.5-flash-lite", "ok": False, "suggest": "gemini-3.1-flash-lite"}
    assert r["check"]["tts_model"]["suggest"] == "gemini-3.8-flash-lite-tts"


def test_invalid_key():
    err = {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT",
           "details": [{"reason": "API_KEY_INVALID"}]}
    r = run(gemini.check_key(GOOD, {}, transport=google(400, err)))
    assert not r["ok"] and r["code"] == "invalid_key" and "API key not valid" in r["detail"]


def test_region_permission_quota_server():
    region = {"message": "User location is not supported for the API use.", "status": "FAILED_PRECONDITION"}
    assert run(gemini.check_key(GOOD, {}, transport=google(400, region)))["code"] == "region"
    perm = {"message": "Generative Language API has not been used in project 1 before or it is disabled.",
            "status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}
    assert run(gemini.check_key(GOOD, {}, transport=google(403, perm)))["code"] == "permission"
    quota = {"message": "Resource has been exhausted (e.g. check quota).", "status": "RESOURCE_EXHAUSTED"}
    assert run(gemini.check_key(GOOD, {}, transport=google(429, quota)))["code"] == "quota"
    assert run(gemini.check_key(GOOD, {}, transport=google(503, {"message": "busy"})))["code"] == "server"


def test_ping_failure_is_reported_even_if_list_works():
    quota = {"message": "You exceeded your current quota", "status": "RESOURCE_EXHAUSTED"}
    r = run(gemini.check_key(GOOD, {"chat_model": "gemini-3.5-flash-lite"}, transport=google(error=quota, ping_status=429)))
    assert not r["ok"] and r["code"] == "quota" and r["ping_model"] == "gemini-3.5-flash-lite"


def test_network_ssl_proxy_timeout():
    def raiser(exc):
        def h(req):
            raise exc
        return httpx.MockTransport(h)
    assert run(gemini.check_key(GOOD, {}, transport=raiser(httpx.ConnectError("Name or service not known"))))["code"] == "network"
    ssl = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
    assert run(gemini.check_key(GOOD, {}, transport=raiser(ssl)))["code"] == "ssl"
    assert run(gemini.check_key(GOOD, {}, transport=raiser(httpx.ProxyError("407 Proxy Authentication"))))["code"] == "proxy"
    assert run(gemini.check_key(GOOD, {}, transport=raiser(httpx.ReadTimeout("timed out"))))["code"] == "timeout"


def test_no_key():
    assert run(gemini.check_key("  ", {}))["code"] == "no_key"


def test_panel_tests_typed_key_before_saving_and_saved_key_after():
    client, app = fresh_client()
    seen: list = []
    app.state.gemini_transport = google(seen=seen)
    r = client.post("/api/settings/ai/test", json={}).json()
    assert r["code"] == "no_key" and r["source"] == "none"
    r = client.post("/api/settings/ai/test", json={"api_key": GOOD}).json()        # hali saqlanmagan
    assert r["ok"] and r["source"] == "typed" and seen[0][2] == GOOD
    assert client.get("/api/settings").json()["ai"]["has_key"] is False           # tekshiruv saqlamaydi
    dotted = "AQ.Ab8RN6" + "k" * 30                                                 # yangi formatdagi kalit ham qabul qilinadi
    assert client.post("/api/settings/ai", json={"api_key": dotted}).status_code == 200
    seen.clear()
    r = client.post("/api/settings/ai/test", json={}).json()
    assert r["ok"] and r["source"] == "saved" and seen[0][2] == dotted
    assert client.get("/api/settings/models").json()["tts"] == ["gemini-3.8-flash-tts"]


def test_saved_key_survives_restart():
    import os
    client, _ = fresh_client()
    data = os.environ["HR_AGENT_DATA"]
    assert client.post("/api/settings/ai", json={"api_key": GOOD}).status_code == 200
    from recruiter.web.app import create_app
    from fastapi.testclient import TestClient
    os.environ["HR_AGENT_DATA"] = data
    c2 = TestClient(create_app())
    assert c2.post("/api/auth/login", json={"username": "admin", "password": "parol123"}).status_code == 200
    assert c2.get("/api/settings").json()["ai"]["has_key"] is True


def test_assets_are_versioned_and_revalidated(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path))
    monkeypatch.setenv("HR_AGENT_AUTOSTART", "0")
    from fastapi.testclient import TestClient
    from recruiter.web.app import create_app
    with TestClient(create_app()) as c:
        html = c.get("/").text
        assert "/static/app.js?v=" in html and "/static/app.css?v=" in html
        r = c.get("/static/app.js")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
