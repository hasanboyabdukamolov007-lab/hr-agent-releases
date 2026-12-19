"""3.12.0: talaffuz ro'yxati — ovozda «Alcana» «Alkana» deb aytiladi, yozma xabarlar o'zgarmaydi; Gemini TTS ga til kodi."""
import asyncio
import os
import tempfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from recruiter import media, pronounce
from recruiter.billing import license as lic
from recruiter.billing import limits

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
ITEMS = [{"w": "Alcana", "s": "Alkana"}]


def test_apply_whole_words_any_case():
    assert pronounce.apply("Alcana Print. ALCANA! alcanaprint", ITEMS) == "Alkana Print. Alkana! alcanaprint"
    assert pronounce.apply("Salom", []) == "Salom"


def test_clean_drops_bad_rows():
    got = pronounce.clean([{"w": " Alcana ", "s": "Alkana"}, {"w": "alcana", "s": "x"}, {"w": "a", "s": "a"},
                           {"w": "", "s": "b"}, "x", {"w": "Wix", "s": "Viks"}])
    assert got == [{"w": "Alcana", "s": "Alkana"}, {"w": "Wix", "s": "Viks"}]


def test_suggest_from_names():
    assert pronounce.suggest(["Alcana Print", "Malika", ""], []) == [{"w": "Alcana", "s": "Alkana"}]
    assert pronounce.suggest(["Alcana"], ITEMS) == []
    assert pronounce.guess("Rocket") == "Roket" and pronounce.guess("Chorsu") == "Chorsu"


def test_hint_for_live_prompt():
    assert pronounce.hint([]) == ""
    assert "«Alcana» — «Alkana»" in pronounce.hint(ITEMS)


def test_tts_language():
    assert media.tts_language("Assalomu alaykum, Alcana kompaniyasi") == "uz-UZ"
    assert media.tts_language("Ассалому алайкум, қандай ёрдам") == "uz-UZ"
    assert media.tts_language("Здравствуйте") == "ru-RU"
    assert media.tts_language("Hello there") == ""


class _Settings:
    workspace = "talaffuz-test"
    gemini_api_key = "k" * 30
    tts_model = "tts-a"

    def refresh_gemini_key(self):
        return self.gemini_api_key


def test_synthesize_sends_spoken_form_and_language(monkeypatch):
    sent = []

    def handler(req):
        import json
        body = json.loads(req.content)
        sent.append(body)
        if "languageCode" in body["generationConfig"]["speechConfig"]:
            return httpx.Response(400, json={"error": {"message": "language not supported"}})
        import base64
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "audio/L16;rate=24000", "data": base64.b64encode(b"\x00\x01" * 2400).decode()}}]}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(media, "TTS_FALLBACKS", [])
    monkeypatch.setattr(media, "_tts_no_lang", set())
    monkeypatch.setattr(media, "over_budget", lambda *a, **k: False)
    monkeypatch.setattr(media, "_record", lambda *a, **k: None)
    monkeypatch.setattr(pronounce, "items", lambda ws: ITEMS if ws == "talaffuz-test" else [])
    monkeypatch.setattr(media.httpx if hasattr(media, "httpx") else httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    res = asyncio.run(media.synthesize(_Settings(), "Assalomu alaykum! Men Alcana kompaniyasidanman."))
    assert res is not None
    assert sent[0]["contents"][0]["parts"][0]["text"] == "Assalomu alaykum! Men Alkana kompaniyasidanman."
    assert sent[0]["generationConfig"]["speechConfig"]["languageCode"] == "uz-UZ"
    assert "languageCode" not in sent[1]["generationConfig"]["speechConfig"]    # rad etsa — usiz qayta
    assert media._tts_no_lang == {"tts-a"}


@pytest.fixture()
def client(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.web.app import create_app
    c = TestClient(create_app(), base_url="https://panel.test")
    r = c.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                          "company": "Alcana Print", "template": "gift-master"})
    assert r.status_code == 200, r.text
    yield c
    limits.invalidate()


def test_api_list_is_empty_with_suggestion_and_saves(client):
    d = client.get("/api/settings/pronounce").json()
    assert d["items"] == [] and {"w": "Alcana", "s": "Alkana"} in d["suggest"]
    r = client.post("/api/settings/pronounce", json={"items": [{"w": "Alcana", "s": "Alkana"}, {"w": "", "s": "x"}]})
    assert r.status_code == 200 and r.json()["items"] == ITEMS and r.json()["suggest"] == []
    ws = client.get("/api/me").json()["user"]["workspace"]
    assert pronounce.items(ws) == ITEMS
    assert client.post("/api/settings/pronounce", json={"items": []}).json()["items"] == []


def test_live_prompt_gets_hint(monkeypatch):
    from recruiter import voicecall
    monkeypatch.setattr(pronounce, "items", lambda ws: ITEMS)
    from test_voicecall import make_rec
    rec = make_rec()
    cfg = voicecall.live_config(rec, {"id": None}, 5)
    assert "«Alcana» — «Alkana»" in cfg["system_instruction"]


def test_panel_and_i18n():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert "async function setPronounce(box)" in js and 'setPronounce($("#pr-box", el))' in js
    for k in ("pr.title", "pr.sub", "pr.written", "pr.said", "pr.add", "pr.suggest", "pr.empty"):
        assert i18n.count(f'"{k}":') == 3, k
