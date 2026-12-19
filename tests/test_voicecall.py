"""Jonli qo'ng'iroqlar (recruiter/voicecall.py) — soxta py-tgcalls va soxta Gemini Live bilan, tarmoqsiz.

Ishga tushirish:  python -m pytest tests/test_voicecall.py -q
"""
from __future__ import annotations

import asyncio
import enum
import os
import sys
import tempfile
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_TMP = tempfile.mkdtemp()
os.environ["HR_AGENT_DATA"] = _TMP
os.environ["DATA_DIR"] = _TMP

from telethon.tl.types import User  # noqa: E402

from recruiter import voicecall  # noqa: E402
from recruiter.core import Recruiter  # noqa: E402
from recruiter.settings import create_workspace, load_settings  # noqa: E402
from recruiter.voicecall import (FRAME_BYTES, SILENCE, CallManager, Deps, resample,  # noqa: E402
                                 split_frames)

SLUG = f"vc-test-{uuid.uuid4().hex[:8]}"
CHAT = 501
ON = {"live_calls": True, "live_model": "fake-live", "live_max_minutes": 5}


# ================================================================== fakes
class Device(enum.Enum):
    MICROPHONE = 1
    SPEAKER = 2


class Direction(enum.Enum):
    INCOMING = 1
    OUTGOING = 2


class StreamFrames:
    def __init__(self, chat_id, direction, device, frames):
        self.chat_id, self.direction, self.device, self.frames = chat_id, direction, device, frames


class ChatUpdate:
    class Status(enum.IntFlag):
        INCOMING_CALL = 1
        DISCARDED_CALL = 2
        BUSY_CALL = 4

    def __init__(self, chat_id, status):
        self.chat_id, self.status = chat_id, status


class AudioParameters:
    def __init__(self, rate, channels):
        self.rate, self.channels = rate, channels


class MediaStream:
    def __init__(self, media, params):
        self.media, self.params = media, params


class RecordStream:
    def __init__(self, enabled, params):
        self.enabled, self.params = enabled, params


class ExternalMedia(enum.Enum):
    AUDIO = 1


class NotInCallError(Exception):
    pass


DEPS = Deps(PyTgCalls=None, MediaStream=MediaStream, RecordStream=RecordStream, ExternalMedia=ExternalMedia,
            AudioParameters=AudioParameters, Device=Device, Direction=Direction, ChatUpdate=ChatUpdate,
            StreamFrames=StreamFrames, genai=None, NotInCallError=NotInCallError)


class FakeCall:
    def __init__(self):
        self.played, self.recorded, self.frames, self.left = [], [], [], []

    async def play(self, chat_id, stream):
        self.played.append((chat_id, stream))

    async def record(self, chat_id, stream):
        self.recorded.append((chat_id, stream))

    async def send_frame(self, chat_id, device, frame):
        self.frames.append((chat_id, device, frame))

    async def leave_call(self, chat_id):
        self.left.append(chat_id)


class FakeLive:
    """Gemini Live sessiyasi: receive() navbatdan o'qiydi va turn_complete dan keyin to'xtaydi."""

    def __init__(self):
        self.q: asyncio.Queue = asyncio.Queue()
        self.audio_in: list[dict] = []
        self.client_content: list[dict] = []
        self.tool_responses: list[list[dict]] = []
        self.pending_at_exit: list[str] | None = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        me = asyncio.current_task()
        self.pending_at_exit = [t.get_coro().__qualname__ for t in asyncio.all_tasks()
                                if t is not me and not t.done()
                                and t.get_coro().__qualname__.startswith("CallSession._")]
        return False

    async def send_realtime_input(self, *, audio):
        self.audio_in.append(audio)

    async def send_client_content(self, **kw):
        self.client_content.append(kw)

    async def send_tool_response(self, *, function_responses):
        self.tool_responses.append(function_responses)

    async def receive(self):
        while True:
            m = await self.q.get()
            yield m
            sc = getattr(m, "server_content", None)
            if sc is not None and getattr(sc, "turn_complete", False):
                return


def model_msg(data=None, *, said=None, heard=None, interrupted=False, turn_complete=False, end_call=False,
              usage=None, calls=None):
    """calls: [(name, args), ...] — Gemini funksiya chaqiruvlari (end_call=True dan tashqari)."""
    fcs = [SimpleNamespace(name=n, args=a, id=f"fc{i}") for i, (n, a) in enumerate(calls or [])]
    if end_call:
        fcs.append(SimpleNamespace(name="end_call", args=None, id="fc-end"))
    return SimpleNamespace(
        data=data,
        server_content=SimpleNamespace(
            interrupted=interrupted, turn_complete=turn_complete,
            input_transcription=SimpleNamespace(text=heard) if heard else None,
            output_transcription=SimpleNamespace(text=said) if said else None),
        tool_call=SimpleNamespace(function_calls=fcs) if fcs else None,
        usage_metadata=SimpleNamespace(prompt_token_count=usage[0], response_token_count=usage[1],
                                       cached_content_token_count=usage[2]) if usage else None)


def tone(seconds: float, rate: int, value: int = 1000) -> bytes:
    return np.full(int(seconds * rate), value, dtype="<i2").tobytes()


def tg_user(uid: int = CHAT) -> User:
    return User(id=uid, first_name="Ali", last_name="Valiyev", username=f"nomzod{uid}", bot=False, is_self=False)


def make_rec(owner_ids=(), incoming_calls="all") -> Recruiter:
    create_workspace(SLUG, template="gift-master")
    rec = Recruiter.create(replace(load_settings(SLUG), data_dir=Path(tempfile.mkdtemp()),
                                   tg_owner_ids=list(owner_ids)))
    # Bu testlar qo'ng'iroq mexanikasi uchun: nomzod qo'ng'irog'i har qanday bosqichda ko'tariladi
    # (2.4.0 standarti "after_screening" — alohida test_screening.py da)
    rec.cfg.company.screening.incoming_calls = incoming_calls
    # Audio ko'prigi aniq qiymatlar bilan tekshiriladi: tezlatgich (3.13.0, standart «fast») bu yerda o'chiq;
    # tezlatilgan yo'l — test_v3130.py da
    rec.cfg.company.voice.speed = "normal"
    return rec


class Harness:
    def __init__(self, conf=ON, get_user=None, factory=None, call=None, owner_ids=()):
        self.rec = make_rec(owner_ids)
        self.lives: list[FakeLive] = []
        self.configs: list[dict] = []

        def default_factory(_rec, _model, _config):
            self.configs.append(_config)
            live = FakeLive()
            self.lives.append(live)
            return live

        async def default_get_user(chat_id):
            return tg_user(chat_id)

        self.sent: list[tuple[int, str]] = []

        async def sender(chat_id, text):
            if self.send_error is not None:
                raise self.send_error
            self.sent.append((chat_id, text))

        self.send_error: Exception | None = None
        self.mgr = CallManager(self.rec, None, deps=DEPS, live_factory=factory or default_factory,
                               settings_reader=lambda: dict(conf), get_user=get_user or default_get_user,
                               sender=sender)
        self.call = call or FakeCall()
        self.mgr.call = self.call

    def messages(self, chat_id=CHAT):
        cand = self.rec.db.find_candidate("telegram", chat_id)
        return self.rec.db.get_messages(cand["id"]) if cand else []

    def loud_frames(self):
        return [f for _, _, f in self.call.frames if f != SILENCE]


async def until(cond, timeout=2.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError(f"shart {timeout}s ichida bajarilmadi")
        await asyncio.sleep(0.002)


async def accept(h: Harness):
    """Kiruvchi qo'ng'iroq → run() Live va kadr oqimini boshlaguncha kutadi."""
    task = asyncio.create_task(h.mgr.handle_incoming(CHAT))
    await until(lambda: h.lives and h.call.played and h.call.frames)
    return task, h.mgr.active, h.lives[0]


@pytest.fixture(autouse=True)
def _reset_deps(monkeypatch):
    monkeypatch.setattr(voicecall, "_DEPS", None)
    monkeypatch.setattr(voicecall, "_DEPS_ERROR", None)


# ================================================================== audio
def test_resample_48k_to_16k_is_3_to_1():
    pcm = tone(0.1, 48000)
    out = resample(pcm, 48000, 16000)
    assert len(out) * 3 == len(pcm)
    assert set(np.frombuffer(out, "<i2").tolist()) == {1000}


def test_resample_24k_to_48k_is_1_to_2():
    pcm = tone(0.1, 24000)
    assert len(resample(pcm, 24000, 48000)) == 2 * len(pcm)


def test_resample_round_trip():
    n = np.arange(1600)
    x = (8000 * np.sin(2 * np.pi * 440 * n / 16000)).astype("<i2")
    back = np.frombuffer(resample(resample(x.tobytes(), 16000, 48000), 48000, 16000), "<i2").astype(int)
    assert back.size == x.size
    # sababiy filtrlar: 1/3 namuna kechikish; o'rtacha filtr 440 Hz ni deyarli o'zgartirmaydi (< 0.5%)
    expected = 8000 * np.sin(2 * np.pi * 440 * (n - 1 / 3) / 16000)
    assert np.max(np.abs(back[1:] - expected[1:])) <= 40


def test_resample_downsample_suppresses_aliasing():
    """20 kHz (16 kHz da 8 kHz Naykvistdan yuqori) — filtrsiz 4 kHz ga to'liq aks etardi; o'rtacha uni ~4 marta so'ndiradi."""
    t = np.arange(4800)
    hi = (8000 * np.sin(2 * np.pi * 20000 * t / 48000)).astype("<i2")
    out = np.frombuffer(resample(hi.tobytes(), 48000, 16000), "<i2").astype(float)
    assert out.size == 1600
    assert np.sqrt(np.mean(out ** 2)) < 0.35 * np.sqrt(np.mean(hi.astype(float) ** 2))


def test_resample_upsample_chunks_match_whole_without_repeats():
    x = np.array([0, 100, 200, 300, 400, 500], dtype="<i2")
    whole = np.frombuffer(resample(x.tobytes(), 24000, 48000), "<i2").tolist()
    assert whole == [0, 0, 50, 100, 150, 200, 250, 300, 350, 400, 450, 500]   # oxirgi namuna takrorlanmaydi
    a = resample(x[:3].tobytes(), 24000, 48000)
    b = resample(x[3:].tobytes(), 24000, 48000, prev=int(x[2]))
    assert np.frombuffer(a + b, "<i2").tolist() == whole


def test_split_frames_960_bytes():
    assert FRAME_BYTES == 960
    frames, rest = split_frames(bytes(960 * 2 + 100))
    assert [len(f) for f in frames] == [960, 960] and len(rest) == 100


# ================================================================== qo'ng'iroq
def test_call_bridges_audio_and_saves_transcript():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        assert live.client_content == []      # avval tinglaydi — salomlashish signali darhol yuborilmaydi

        # nomzod → Gemini: 48 kHz 10 ms (960 bayt) → 16 kHz (320 bayt)
        caller = SimpleNamespace(frame=tone(0.01, 48000, 500))
        await h.mgr.on_update(None, StreamFrames(CHAT, Direction.INCOMING, Device.MICROPHONE, [caller]))
        await until(lambda: live.audio_in)
        assert len(live.audio_in[0]["data"]) == 320
        assert live.audio_in[0]["mime_type"] == "audio/pcm;rate=16000"

        # Gemini → nomzod: 24 kHz → 48 kHz kadrlar send_frame orqali
        live.q.put_nowait(model_msg(tone(0.05, 24000), heard="Salom, ish bormi?", said="Assalomu alaykum!",
                                    turn_complete=True))
        await until(lambda: len(h.loud_frames()) >= 5)
        assert all(len(f) == 960 for f in h.loud_frames())
        assert set(np.frombuffer(h.loud_frames()[0], "<i2").tolist()) == {1000}

        await h.mgr.on_update(None, ChatUpdate(CHAT, ChatUpdate.Status.DISCARDED_CALL))
        assert await asyncio.wait_for(task, 2) == "done"
        assert s.reason == "candidate_hangup"
        assert CHAT in h.call.left
        rows = [(m["role"], m["text"], m["kind"]) for m in h.messages()]
        assert ("candidate", "Salom, ish bormi?", "call") in rows
        assert ("agent", "Assalomu alaykum!", "call") in rows
        assert rows[-1][0] == "agent" and rows[-1][1].startswith("[Telefon qo'ng'irog'i yakunlandi")
        assert all(k == "call" for _, _, k in rows)
        assert h.mgr.active is None
    asyncio.run(main())


def test_interrupted_flushes_unplayed_audio():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(tone(2.0, 24000)))
        await until(lambda: h.loud_frames())
        assert len(s.out) > 100
        live.q.put_nowait(model_msg(interrupted=True, turn_complete=True))
        await until(lambda: not s.out, timeout=0.05)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())


def test_tasks_stopped_before_live_session_closes():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        await h.mgr.on_update(None, ChatUpdate(CHAT, ChatUpdate.Status.DISCARDED_CALL))
        assert await asyncio.wait_for(task, 2) == "done"
        assert live.pending_at_exit == []
    asyncio.run(main())


def test_hangup_while_resolving_candidate_is_skipped():
    async def main():
        h = None

        async def get_user(chat_id):
            await h.mgr.on_update(None, ChatUpdate(chat_id, ChatUpdate.Status.DISCARDED_CALL))
            return tg_user(chat_id)

        h = Harness(get_user=get_user)
        assert await asyncio.wait_for(h.mgr.handle_incoming(CHAT), 2) == "skipped"
        assert h.lives == []
        assert h.messages() == []
        assert h.call.played == []
        assert h.mgr.active is None
    asyncio.run(main())


def test_second_call_while_busy_is_rejected():
    async def main():
        h = Harness()
        h.mgr.active = object()
        assert await h.mgr.handle_incoming(777) == "busy"
        assert h.call.left == [777]
        assert h.lives == []
    asyncio.run(main())


def test_disabled_does_not_answer():
    async def main():
        h = Harness(conf={**ON, "live_calls": False})
        assert await h.mgr.handle_incoming(CHAT) == "disabled"
        assert h.call.played == [] and h.lives == []
    asyncio.run(main())


def test_load_deps_missing_pytgcalls_returns_none(monkeypatch):
    monkeypatch.setitem(sys.modules, "pytgcalls", None)   # import → ImportError
    assert voicecall.load_deps() is None
    assert voicecall.available() is False
    assert voicecall._DEPS_ERROR


# ================================================================== to'xtatish, xatolar, tugatish
def test_manager_stop_ends_active_call_and_saves_transcript():
    async def main():
        h = Harness()
        await h.mgr.on_update(None, ChatUpdate(CHAT, ChatUpdate.Status.INCOMING_CALL))
        await until(lambda: h.lives and h.call.frames)
        s, live = h.mgr.active, h.lives[0]
        tasks = list(h.mgr._tasks)
        assert tasks
        live.q.put_nowait(model_msg(heard="Ish haqi qancha?", said="Yaxshi savol.", turn_complete=True))
        await until(lambda: len(s.turns) == 2)
        await asyncio.wait_for(h.mgr.stop(), 5)
        assert all(t.done() for t in tasks)
        assert CHAT in h.call.left
        assert s.reason == "agent_stopped"
        rows = [(m["role"], m["text"]) for m in h.messages()]
        assert ("candidate", "Ish haqi qancha?") in rows and ("agent", "Yaxshi savol.") in rows
        assert rows[-1][1].startswith("[Telefon qo'ng'irog'i yakunlandi")
        assert h.mgr.active is None
    asyncio.run(main())


def test_telegram_agent_stop_closes_calls_before_disconnect():
    from recruiter.telegram_agent import TelegramAgent
    order = []

    class Calls:
        async def stop(self):
            order.append("calls")

    class Client:
        async def disconnect(self):
            order.append("telethon")

    tg = TelegramAgent.__new__(TelegramAgent)
    tg.calls, tg.client = Calls(), Client()
    asyncio.run(tg.stop())
    assert order == ["calls", "telethon"]


def test_failed_call_saves_no_messages():
    def broken_factory(_rec, _model, _config):
        raise RuntimeError("Gemini API kaliti yo'q")

    async def main():
        h = Harness(factory=broken_factory)
        assert await asyncio.wait_for(h.mgr.handle_incoming(CHAT), 2) == "done"
        assert h.mgr.active is None
        assert CHAT in h.call.left
        assert h.messages() == []      # javobsiz matnli xabar "yutilmaydi"
    asyncio.run(main())


def test_hangup_while_answering_does_not_open_gemini():
    class RingingCall(FakeCall):
        async def play(self, chat_id, stream):
            self.played.append((chat_id, stream))
            await h.mgr.on_update(None, ChatUpdate(chat_id, ChatUpdate.Status.DISCARDED_CALL))
            await asyncio.Event().wait()     # qabul qilish hech qachon tugamaydi

    async def main():
        nonlocal h
        h = Harness(call=RingingCall())
        assert await asyncio.wait_for(h.mgr.handle_incoming(CHAT), 2) == "done"
        assert h.call.played and h.lives == []
        assert CHAT in h.call.left
        assert h.messages() == []
    h = None
    asyncio.run(main())


def test_send_frame_not_in_call_is_candidate_hangup(caplog):
    class GoneCall(FakeCall):
        async def send_frame(self, chat_id, device, frame):
            self.frames.append((chat_id, device, frame))
            if len(self.frames) >= 3:
                raise NotInCallError()

    async def main():
        h = Harness(call=GoneCall())
        task, s, _live = await accept(h)
        assert await asyncio.wait_for(task, 2) == "done"
        assert s.reason == "candidate_hangup"

    with caplog.at_level("INFO", logger="recruiter.voicecall"):
        asyncio.run(main())
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")]


def test_end_call_waits_for_turn_complete_before_hanging_up():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(tone(0.05, 24000), end_call=True))      # gap hali tugamagan
        await until(lambda: len(h.loud_frames()) >= 5)
        await until(lambda: not s.out)
        await asyncio.sleep(0.3)
        assert not s.ended.is_set()                                        # navbat bo'sh, lekin turn_complete yo'q
        live.q.put_nowait(model_msg(tone(0.05, 24000), said="Xayr!", turn_complete=True))
        assert await asyncio.wait_for(task, 3) == "done"
        assert s.reason == "agent_hangup"
        assert len(h.loud_frames()) == 10                                  # ikkala bo'lak ham to'liq aytildi
        assert CHAT in h.call.left
    asyncio.run(main())


def test_end_call_hangs_up_after_quiet_without_turn_complete():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(tone(0.05, 24000), said="Rahmat, xayr!", end_call=True))
        assert await asyncio.wait_for(task, 4) == "done"
        assert s.reason == "agent_hangup"
        assert len(h.loud_frames()) == 5
        assert CHAT in h.call.left
        assert ("agent", "Rahmat, xayr!") in [(m["role"], m["text"]) for m in h.messages()]
    asyncio.run(main())


def test_time_limit_sends_goodbye_and_ends():
    async def main():
        h = Harness(conf={**ON, "live_max_minutes": 0})   # 0 daqiqa → ~1 s dan keyin xayrlashish va tugash
        task, s, live = await accept(h)
        assert await asyncio.wait_for(task, 4) == "done"
        assert s.reason == "time_limit"
        texts = [c["turns"]["parts"][0]["text"] for c in live.client_content]
        assert voicecall.GOODBYE_CUE in texts
        assert CHAT in h.call.left
    asyncio.run(main())


def test_usage_saved_with_call_purpose():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(said="Salom", usage=(120, 45, 7), turn_complete=True))
        await until(lambda: s.usage["in"] == 120)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
        rows = [r for r in h.rec.db.usage_since(1) if r["purpose"] == "call"]
        assert len(rows) == 1
        r = rows[0]
        assert (r["model"], r["input_tokens"], r["output_tokens"], r["cache_read_tokens"]) == ("fake-live", 120, 45, 7)
    asyncio.run(main())


def test_start_with_setting_off_does_not_construct_pytgcalls():
    built = []

    class PyTgCalls:
        def __init__(self, client):
            built.append(client)

    rec = make_rec()
    mgr = CallManager(rec, SimpleNamespace(get_entity=None), deps=replace(DEPS, PyTgCalls=PyTgCalls),
                      settings_reader=lambda: {**ON, "live_calls": False})
    assert asyncio.run(mgr.start()) is False
    assert built == [] and mgr.call is None


# ================================================================== navbat, aks-sado, rahbar
def test_live_config_has_vad_with_silence_from_settings():
    async def main():
        h = Harness(conf={**ON, "live_silence_ms": 1500})
        task, s, _live = await accept(h)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
        aad = h.configs[0]["realtime_input_config"]["automatic_activity_detection"]
        assert aad["silence_duration_ms"] == 1500
        assert aad["end_of_speech_sensitivity"] == "END_SENSITIVITY_LOW"
        assert aad["disabled"] is False and aad["prefix_padding_ms"] > 0
        return h.configs[0]
    config = asyncio.run(main())
    try:
        from google.genai import types
    except ImportError:
        return
    parsed = types.LiveConnectConfig.model_validate(config)     # o'rnatilgan google-genai qabul qiladimi
    vad = parsed.realtime_input_config.automatic_activity_detection
    assert vad.silence_duration_ms == 1500 and vad.end_of_speech_sensitivity == types.EndSensitivity.END_SENSITIVITY_LOW


def test_live_config_default_silence_is_700():
    async def main():
        h = Harness()       # ON da live_silence_ms yo'q → standart
        task, s, _live = await accept(h)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
        return h.configs[0]["realtime_input_config"]["automatic_activity_detection"]["silence_duration_ms"]
    assert asyncio.run(main()) == 700


def cues(live):
    return [c["turns"]["parts"][0]["text"] for c in live.client_content]


def test_opening_cue_not_sent_when_caller_speaks_first(monkeypatch):
    monkeypatch.setattr(voicecall, "OPENING_WAIT_S", 0.3)

    async def main():
        h = Harness()
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(heard="Allo, salom"))
        await until(lambda: s.turns)
        await asyncio.sleep(0.5)
        assert voicecall.OPENING_CUE not in cues(live)
        assert not s.ended.is_set()
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())


def test_opening_cue_sent_after_caller_silence(monkeypatch):
    monkeypatch.setattr(voicecall, "OPENING_WAIT_S", 0.3)

    async def main():
        h = Harness()
        task, s, live = await accept(h)
        await asyncio.sleep(0.1)
        assert cues(live) == []
        await until(lambda: cues(live), timeout=1.0)
        assert cues(live) == [voicecall.OPENING_CUE]
        assert not s.ended.is_set()       # salomlashish vazifasi tugashi qo'ng'iroqni tugatmaydi
        live.q.put_nowait(model_msg(tone(0.05, 24000), said="Assalomu alaykum!", turn_complete=True))
        await until(lambda: len(h.loud_frames()) >= 5)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())


def test_half_duplex_drops_caller_audio_while_agent_speaks(monkeypatch):
    monkeypatch.setattr(voicecall, "ECHO_HOLD_S", 0.2)

    async def main():
        h = Harness()
        task, s, live = await accept(h)
        caller = SimpleNamespace(frame=tone(0.01, 48000, 500))

        async def send(device=Device.MICROPHONE):
            await h.mgr.on_update(None, StreamFrames(CHAT, Direction.INCOMING, device, [caller]))

        await send()
        await until(lambda: len(live.audio_in) == 1)              # agent jim — yuboriladi
        live.q.put_nowait(model_msg(tone(0.3, 24000)))
        await until(lambda: h.loud_frames())
        assert s.out
        await send()                                              # agent gapiryapti — aks-sado
        await asyncio.sleep(0.05)
        assert len(live.audio_in) == 1
        await until(lambda: not s.out)
        await send()                                              # ovoz tugadi, lekin ECHO_HOLD_S hali o'tmadi
        await asyncio.sleep(0.05)
        assert len(live.audio_in) == 1
        await asyncio.sleep(0.25)
        await send()                                              # kutish tugadi — yana yuboriladi
        await until(lambda: len(live.audio_in) == 2)
        await send(Device.SPEAKER)                                # SPEAKER hech qachon yuborilmaydi
        await asyncio.sleep(0.05)
        assert len(live.audio_in) == 2
        assert s.frames_by_device == {"MICROPHONE": 4, "SPEAKER": 1}
        assert (s.forwarded, s.dropped_echo) == (2, 2)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())


def test_owner_call_gets_status_report_and_creates_no_candidate(caplog):
    async def main():
        h = Harness(owner_ids=[CHAT])
        other = h.rec.db.create_candidate("telegram", 9001, full_name="Karim Toshev", stage="screening",
                                          source="inbound")
        h.rec.should_reply = lambda _c: False       # rahbar qo'ng'irog'iga ta'sir qilmasligi kerak
        task, s, live = await accept(h)
        assert s.owner is True
        live.q.put_nowait(model_msg(heard="Bugun qanaqa nomzodlar bilan gaplashding?",
                                    said="Bugun Karim Toshev bilan gaplashdim.", usage=(200, 50, 0),
                                    turn_complete=True))
        await until(lambda: s.usage["in"] == 200)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
        prompt = h.configs[0]["system_instruction"]
        assert "HR RAHBARI" in prompt
        assert "📊 Rekruting holati" in prompt and "Jami nomzodlar" in prompt
        assert f"#{other['id']} Karim Toshev" in prompt
        assert h.rec.db.find_candidate("telegram", CHAT) is None
        assert h.rec.db.get_messages(other["id"]) == []
        assert [e for e in h.rec.db.events(limit=50) if e["kind"] == "owner_call"]
        assert [r for r in h.rec.db.usage_since(1) if r["purpose"] == "call"]
        assert CHAT in h.call.left

    with caplog.at_level("INFO", logger="recruiter.voicecall"):
        asyncio.run(main())
    msgs = [r.getMessage() for r in caplog.records]
    assert any("Rahbar qo'ng'irog'i tugadi" in m for m in msgs)
    assert any("Qo'ng'iroq kadrlari" in m for m in msgs)


def test_candidate_prompt_forbids_speaking_tool_names_and_chaining():
    text = voicecall.CALL_STYLE.format(company="X", minutes=5, turns=voicecall.TURN_RULES, intro="")
    assert "end_call" in text and "HECH QACHON ovoz chiqarib aytma" in text
    assert "javobni to'liq kut" in text and "aks-sado" in text


# ================================================================== send_message (qo'ng'iroqda Telegram xabari)
def test_live_config_offers_send_message_to_candidate_and_owner():
    h = Harness()
    cand = h.rec.db.create_candidate("telegram", 777, full_name="Ali", stage="new", source="inbound")
    for owner in (False, True):
        names = [d["name"] for d in voicecall.live_config(h.rec, cand, 5, owner=owner)["tools"][0]
                 ["function_declarations"]]
        assert "send_message" in names and "end_call" in names
    rules = voicecall.TURN_RULES
    assert "send_message" in rules and "HECH QACHON va'da qilma" in rules
    assert "tugatishni so'rasa" in rules
    owner_text = voicecall.OWNER_STYLE
    assert "send_message" in owner_text and "hech qanday amal bajarmaysan" not in owner_text


def test_send_message_during_call_reaches_only_the_caller_and_is_saved():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(heard="Manzilni Telegramga yozib yuboring", said="Hozir yuboraman.",
                                    calls=[("send_message", {"text": "Manzil: Toshkent, Chilonzor 5"})],
                                    turn_complete=True))
        await until(lambda: live.tool_responses)
        assert h.sent == [(CHAT, "Manzil: Toshkent, Chilonzor 5")]
        resp = live.tool_responses[0][0]
        assert resp["name"] == "send_message" and resp["id"] == "fc0"
        assert "yuborildi" in resp["response"]["result"]
        await h.mgr.on_update(None, ChatUpdate(CHAT, ChatUpdate.Status.DISCARDED_CALL))
        assert await asyncio.wait_for(task, 2) == "done"
        rows = [(m["role"], m["text"], m["kind"]) for m in h.messages()]
        assert ("agent", "Manzil: Toshkent, Chilonzor 5", "text") in rows
        assert len(h.sent) == 1                       # qo'ng'iroq tugaganda qayta yuborilmaydi
    asyncio.run(main())


def test_owner_asks_to_end_call_and_send_info_gets_both():
    async def main():
        h = Harness(owner_ids=[CHAT])
        task, s, live = await accept(h)
        # rahbar: "qo'ng'iroqni tugat va menga yubor" — model bitta javobda send_message va end_call chaqiradi
        live.q.put_nowait(model_msg(tone(0.05, 24000), heard="Tugat va menga ro'yxatni yubor",
                                    said="Yubordim, xayr!",
                                    calls=[("send_message", {"text": "Nomzodlar: Karim, Aziz"})],
                                    end_call=True, turn_complete=True))
        assert await asyncio.wait_for(task, 3) == "done"
        assert s.reason == "agent_hangup"
        assert h.sent == [(CHAT, "Nomzodlar: Karim, Aziz")]
        assert CHAT in h.call.left
        assert [e for e in h.rec.db.events(limit=50) if e["kind"] == "owner_call_message"]
    asyncio.run(main())


def test_send_message_left_pending_at_hangup_is_still_delivered():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        s.outbox.append({"id": "x", "text": "Havola: example.uz/vakansiya", "status": "pending"})
        s.end("candidate_hangup")
        assert await asyncio.wait_for(task, 2) == "done"
        assert h.sent == [(CHAT, "Havola: example.uz/vakansiya")]
    asyncio.run(main())


def test_send_message_failure_is_reported_to_model_not_claimed():
    async def main():
        h = Harness()
        h.send_error = RuntimeError("tarmoq")
        task, s, live = await accept(h)
        live.q.put_nowait(model_msg(calls=[("send_message", {"text": "Ma'lumot"})], turn_complete=True))
        await until(lambda: live.tool_responses)
        assert "yuborilmadi" in live.tool_responses[0][0]["response"]["result"]
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
        assert h.sent == []
        assert not [m for m in h.messages() if m["text"] == "Ma'lumot"]
    asyncio.run(main())


def test_send_message_empty_and_limit():
    async def main():
        h = Harness()
        task, s, live = await accept(h)
        calls = [("send_message", {"text": " "})] + [("send_message", {"text": f"x{i}"})
                                                       for i in range(voicecall.MAX_CALL_MESSAGES + 1)]
        live.q.put_nowait(model_msg(calls=calls, turn_complete=True))
        await until(lambda: live.tool_responses)
        results = [r["response"]["result"] for r in live.tool_responses[0]]
        assert "bo'sh" in results[0]
        assert "ko'pi bilan" in results[-1]
        assert len(h.sent) == voicecall.MAX_CALL_MESSAGES
        s.end("test")
        await asyncio.wait_for(task, 2)
    asyncio.run(main())


def test_manager_send_text_uses_telegram_client():
    class Client:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, **kw):
            self.sent.append((chat_id, text, kw))

    c = Client()
    mgr = CallManager(make_rec(), c, deps=DEPS, settings_reader=lambda: dict(ON), get_user=lambda _i: None)
    asyncio.run(mgr.send_text(42, "salom"))
    assert c.sent == [(42, "salom", {"link_preview": False})]


# ================================================================== rahbar qo'ng'irog'i: xotira, imkoniyatlar, sur'at
def test_owner_call_is_remembered_and_next_call_knows_it():
    async def main():
        h = Harness(owner_ids=[CHAT])
        h.rec.should_reply = lambda _c: False
        task, s, live = await accept(h)
        first = h.configs[0]["system_instruction"]
        assert "SENING IMKONIYATLARING" in first and "CHIQUVCHI QO'NG'IROQ QILA OLASAN" in first
        assert "[Rahbar bilan oldingi suhbatlar]" in first and "birinchi suhbat" in first
        live.q.put_nowait(model_msg(heard="Ertaga Karimga qo'ng'iroq qilish kerak",
                                    said="Tushundim, Karimga qo'ng'iroqni rejaga qo'shaman.", usage=(10, 5, 0),
                                    turn_complete=True))
        await until(lambda: s.usage["in"] == 10)
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
        calls = h.rec.db.kv_get(voicecall.OWNER_CALLS_KEY, [])
        assert len(calls) == 1 and calls[0]["owner"] == str(CHAT)
        assert any("Karimga" in line for line in calls[0]["lines"])
        hist = h.rec.db.kv_get(f"admin_history:{CHAT}", [])
        assert hist and "Ovozli qo'ng'iroq" in hist[-2]["content"]

        h.call.played.clear()
        h.call.frames.clear()
        task = asyncio.create_task(h.mgr.handle_incoming(CHAT))
        await until(lambda: len(h.configs) == 2 and h.call.played and h.call.frames)
        s = h.mgr.active
        second = h.configs[1]["system_instruction"]
        assert "birinchi suhbat" not in second
        assert "Rahbar: Ertaga Karimga qo'ng'iroq qilish kerak" in second
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())


def test_owner_memory_includes_telegram_chat_and_is_per_owner():
    h = Harness(owner_ids=[CHAT, 555])
    h.rec.db.kv_set(f"admin_history:{CHAT}", [{"role": "user", "content": "Kassir vakansiyasini och"},
                                              {"role": "assistant", "content": "Ochdim"}])
    voicecall.remember_owner_call(h.rec, 555, [("candidate", "boshqa rahbar"), ("agent", "ha")], dur="1:00")
    voicecall.remember_owner_call(h.rec, CHAT, [], dur="0:05")          # bo'sh qo'ng'iroq saqlanmaydi
    mem = voicecall.owner_memory_text(h.rec, CHAT)
    assert "Rahbar: Kassir vakansiyasini och" in mem and "Agent: Ochdim" in mem
    assert "boshqa rahbar" not in mem
    assert len(h.rec.db.kv_get(voicecall.OWNER_CALLS_KEY, [])) == 1
    cand = h.rec.db.create_candidate("telegram", 778, full_name="Vali", stage="new", source="inbound")
    instr = voicecall.live_config(h.rec, cand, 5, owner=True, owner_id=CHAT)["system_instruction"]
    assert "Kassir vakansiyasini och" in instr


def test_call_pace_is_brisk():
    assert voicecall.DEFAULT_LIVE_SILENCE_MS <= 1200
    assert voicecall.OPENING_WAIT_S <= 2.0
    assert "TEZ VA QISQA GAPIR" in voicecall.TURN_RULES
    h = Harness()
    cand = h.rec.db.create_candidate("telegram", 779, full_name="Ali", stage="new", source="inbound")
    cfg = voicecall.live_config(h.rec, cand, 5)
    assert cfg["realtime_input_config"]["automatic_activity_detection"]["silence_duration_ms"] == 700
    assert "TEZ VA QISQA GAPIR" in cfg["system_instruction"]


# ================================================================== 2.3.1: qayta tanishtirmaslik
def test_call_prompt_introduces_only_to_new_people():
    h = Harness()
    cand = h.rec.db.create_candidate("telegram", 780, full_name="Ali", stage="new", source="inbound")
    first = voicecall.live_config(h.rec, cand, 5)["system_instruction"]
    assert "Birinchi gapingda salomlash va o'zingni tanishtir" in first and "QAYTA TANISHTIRMA" not in first
    h.rec.db.add_message(cand["id"], "agent", "Assalomu alaykum, men AI yordamchiman")
    again = voicecall.live_config(h.rec, cand, 5)["system_instruction"]
    assert "QAYTA TANISHTIRMA" in again and "Birinchi gapingda salomlash" not in again
    out = voicecall.live_config(h.rec, cand, 5, purpose="suhbat vaqtini kelishish")["system_instruction"]
    assert voicecall.GREET_KNOWN in out and voicecall.GREET_FIRST not in out


def test_known_caller_gets_short_opening_without_intro(monkeypatch):
    monkeypatch.setattr(voicecall, "OPENING_WAIT_S", 0.2)

    async def main():
        h = Harness()
        cand = h.rec.db.create_candidate("telegram", CHAT, full_name="Ali", stage="screening", source="inbound")
        h.rec.db.add_message(cand["id"], "agent", "Assalomu alaykum, men AI yordamchiman")
        task, s, live = await accept(h)
        await until(lambda: cues(live), timeout=1.0)
        assert cues(live) == [voicecall.KNOWN_OPENING_CUE] and s.known
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())


def test_owner_with_history_is_not_reintroduced():
    h = Harness(owner_ids=[CHAT])
    cand = h.rec.db.create_candidate("telegram", 781, full_name="Vali", stage="new", source="inbound")
    first = voicecall.live_config(h.rec, cand, 5, owner=True, owner_id=CHAT)["system_instruction"]
    assert voicecall.OWNER_INTRO_FIRST.strip() in first
    h.rec.db.kv_set(f"admin_history:{CHAT}", [{"role": "user", "content": "Salom"},
                                              {"role": "assistant", "content": "Salom"}])
    known = voicecall.live_config(h.rec, cand, 5, owner=True, owner_id=CHAT)["system_instruction"]
    assert voicecall.OWNER_INTRO_KNOWN.strip() in known and voicecall.OWNER_INTRO_FIRST.strip() not in known


# ================================================================== 2.3.1: rad etilganlar
def test_rejected_candidate_call_is_not_answered():
    async def main():
        h = Harness()
        cand = h.rec.db.create_candidate("telegram", CHAT, full_name="Ali", stage="rejected", source="inbound")
        assert await asyncio.wait_for(h.mgr.handle_incoming(CHAT), 2) == "rejected"
        assert h.lives == [] and h.call.played == [] and h.mgr.active is None
        assert any(e["kind"] == "call_ignored" for e in h.rec.db.events(cand["id"]))
    asyncio.run(main())


# ================================================================== 2.3.1: rahbar qo'ng'irog'idagi amallar
def test_owner_call_offers_direct_admin_tools_with_valid_schema():
    h = Harness()
    cand = h.rec.db.create_candidate("telegram", 782, full_name="Ali", stage="new", source="inbound")
    owner = voicecall.live_config(h.rec, cand, 5, owner=True)["tools"][0]["function_declarations"]
    names = {d["name"] for d in owner}
    assert {"schedule_call", "set_stage", "approve_plan", "list_scheduled_calls", "give_task"} <= names
    assert not {"message_candidate", "reject_candidate", "invite_to_interview"} & names

    def check(schema):
        assert isinstance(schema["type"], str) and schema["type"].isupper()
        for sub in (schema.get("properties") or {}).values():
            check(sub)
        if "items" in schema:
            check(schema["items"])
    for d in owner:
        if "parameters" in d:
            check(d["parameters"])
    cand_names = {d["name"] for d in voicecall.live_config(h.rec, cand, 5)["tools"][0]["function_declarations"]}
    assert "schedule_call" not in cand_names and "set_stage" not in cand_names
    text = voicecall.owner_instruction(h.rec, 5)
    assert "faqat ma'lumot o'qiysan" not in text and "qo'ng'iroq rejalashtirish" in text


def test_owner_call_runs_admin_action_and_returns_result():
    async def main():
        h = Harness(owner_ids=[CHAT])
        cand = h.rec.db.create_candidate("telegram", 783, full_name="Vali", stage="screening", source="inbound")
        task, s, live = await accept(h)
        assert s.owner
        live.q.put_nowait(model_msg(calls=[("set_stage", {"candidate_id": cand["id"], "stage": "reserve",
                                                          "note": "qo'ng'iroqda"})], turn_complete=True))
        await until(lambda: live.tool_responses)
        resp = live.tool_responses[0][0]
        assert resp["name"] == "set_stage" and "bosqichi" in resp["response"]["result"]
        assert h.rec.db.get_candidate(cand["id"])["stage"] == "reserve"
        s.end("test")
        assert await asyncio.wait_for(task, 2) == "done"
    asyncio.run(main())
