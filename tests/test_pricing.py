"""AI xarajati: Gemini narxlari, audio tokenlar, TTS/STT/qo'ng'iroq hisobi va panel xulosasi (tarmoqsiz).

Ishga tushirish:  python -m pytest tests/test_pricing.py -q
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import pricing, settings  # noqa: E402
from recruiter.db import DB  # noqa: E402
from recruiter.gemini import PREFERRED  # noqa: E402
from recruiter.media import TTS_FALLBACKS  # noqa: E402

M = 1_000_000


def test_every_model_the_app_uses_has_a_price():
    used = {settings.DEFAULT_MODEL, settings.DEFAULT_CHAT_MODEL, settings.DEFAULT_STT_MODEL,
            settings.DEFAULT_TTS_MODEL, settings.DEFAULT_LIVE_MODEL, *TTS_FALLBACKS,
            *(m for ms in PREFERRED.values() for m in ms)}
    missing = sorted(m for m in used if pricing.price(m) is None)
    assert not missing, f"narxi yo'q modellar: {missing}"


def test_text_price_and_cache():
    # 3.5 Flash-Lite: $0.30 kirish, $2.50 chiqish; keshdan o'qilgan $0.03
    assert pricing.cost("gemini-3.5-flash-lite", M, M, day="2026-12-15") == pytest.approx(2.80)
    assert pricing.cost("gemini-3.5-flash-lite", M, 0, M // 2, day="2026-12-15") == pytest.approx(0.15 + 0.015)


def test_flash_price_doubles_from_2027():
    assert pricing.cost("gemini-3.8-flash", M, M, day="2026-12-31") == pytest.approx(0.75 + 3.75)
    assert pricing.cost("gemini-3.8-flash", M, M, day="2027-01-01") == pytest.approx(1.50 + 7.50)
    assert pricing.cost("gemini-3.8-flash-tts", 0, M, purpose="tts", day="2027-02-01") == pytest.approx(18.0)


def test_audio_is_priced_as_audio():
    # TTS: chiqish — audio ($9/1M), kirish — matn ($0.50/1M)
    assert pricing.cost("gemini-3.8-flash-tts", 100, 1000, purpose="tts", day="2026-12-15") == \
        pytest.approx((100 * 0.50 + 1000 * 9.0) / M)
    # Ovozli xabarni matnga o'girish: kirish audio
    assert pricing.cost("gemini-3.1-flash-lite", 1000, 10, purpose="stt") == pytest.approx((1000 * 0.5 + 10 * 1.5) / M)
    # Qo'ng'iroq: audio narxi bo'yicha; modallik ma'lum bo'lsa — aralash
    assert pricing.cost("gemini-4-live", 1000, 1000, purpose="call") == pytest.approx((1000 * 3 + 1000 * 12) / M)
    mixed = pricing.cost("gemini-4-live", 1000, 1000, audio_in=600, audio_out=900, purpose="call")
    assert mixed == pytest.approx((400 * 0.75 + 600 * 3 + 100 * 4.5 + 900 * 12) / M)


def test_live_minute_is_about_two_cents():
    # 1 daqiqa: ~1920 token eshitish (32/s) + ~1500 token gapirish (25/s)
    per_min = pricing.cost("gemini-4-live", 1920, 1500, purpose="call")
    assert 0.015 < per_min < 0.03


def test_versioned_and_unknown_models():
    assert pricing.price("models/gemini-3.8-flash-001") == pricing.price("gemini-3.8-flash")
    assert pricing.price("gemini-3.8-flash-lite-tts") != pricing.price("gemini-3.8-flash")
    assert pricing.price("gpt-4o") is None and pricing.cost("gpt-4o", M, M) == 0.0


def test_usage_parts_reads_audio_modality():
    u = pricing.usage_parts({"promptTokenCount": 120, "candidatesTokenCount": 30, "thoughtsTokenCount": 5,
                             "cachedContentTokenCount": 10,
                             "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 100},
                                                     {"modality": "TEXT", "tokenCount": 20}],
                             "candidatesTokensDetails": [{"modality": "AUDIO", "tokenCount": 30}]})
    assert u == {"inp": 120, "out": 35, "cached": 10, "audio_in": 100, "audio_out": 30}
    live = [SimpleNamespace(modality=SimpleNamespace(value="AUDIO"), token_count=7),
            SimpleNamespace(modality="TEXT", token_count=3)]
    assert pricing.live_audio(live) == 7 and pricing.live_audio(None) == 0


def test_summary_month_forecast_kinds_and_minutes(tmp_path):
    db = DB(tmp_path / "a.db")
    db.add_usage("gemini-3.5-flash-lite", "chat", 2 * M, M // 2, 0, 0)
    db.add_usage("gemini-3.8-flash-tts", "tts", 1000, 2 * M // 9, 0, 0, audio_out=2 * M // 9, seconds=30)
    db.add_usage("gemini-4-live", "call", 1920 * 3, 1500 * 3, 0, 0, seconds=180)
    rows = db.usage_since(31)
    today = date.fromisoformat(rows[0]["day"])
    s = pricing.summary(rows, today=today, month_start=today.replace(day=1))
    assert s["by_kind"]["text"] == pytest.approx(0.60 + 1.25)
    assert s["by_kind"]["voice"] == pytest.approx(2.0, abs=0.01)
    assert 0.04 < s["by_kind"]["calls"] < 0.1 and s["call_minutes"] == 3.0
    assert s["today"] == s["month"] == s["last30"] == pytest.approx(sum(s["by_kind"].values()), abs=0.02)
    assert s["forecast"] >= s["month"] and s["checked"] == pricing.CHECKED
    assert "gemini-4-live" in s["estimated"] and "gemini-3.5-flash-lite" in s["estimated"]


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE usage (day TEXT NOT NULL, model TEXT NOT NULL, purpose TEXT NOT NULL, "
                      "calls INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0, "
                      "output_tokens INTEGER NOT NULL DEFAULT 0, cache_read_tokens INTEGER NOT NULL DEFAULT 0, "
                      "cache_write_tokens INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, model, purpose));")
    con.close()
    db = DB(path)
    db.add_usage("gemini-4-live", "call", 10, 10, 0, 0, audio_in=5, seconds=60)
    db.add_usage("gemini-4-live", "call", 10, 10, 0, 0, audio_in=5, seconds=60)
    r = db.usage_since(1)[0]
    assert r["calls"] == 2 and r["audio_in_tokens"] == 10 and r["seconds"] == 120


def test_tts_usage_is_recorded(monkeypatch, tmp_path):
    import asyncio
    import base64

    import httpx

    from recruiter import media
    pcm = b"\x00\x10" * 24000

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/L16;rate=24000",
                                                                      "data": base64.b64encode(pcm).decode()}}]}}],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 25,
                                  "candidatesTokensDetails": [{"modality": "AUDIO", "tokenCount": 25}]}})
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    db = DB(tmp_path / "a.db")
    st = SimpleNamespace(gemini_api_key="TEST", tts_model="gemini-3.8-flash-tts", refresh_gemini_key=lambda: "TEST")
    assert asyncio.run(media.synthesize(st, "Salom", "Kore", db)) is not None
    r = db.usage_since(1)[0]
    assert (r["model"], r["purpose"], r["audio_out_tokens"], r["seconds"]) == ("gemini-3.8-flash-tts", "tts", 25, 1)
