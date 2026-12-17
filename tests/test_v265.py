"""2.6.5: paneldagi umumiy pauza haqiqatan hamma narsani to'xtatadi (AI, ovoz, eslatmalar, qo'ng'iroqlar).

Ishga tushirish:  python -m pytest tests/test_v265.py -q
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_telegram_offline import FakeEvent, user
from test_v260 import rec, run  # noqa: F401  (rec — fixture)

from recruiter import adplace, media, panelchat
from recruiter.admin import PAUSED_REPLY, PAUSED_VOICE
from recruiter.llm_errors import AIPausedError, owner_paused


def _no_ai(rec, monkeypatch):
    """Gemini'ga hech qanday so'rov ketmasligini tekshirish: backend chaqirilsa — ro'yxatga yoziladi."""
    hits: list[str] = []

    async def backend(*_a, **kw):
        hits.append(kw.get("purpose", "?"))
        return "javob"
    for name in ("parse", "text", "run_tools"):
        monkeypatch.setattr(rec.llm.gemini, name, backend)

    async def stt(*_a, **_kw):
        hits.append("stt")
        return "ovoz matni"

    async def tts(*_a, **_kw):
        hits.append("tts")
        return (b"\x00\x00" * 10, 24000)
    monkeypatch.setattr(media, "_gemini", stt)
    monkeypatch.setattr(media, "_whisper", lambda *_a: hits.append("stt") or "ovoz matni")
    return hits


def _tg(rec):
    from recruiter.telegram_agent import TelegramAgent
    rec.settings = replace(rec.settings, tg_api_id=1, tg_api_hash="x")
    return TelegramAgent(rec)


# ================================================================== 1. markaziy to'siq
def test_pause_flag_reaches_db_and_blocks_every_llm_call(rec, monkeypatch):
    hits = _no_ai(rec, monkeypatch)
    rec.paused = True
    assert owner_paused(rec.db) and owner_paused(rec.llm.db)
    with pytest.raises(AIPausedError):
        run(rec.llm.text(system="s", messages=[{"role": "user", "content": "x"}], purpose="admin"))
    assert hits == [] and not rec.llm.blocked()          # limit emas: AI holati "tugagan" deb ko'rsatilmaydi
    rec.paused = False
    assert not owner_paused(rec.db)
    assert run(rec.llm.text(system="s", messages=[{"role": "user", "content": "x"}], purpose="admin")) == "javob"


def test_voice_to_text_and_tts_are_skipped_while_paused(rec, monkeypatch, tmp_path):
    hits = _no_ai(rec, monkeypatch)
    f = tmp_path / "v.ogg"
    f.write_bytes(b"OggS....")
    rec.paused = True
    assert run(media.transcribe(rec.settings, f, rec.db)) is None
    assert run(media.synthesize(rec.settings, "Salom", "Kore", rec.db)) is None
    assert hits == []


# ================================================================== 2. rahbar suhbati (panel va Telegram)
def test_owner_free_text_gets_paused_reply_but_commands_work(rec, monkeypatch):
    hits = _no_ai(rec, monkeypatch)
    rec.paused = True
    out = run(rec.admin.handle("panel:1", "bugun nima o'zgardi?"))
    assert out.text == PAUSED_REPLY and not out.voice and hits == []
    holat = run(rec.admin.handle("panel:1", "/holat"))
    assert holat.text != PAUSED_REPLY and holat.text            # AI'siz buyruq ishlaydi
    assert not run(rec.admin.handle("panel:1", "/holat ovozli")).voice


def test_panel_voice_message_is_not_transcribed_while_paused(rec, monkeypatch):
    hits = _no_ai(rec, monkeypatch)
    rec.paused = True
    with pytest.raises(panelchat.ChatError) as e:
        run(panelchat.ask_voice(rec, 1, b"RIFF....", "audio/wav"))
    assert str(e.value) == "chat_paused" and hits == []
    assert not list(panelchat.audio_dir(rec).glob("*"))          # fayl saqlanib qolmadi
    r = run(panelchat.ask(rec, 1, "salom"))
    assert r["agent"]["text"] == PAUSED_REPLY and not r["agent"]["voice_error"]
    with pytest.raises(panelchat.ChatError) as e:
        run(panelchat.speak_message(rec, 1, r["agent"]["id"]))
    assert str(e.value) == "chat_paused" and hits == []


def test_owner_voice_in_telegram_is_not_transcribed_while_paused(rec, monkeypatch, tmp_path):
    tg = _tg(rec)
    heard = []

    async def stt(*_a, **_kw):
        heard.append(1)
        return "salom"
    monkeypatch.setattr(media, "transcribe", stt)
    rec.paused = True
    ev = FakeEvent(user(777), "")
    ev.message.voice = object()
    run(tg._on_owner(ev, user(777)))
    assert ev.responses == [PAUSED_VOICE] and heard == []


# ================================================================== 3. nomzodlar, kanallar, adminlar
def test_candidate_voice_and_file_are_kept_but_not_read_by_ai(rec, monkeypatch, tmp_path):
    tg = _tg(rec)
    used = []

    async def stt(*_a, **_kw):
        used.append("stt")
        return "salom"

    async def digest(*_a, **_kw):
        used.append("digest")
        return "rezyume"
    monkeypatch.setattr(media, "transcribe", stt)
    monkeypatch.setattr(media, "digest_file", digest)
    rec.paused = True

    def event(**media_kw):
        ev = FakeEvent(user(5), "")
        f = tmp_path / f"f{len(used)}{media_kw.pop('ext', '.ogg')}"
        f.write_bytes(b"x")

        async def download_media(file=None):
            return str(f)
        for k, v in media_kw.items():
            setattr(ev.message, k, v)
        ev.message.download_media = download_media
        return ev
    text, kind, saved = run(tg._extract(event(voice=object()), user(5)))
    assert kind == "voice" and "pauzada" in text and saved and saved[0][1] == "voice"
    doc = event(document=object(), ext=".pdf", file=SimpleNamespace(name="cv.pdf", size=10, ext=".pdf"))
    text, kind, saved = run(tg._extract(doc, user(5)))
    assert kind == "file" and "cv.pdf" in text and "o'qilmadi" in text and saved[0][1] == "resume"
    assert used == []
    rec.paused = False
    run(tg._extract(event(voice=object()), user(5)))
    assert used == ["stt"]


def test_monitored_channels_are_not_checked_while_paused(rec, monkeypatch):
    tg = _tg(rec)
    seen = []

    async def check_post(**kw):
        seen.append(kw)
    monkeypatch.setattr(rec.sourcer, "check_post", check_post)
    rec.paused = True
    run(tg._on_monitored(SimpleNamespace(raw_text="Ish qidiryapman, sotuvchi", is_group=False, chat_id=1, id=1)))
    assert seen == []


def test_ad_admin_reply_waits_until_resume(rec, monkeypatch):
    tg = _tg(rec)
    tg.AD_QUIET, tg.PAUSE_POLL = 0.0, 0.01
    ch = rec.db.add_ad_channel("@kanal", title="Kanal", kind="channel", admin="@admin")
    got = []

    async def on_admin(_rec, _tg, _ch, text):
        got.append(text)
        return None
    monkeypatch.setattr(adplace, "on_admin_message", on_admin)

    async def scenario():
        rec.paused = True
        tg._ad_buf, tg._ad_last = {ch["id"]: ["Narxi 100 ming"]}, {ch["id"]: 0.0}
        task = asyncio.create_task(tg._ad_flush(ch["id"], None))
        await asyncio.sleep(0.05)
        assert got == []
        rec.paused = False
        await asyncio.wait_for(task, 1)
    run(scenario())
    assert got == ["Narxi 100 ming"]


# ================================================================== 4. fon vazifalari va qo'ng'iroqlar
def test_scheduler_does_nothing_but_owner_report_while_paused(rec, monkeypatch):
    from recruiter import hiring, planner
    from recruiter import scheduler as scheduler_mod
    from recruiter.scheduler import Scheduler
    calls = []
    s = Scheduler(rec, telegram=SimpleNamespace(apply_link=None))

    def rec_call(name):
        async def f(*_a, **_kw):
            calls.append(name)
        return f
    for name in ("_upkeep", "_interview_reminders", "_deadlines", "_retry_evaluations", "_daily_report",
                 "_recover_unanswered", "_followups", "_rejections"):
        monkeypatch.setattr(s, name, rec_call(name))
    monkeypatch.setattr(hiring, "tick", rec_call("hiring"))
    monkeypatch.setattr(planner, "tick", rec_call("planner"))
    # ish vaqti tekshiruvi soatga bog'liq: test kun vaqtidan qat'i nazar bir xil o'tishi uchun ish vaqtidan tashqari deb olinadi
    monkeypatch.setattr(scheduler_mod, "within_hours", lambda *_a, **_k: False)
    rec.paused = True
    run(s.tick())
    assert calls == ["_upkeep", "_daily_report"]
    calls.clear()
    rec.paused = False
    run(s.tick())
    assert {"_interview_reminders", "_deadlines", "_retry_evaluations", "hiring", "planner"} <= set(calls)


def test_incoming_call_is_not_answered_while_paused(rec):
    from test_voicecall import DEPS

    from recruiter.voicecall import CallManager
    mgr = CallManager(rec, None, deps=DEPS, settings_reader=lambda: {"live_calls": True}, get_user=lambda _i: None)
    rec.paused = True
    assert run(mgr.handle_incoming(42)) == "paused" and mgr.active is None


def test_scheduled_owner_call_also_waits_while_paused(rec):
    import test_callsched as tc
    from recruiter.callsched import schedule
    r = rec
    r.cfg.company.utc_offset_hours = tc.OFF
    r.cfg.company.working_hours.start, r.cfg.company.working_hours.end = "09:00", "20:00"
    row = schedule(r, target="owner", when="hozir", purpose="p", tg_user_id=tc.OWNER, now=tc.NOW)
    calls = tc.FakeCalls()
    r.paused = True
    tc.tick(r, calls, tc.NOW)
    assert calls.placed == [] and r.db.get_scheduled_call(row["id"])["status"] == "pending"
    r.paused = False
    tc.tick(r, calls, tc.NOW)
    assert r.db.get_scheduled_call(row["id"])["status"] == "done"


def test_reply_flow_resumes_after_pause(rec, monkeypatch):
    from test_v260 import turn
    c = rec.db.create_candidate("telegram", "r1", full_name="Ali", stage="screening")
    rec.db.add_message(c["id"], "candidate", "Salom, ishga qiziqaman")
    asked = []

    async def parse(**kw):
        asked.append(kw)
        return turn(reply="Assalomu alaykum! Yoshingiz nechada?")
    monkeypatch.setattr(rec.llm.gemini, "parse", parse)
    rec.paused = True
    assert run(rec.process(c["id"])) is None and asked == [] and rec.sent == []
    assert rec.has_unanswered(c["id"])                      # xabar saqlangan — keyin javob beriladi
    rec.paused = False
    assert run(rec.process(c["id"])) and len(asked) == 1 and rec.sent
    assert not [e for e in rec.db.recent_events(20) if e["kind"] == "ai_error"]
