"""3.11.0: Telegram jonli qo'ng'iroqlarida ElevenLabs ovozi — Gemini Live tinglaydi va javob beradi, ovoz ElevenLabs'dan.
ElevenLabs ishlamasa — qo'ng'iroq Gemini ovozida davom etadi va rahbarga xabar boradi."""
import asyncio
from pathlib import Path

import httpx
import numpy as np
import pytest

from recruiter import voicecall
from recruiter.phone.eleven import ElevenClient, PhoneError
from recruiter.voicecall import ElevenSpeaker
from test_voicecall import CHAT, ON, ChatUpdate, Harness, accept, model_msg, tone, until

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
ELEVEN = {**ON, "live_voice": "eleven"}


@pytest.fixture(autouse=True)
def _reset_deps(monkeypatch):
    monkeypatch.setattr(voicecall, "_DEPS", None)
    monkeypatch.setattr(voicecall, "_DEPS_ERROR", None)


def values(frames):
    return {int(v) for f in frames for v in set(np.frombuffer(f, "<i2").tolist())}


def eleven_harness(*, fail=False, voice="v0ice1", slow=0.0):
    h = Harness(conf=ELEVEN)
    h.spoken, h.notes = [], []

    async def stream(vid, text):
        h.spoken.append((vid, text))
        if fail:
            raise PhoneError("no_permission", "Text to Speech — Access")
        for _ in range(3):
            if slow:
                await asyncio.sleep(slow)
            yield tone(0.05, 24000, 2000)

    async def pick_voice():
        return voice

    async def notify(text):
        h.notes.append(text)

    h.mgr.speaker_factory = lambda rec, s: ElevenSpeaker(s, stream, pick_voice, notify)
    return h


async def hang_up(h, task):
    await h.mgr.on_update(None, ChatUpdate(CHAT, ChatUpdate.Status.DISCARDED_CALL))
    return await asyncio.wait_for(task, 2)


def test_call_speaks_with_eleven_voice_and_keeps_transcript():
    async def main():
        h = eleven_harness()
        task, s, live = await accept(h)
        assert s.tts is not None
        live.q.put_nowait(model_msg(tone(0.3, 24000, 1000), heard="Salom", said="Assalomu alaykum! "))
        live.q.put_nowait(model_msg(said="Qanday yordam bera olaman?", turn_complete=True))
        await until(lambda: len(h.spoken) == 2 and len(h.loud_frames()) >= 10)
        assert [t for _, t in h.spoken] == ["Assalomu alaykum!", "Qanday yordam bera olaman?"]
        assert all(v == "v0ice1" for v, _ in h.spoken)
        assert values(h.loud_frames()) == {2000}          # Gemini ovozi (1000) eshittirilmaydi
        assert await hang_up(h, task) == "done"
        rows = [(m["role"], m["text"]) for m in h.messages()]
        assert ("agent", "Assalomu alaykum! Qanday yordam bera olaman?") in rows
        assert ("candidate", "Salom") in rows
        assert h.notes == []
    asyncio.run(main())


def test_barge_in_drops_unsaid_sentences():
    async def main():
        h = eleven_harness(slow=0.05)
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(tone(0.1, 24000), said="Birinchi gap. Ikkinchi gap. Uchinchi gap. "))
        await until(lambda: h.spoken)
        live.q.put_nowait(model_msg(interrupted=True, turn_complete=True))
        await until(lambda: not s.tts.pending() and not s.out)
        await asyncio.sleep(0.2)
        assert [t for _, t in h.spoken] == ["Birinchi gap."]   # qolgan gaplar aytilmaydi
        await hang_up(h, task)
    asyncio.run(main())


def test_eleven_failure_falls_back_to_gemini_voice_and_notifies():
    async def main():
        h = eleven_harness(fail=True)
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(tone(0.2, 24000, 1000), said="Assalomu alaykum! ", turn_complete=True))
        await until(lambda: s.tts.failed and len(h.loud_frames()) >= 5)
        assert values(h.loud_frames()) == {1000}          # shu navbat Gemini ovozida eshittirildi
        assert len(h.notes) == 1 and "ElevenLabs" in h.notes[0] and "Text to Speech" in h.notes[0]
        n = len(h.loud_frames())
        live.q.put_nowait(model_msg(tone(0.1, 24000, 1000), said="Yana savol bormi? ", turn_complete=True))
        await until(lambda: len(h.loud_frames()) >= n + 5)  # keyingi navbatlar ham Gemini ovozida
        assert len(h.spoken) == 1 and len(h.notes) == 1
        await hang_up(h, task)
    asyncio.run(main())


def test_no_voice_found_falls_back_to_gemini():
    async def main():
        h = eleven_harness(voice="")
        task, s, live = await accept(h)
        await until(lambda: s.tts.failed)
        live.q.put_nowait(model_msg(tone(0.1, 24000, 1000), said="Salom! ", turn_complete=True))
        await until(lambda: h.loud_frames())
        assert values(h.loud_frames()) == {1000} and h.spoken == []
        await hang_up(h, task)
    asyncio.run(main())


def test_gemini_voice_is_default():
    async def main():
        h = Harness()
        h.mgr.speaker_factory = lambda rec, s: pytest.fail("ElevenLabs tanlanmagan")
        task, s, live = await accept(h)
        assert s.tts is None
        await hang_up(h, task)
    asyncio.run(main())


def test_default_factory_without_key_uses_gemini():
    async def main():
        h = Harness(conf=ELEVEN)                              # haqiqiy fabrika, ElevenLabs kaliti yo'q
        task, s, live = await accept(h)
        assert s.tts is None
        await hang_up(h, task)
    asyncio.run(main())


def test_sentence_splitting():
    s = ElevenSpeaker.__new__(ElevenSpeaker)
    s.buf, s.q, s.gen, s.spoken, s.busy, s.failed = "", asyncio.Queue(), 0, 1, False, False
    s.on_text("Salom, Ali! Bugun ")
    s.on_text("ishga kela olasizmi? Rahmat")
    assert [s.q.get_nowait()[1] for _ in range(s.q.qsize())] == ["Salom, Ali!", "Bugun ishga kela olasizmi?"]
    s.on_turn_complete()
    assert s.q.get_nowait()[1] == "Rahmat" and s.buf == ""
    s.on_text("so'z " * 60)                                  # nuqtasiz uzun matn ham bo'linadi
    assert s.q.qsize() >= 1 and all(len(x[1]) <= 180 for x in list(s.q._queue))


def test_tts_stream_yields_chunks_and_maps_permission():
    def handler(req):
        if "bad" in str(req.url):
            return httpx.Response(401, json={"detail": {"status": "missing_permissions",
                                                        "message": "missing the permission text_to_speech"}})
        assert req.url.path == "/v1/text-to-speech/v1/stream" and req.url.params["output_format"] == "pcm_24000"
        return httpx.Response(200, content=b"\x01\x00" * 100)

    cli = ElevenClient("sk_" + "a" * 40, transport=httpx.MockTransport(handler))

    async def collect(vid):
        return b"".join([c async for c in cli.tts_stream(vid, "Salom")])

    assert asyncio.run(collect("v1")) == b"\x01\x00" * 100
    with pytest.raises(PhoneError) as e:
        asyncio.run(collect("bad"))
    assert e.value.code == "no_permission" and e.value.detail == "Text to Speech — Access"


def test_settings_and_panel():
    from recruiter.settings import live_settings
    assert live_settings("yoq-bunday-agent")["live_voice"] == "auto"     # 3.12.1: standart — avtomatik
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert 'id="lv-voice"' in js and 'live_voice: $("#lv-voice", box).value' in js and "live.voice_no_key" in js
    for k in ("live.voice", "live.voice_hint", "live.voice_gemini", "live.voice_eleven", "live.voice_note",
              "live.voice_no_key"):
        assert i18n.count(f'"{k}":') == 3, k
