"""3.12.1: Telegram qo'ng'irog'idagi ovoz standart bo'yicha «Barcha ovozli javoblar ElevenLabs ovozida» tugmasiga qaraydi;
ElevenLabs ishlamasa sababi panelda ko'rinadi."""
import asyncio
from pathlib import Path

import pytest

from recruiter import voicecall
from recruiter.phone.book import PhoneBook
from recruiter.settings import get_store
from recruiter.voicecall import VOICE_ERROR_KEY, ElevenSpeaker, voice_error
from test_voicecall import ON, Harness

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
KEY = "sk_" + "b" * 40


@pytest.fixture(autouse=True)
def _reset_deps(monkeypatch):
    monkeypatch.setattr(voicecall, "_DEPS", None)
    monkeypatch.setattr(voicecall, "_DEPS_ERROR", None)


def harness(mode=None, key=True, eleven_all=True):
    conf = dict(ON) if mode is None else {**ON, "live_voice": mode}
    h = Harness(conf=conf)
    book = PhoneBook(h.rec.db, h.rec.settings.workspace_dir)
    if key:
        book.set_secret(api_key=KEY)
    book.save_settings({"eleven_voice": eleven_all})
    made = []

    async def stream(vid, text):
        yield b"\x00\x00" * 10

    async def voice():
        return "v1"

    def factory(rec, s):
        made.append(s)
        return ElevenSpeaker(s, stream, voice)

    h.mgr.speaker_factory = factory
    return h, conf, made


@pytest.mark.parametrize("mode,key,eleven_all,want", [
    (None, True, True, True),          # avtomatik: kalit bor va tugma yoqilgan — ElevenLabs
    ("auto", True, False, False),      # tugma o'chiq — Gemini
    ("auto", False, True, False),      # kalit yo'q — Gemini
    ("gemini", True, True, False),     # aniq Gemini tanlangan
    ("eleven", True, False, True),     # aniq ElevenLabs tanlangan
])
def test_call_voice_follows_setting(mode, key, eleven_all, want):
    h, conf, made = harness(mode, key, eleven_all)
    assert h.mgr.eleven_wanted(conf) is want
    s = voicecall.CallSession(h.mgr, 1, {"id": None}, "m", 5)
    h.mgr.attach_speaker(s, conf)
    assert (s.tts is not None) is want and bool(made) is want


def test_missing_key_with_eleven_records_error():
    h, conf, _ = harness("eleven", key=False)
    h.mgr.speaker_factory = voicecall.default_speaker_factory
    s = voicecall.CallSession(h.mgr, 1, {"id": None}, "m", 5)
    h.mgr.attach_speaker(s, conf)
    assert s.tts is None
    err = get_store().get(h.rec.settings.workspace, VOICE_ERROR_KEY, None, inherit=False)
    assert err["error"] == "no_key" and err["at"]
    voice_error(h.rec, "")
    assert not get_store().get(h.rec.settings.workspace, VOICE_ERROR_KEY, None, inherit=False)


def test_speaker_clears_error_after_first_sentence():
    async def main():
        h, conf, _ = harness("eleven")
        s = voicecall.CallSession(h.mgr, 1, {"id": None}, "m", 5)
        h.mgr.attach_speaker(s, conf)
        hits = []
        s.tts.on_ok = lambda: hits.append(1)
        task = asyncio.create_task(s.tts.run())
        s.tts.on_text("Salom! ")
        for _ in range(100):
            if hits:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        assert hits == [1]
    asyncio.run(main())


def test_panel_shows_mode_and_error():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert '<option value="auto"' in js and "live.voice_now_eleven" in js and "L.voice_error" in js
    for k in ("live.voice_auto", "live.voice_now_eleven", "live.voice_now_gemini", "live.voice_err"):
        assert i18n.count(f'"{k}":') == 3, k
    assert "qoʻngʻiroqlari, panel" in i18n
