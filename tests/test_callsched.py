"""Rejalashtirilgan chiquvchi qo'ng'iroqlar (recruiter/callsched.py) va rahbar vositalari — tarmoqsiz.

Ishga tushirish:  python -m pytest tests/test_callsched.py -q
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import callsched  # noqa: E402
from recruiter.callsched import CallLoop, parse_when, schedule  # noqa: E402
from recruiter.textutil import within_hours  # noqa: E402

OFF = 5.0                                   # Toshkent, UTC+5
TZ = timezone(timedelta(hours=OFF))
# 2026-12-15 seshanba, mahalliy 11:00
NOW = datetime(2026, 12, 15, 11, 0, tzinfo=TZ).astimezone(timezone.utc)
OWNER = 777


def local(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%Y-%m-%d %H:%M")


# ================================================================== parse_when
@pytest.mark.parametrize("text, expected", [
    ("16.12.2026 10:00", "2026-12-16 10:00"),
    ("16/12/2026 10:00", "2026-12-16 10:00"),
    ("2026-12-16 10:00", "2026-12-16 10:00"),
    ("ertaga 10:00", "2026-12-16 10:00"),
    ("ertaga 10:00 da", "2026-12-16 10:00"),
    ("ertaga soat 10", "2026-12-16 10:00"),
    ("Ertaga, soat 15.30", "2026-12-16 15:30"),
    ("bugun 15:30", "2026-12-15 15:30"),
    ("indinga 9:05", "2026-12-17 09:05"),
    ("juma 11:00", "2026-12-18 11:00"),
    ("jumada 11:00", "2026-12-18 11:00"),
    ("seshanba 10:00", "2026-12-22 10:00"),   # bugun seshanba, 10:00 o'tib ketgan → keyingi hafta
    ("seshanba 12:00", "2026-12-15 12:00"),
    ("завтра в 10", "2026-12-16 10:00"),
    ("tomorrow at 10", "2026-12-16 10:00"),
])
def test_parse_when_accepts_common_formats(text, expected):
    assert local(parse_when(text, OFF, NOW)) == expected


@pytest.mark.parametrize("text", ["hozir", "Hozir", "darhol", "сейчас"])
def test_parse_when_now(text):
    assert parse_when(text, OFF, NOW) == NOW


@pytest.mark.parametrize("text", ["", "15:30", "keyinroq", "ertaga", "ertaga 25:00", "31.02.2026 10:00",
                                  "ertaga kechqurun 10:00"])
def test_parse_when_rejects_unclear(text):
    with pytest.raises(ValueError):
        parse_when(text, OFF, NOW)


def test_parse_when_rejects_past_and_far_future():
    with pytest.raises(ValueError, match="o'tib ketgan"):
        parse_when("bugun 10:00", OFF, NOW)
    with pytest.raises(ValueError, match="juda uzoq"):
        parse_when("2027-06-01 10:00", OFF, NOW)


def test_within_hours_day_and_overnight():
    at = lambda h, m=0: datetime(2026, 12, 15, h, m, tzinfo=TZ)  # noqa: E731
    assert within_hours(OFF, "09:00", "20:00", now=at(9))
    assert not within_hours(OFF, "09:00", "20:00", now=at(20))
    assert not within_hours(OFF, "09:00", "20:00", now=at(8, 59))
    assert within_hours(OFF, "22:00", "06:00", now=at(23))
    assert within_hours(OFF, "22:00", "06:00", now=at(5, 59))
    assert not within_hours(OFF, "22:00", "06:00", now=at(12))


# ================================================================== baza bilan
@pytest.fixture()
def rec(monkeypatch, tmp_path):
    from recruiter.core import Recruiter
    from recruiter.settings import create_workspace, load_settings
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
    slug = f"cs-{uuid.uuid4().hex[:8]}"
    create_workspace(slug, template="gift-master")
    (tmp_path / "data").mkdir()
    r = Recruiter.create(replace(load_settings(slug), data_dir=tmp_path / "data", tg_owner_ids=[OWNER]))
    r.cfg.company.utc_offset_hours = OFF
    r.cfg.company.working_hours.start, r.cfg.company.working_hours.end = "09:00", "20:00"
    r.notes = []

    async def note(text, files=None):
        r.notes.append(text)
    monkeypatch.setattr(r, "notify", note)
    return r


def cand(rec, tg_id=555, stage="new"):
    c = rec.db.create_candidate("telegram", tg_id, username=f"u{tg_id}", full_name="Ali Valiyev", stage=stage,
                                source="inbound")
    return rec.db.get_candidate(c["id"])


def test_schedule_owner_only_for_owner_ids(rec):
    row = schedule(rec, target="owner", when="ertaga 10:00", purpose="hisobot", tg_user_id=OWNER, now=NOW)
    assert (row["target"], row["tg_user_id"], row["status"]) == ("owner", OWNER, "pending")
    with pytest.raises(ValueError, match="rahbarlar ro'yxatida yo'q"):
        schedule(rec, target="owner", when="ertaga 10:00", purpose="x", tg_user_id=123456, now=NOW)


def test_schedule_candidate_checks(rec):
    c = cand(rec)
    with pytest.raises(ValueError, match="ish vaqtida"):
        schedule(rec, target="candidate", when="ertaga 22:00", purpose="x", candidate_id=c["id"], now=NOW)
    first = schedule(rec, target="candidate", when="ertaga 10:00", purpose="skrining", candidate_id=c["id"], now=NOW)
    second = schedule(rec, target="candidate", when="ertaga 15:00", purpose="skrining", candidate_id=c["id"], now=NOW)
    assert rec.db.get_scheduled_call(first["id"])["status"] == "cancelled"     # eski vaqt almashtirildi
    assert [r["id"] for r in rec.db.pending_calls_for_candidate(c["id"])] == [second["id"]]
    gone = cand(rec, 556, stage="declined")
    with pytest.raises(ValueError, match="declined"):
        schedule(rec, target="candidate", when="ertaga 10:00", purpose="x", candidate_id=gone["id"], now=NOW)


class FakeCalls:
    def __init__(self, results=("done",)):
        self.results, self.placed, self.busy, self.ready = list(results), [], False, True

    async def place_call(self, user_id, *, owner, cand, purpose):
        self.placed.append((user_id, owner, purpose))
        return self.results.pop(0) if self.results else "done"


def tick(rec, calls, now):
    asyncio.run(CallLoop(rec, lambda: calls).tick(now))


def test_loop_places_due_call_and_marks_done(rec):
    c = cand(rec)
    row = schedule(rec, target="candidate", when="bugun 12:00", purpose="skrining", candidate_id=c["id"], now=NOW)
    calls = FakeCalls()
    tick(rec, calls, NOW)                                   # hali vaqti emas
    assert calls.placed == []
    tick(rec, calls, NOW + timedelta(hours=1))
    assert calls.placed == [(555, False, "skrining")]
    assert rec.db.get_scheduled_call(row["id"])["status"] == "done"


def test_loop_retries_once_then_notifies(rec):
    c = cand(rec)
    row = schedule(rec, target="candidate", when="hozir", purpose="p", candidate_id=c["id"], now=NOW)
    calls = FakeCalls(["no_answer", "no_answer"])
    tick(rec, calls, NOW)
    r = rec.db.get_scheduled_call(row["id"])
    assert (r["status"], r["attempts"]) == ("pending", 1)
    tick(rec, calls, NOW + callsched.RETRY_AFTER)
    r = rec.db.get_scheduled_call(row["id"])
    assert (r["status"], r["attempts"]) == ("no_answer", 2)
    assert rec.notes and "javob bermadi" in rec.notes[-1]


def test_loop_keeps_calls_while_agent_paused(rec):
    c = cand(rec)
    row = schedule(rec, target="candidate", when="hozir", purpose="p", candidate_id=c["id"], now=NOW)
    rec.paused = True
    calls = FakeCalls()
    tick(rec, calls, NOW)
    assert calls.placed == [] and rec.db.get_scheduled_call(row["id"])["status"] == "pending"
    rec.paused = False
    tick(rec, calls, NOW)
    assert rec.db.get_scheduled_call(row["id"])["status"] == "done"


def test_loop_cancels_withdrawn_candidate_and_tells_owner(rec):
    c = cand(rec)
    row = schedule(rec, target="candidate", when="hozir", purpose="p", candidate_id=c["id"], now=NOW)
    rec.db.update_candidate(c["id"], stage="declined")
    calls = FakeCalls()
    tick(rec, calls, NOW)
    assert calls.placed == []
    assert rec.db.get_scheduled_call(row["id"])["status"] == "cancelled"
    assert rec.notes and "bekor qilindi" in rec.notes[-1]


def test_loop_waits_for_working_hours(rec):
    c = cand(rec)
    row = schedule(rec, target="candidate", when="bugun 19:59", purpose="p", candidate_id=c["id"], now=NOW)
    calls = FakeCalls()
    tick(rec, calls, NOW + timedelta(hours=10))            # 21:00 — ish vaqti emas
    assert calls.placed == [] and rec.db.get_scheduled_call(row["id"])["status"] == "pending"


def test_loop_disabled_does_not_use_attempt(rec):
    row = schedule(rec, target="owner", when="hozir", purpose="p", tg_user_id=OWNER, now=NOW)
    tick(rec, FakeCalls(["disabled"]), NOW)
    r = rec.db.get_scheduled_call(row["id"])
    assert (r["status"], r["attempts"]) == ("pending", 0)


def test_loop_resets_rows_stuck_in_calling(rec):
    row = schedule(rec, target="owner", when="hozir", purpose="p", tg_user_id=OWNER, now=NOW)
    rec.db.update_scheduled_call(row["id"], status="calling", attempts=1)

    async def main():
        loop = CallLoop(rec, lambda: None, interval=0.01)
        task = asyncio.create_task(loop.run())
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(main())
    assert rec.db.get_scheduled_call(row["id"])["status"] == "pending"


def test_loop_not_started_when_calls_off(rec):
    row = schedule(rec, target="owner", when="hozir", purpose="p", tg_user_id=OWNER, now=NOW)
    tick(rec, SimpleNamespace(ready=False, busy=False), NOW)
    assert rec.db.get_scheduled_call(row["id"])["status"] == "pending"


# ================================================================== place_call: rahbar ID
def test_place_call_refuses_non_owner_id(rec):
    from recruiter.voicecall import CallManager

    mgr = CallManager(rec, None, deps=SimpleNamespace(), live_factory=lambda *a: None,
                      settings_reader=lambda: {"live_calls": True, "live_model": "m", "live_max_minutes": 5},
                      get_user=lambda _id: None)
    mgr.call = object()
    assert asyncio.run(mgr.place_call(123456, owner=True, cand=None, purpose="x")) == "not_owner"


# ================================================================== rahbar vositalari
def test_admin_reads_full_conversation_and_schedules_calls(rec):
    c = cand(rec)
    long = "Men 5 yil pechatnik bo'lib ishlaganman. " * 30
    rec.db.add_message(c["id"], "candidate", long)
    for i in range(25):
        rec.db.add_message(c["id"], "agent" if i % 2 else "candidate", f"xabar {i}")
    adm = rec.admin
    adm._owner = str(OWNER)
    out, _ = asyncio.run(adm._run_tool("candidate_conversation", {"candidate_id": c["id"], "limit": 200}))
    d = json.loads(out)
    assert d["jami_xabarlar"] == 26 and d["xabarlar"][0]["matn"] == long     # qisqartirilmagan
    msg = adm._calls_tool("schedule_call", {"target": "owner", "candidate_id": None, "when": "hozir",
                                            "purpose": "hisobot"})
    assert "rejalashtirildi" in msg
    msg = adm._calls_tool("schedule_call", {"target": "candidate", "candidate_id": c["id"], "when": "keyinroq",
                                            "purpose": "x"})
    assert "tushunmadim" in msg
    listed = adm.quick("/qongiroqlar").text
    assert "rahbar" in listed
    call_id = rec.db.list_scheduled_calls()[0]["id"]
    assert "bekor qilindi" in adm.quick(f"/qongiroq_bekor {call_id}").text


def test_owner_call_can_look_up_candidates(rec):
    from recruiter import voicecall
    c = cand(rec)
    rec.db.add_message(c["id"], "candidate", "Kechqurungi smenaga tayyorman")
    cfg = voicecall.live_config(rec, {"id": None}, 5, owner=True)
    names = {d["name"] for t in cfg["tools"] for d in t["function_declarations"]}
    assert {"end_call", "find_candidates", "candidate_info"} <= names
    cand_cfg = voicecall.live_config(rec, c, 5)
    # nomzod: o'qish funksiyalari yo'q; faqat tugatish va o'ziga xabar yuborish
    assert {d["name"] for t in cand_cfg["tools"] for d in t["function_declarations"]} == {"end_call", "send_message"}
    mgr = voicecall.CallManager(rec, None, deps=SimpleNamespace(), live_factory=lambda *a: None,
                                settings_reader=lambda: {}, get_user=lambda _id: None)
    owner_s, cand_s = SimpleNamespace(owner=True), SimpleNamespace(owner=False)
    assert json.loads(mgr.owner_lookup(owner_s, "find_candidates", {"query": "ali"}))[0]["id"] == c["id"]
    info = json.loads(mgr.owner_lookup(owner_s, "candidate_info", {"candidate_id": c["id"]}))
    assert any("Kechqurungi smenaga" in m for m in info["songgi_yozishma"])
    assert "Faqat rahbar" in mgr.owner_lookup(cand_s, "candidate_info", {"candidate_id": c["id"]})


def test_call_duration_capped_below_gemini_connection_limit(rec):
    from recruiter import voicecall
    s = voicecall.CallSession(SimpleNamespace(rec=rec), 1, {"id": None}, "m", 60)
    assert s.minutes == voicecall.LIVE_CONNECTION_MAX_MIN


def test_telegram_agent_starts_call_loop(rec, monkeypatch):
    from recruiter import telegram_agent, voicecall

    started = []

    class FakeMgr:
        ready, busy = False, False

        def __init__(self, *_a, **kw):
            self.kw = kw

        async def start(self):
            return True

    async def fake_run(self):
        started.append(self)
        await asyncio.sleep(3600)

    monkeypatch.setattr(voicecall, "CallManager", FakeMgr)
    monkeypatch.setattr(CallLoop, "run", fake_run)

    async def main():
        tg = telegram_agent.TelegramAgent.__new__(telegram_agent.TelegramAgent)
        tg.rec, tg.calls, tg._call_loop = rec, None, None

        class Client:
            async def disconnect(self):
                pass
        tg.client = Client()
        await tg._start_calls()
        await asyncio.sleep(0)
        assert isinstance(tg.calls, FakeMgr) and len(started) == 1
        assert tg.calls.kw.get("resolver") == tg._entity     # @username / telefon bo'yicha topish ulangan
        await tg.stop()
        assert tg._call_loop is None
    asyncio.run(main())


# ================================================================== tizimda yo'q odamga qo'ng'iroq
@pytest.mark.parametrize("text, expected", [
    ("@Ali_Valiyev", ("username", "ali_valiyev")),
    ("t.me/ali_valiyev", ("username", "ali_valiyev")),
    ("https://t.me/ali_valiyev/", ("username", "ali_valiyev")),
    ("+998 90 123-45-67", ("phone", "+998901234567")),
    ("998 (90) 123 45 67", ("phone", "+998901234567")),
])
def test_parse_contact_formats(text, expected):
    assert callsched.parse_contact(text) == expected


@pytest.mark.parametrize("text", ["", "Ali", "@abc", "901234567", "90 123 45 67", "t.me/1abcde", "ali@mail.uz"])
def test_parse_contact_rejects_unclear(text):
    with pytest.raises(ValueError, match="Kontaktni tushunmadim"):
        callsched.parse_contact(text)


def test_schedule_by_contact_creates_candidate_once(rec):
    row = schedule(rec, target="candidate", when="bugun 15:00", purpose="vakansiya haqida", contact="@Ali_Valiyev",
                   name="Ali", created_by=str(OWNER), now=NOW)
    assert row["new_candidate"] and row["tg_user_id"] == 0          # ID qo'ng'iroq paytida topiladi
    c = rec.db.get_candidate(row["candidate_id"])
    assert (c["external_id"], c["username"], c["full_name"], c["stage"], c["source"]) == (
        "@ali_valiyev", "ali_valiyev", "Ali", "new", callsched.CONTACT_SOURCE)
    again = schedule(rec, target="candidate", when="bugun 16:00", purpose="x", contact="t.me/ali_valiyev", now=NOW)
    assert "new_candidate" not in again and again["candidate_id"] == c["id"]
    assert rec.db.get_scheduled_call(row["id"])["status"] == "cancelled"    # eski vaqt almashtirildi
    phone = schedule(rec, target="candidate", when="bugun 15:00", purpose="x", contact="+998 90 123 45 67", now=NOW)
    pc = rec.db.get_candidate(phone["candidate_id"])
    assert (pc["external_id"], pc["phone"]) == ("tel:+998901234567", "+998901234567")
    same = schedule(rec, target="candidate", when="bugun 16:00", purpose="x", contact="998901234567", now=NOW)
    assert same["candidate_id"] == pc["id"]


def test_schedule_by_contact_finds_existing_candidate(rec):
    c = cand(rec, 55555)                                             # username u55555, Telegram ID 55555
    row = schedule(rec, target="candidate", when="bugun 15:00", purpose="x", contact="@U55555", now=NOW)
    assert (row["candidate_id"], row["tg_user_id"]) == (c["id"], 55555) and "new_candidate" not in row


def test_schedule_by_contact_checks_before_creating(rec):
    before = len(rec.db.list_candidates(limit=500))
    with pytest.raises(ValueError, match="ish vaqtida"):
        schedule(rec, target="candidate", when="ertaga 22:00", purpose="x", contact="@new_person", now=NOW)
    with pytest.raises(ValueError, match="Kontaktni tushunmadim"):
        schedule(rec, target="candidate", when="bugun 15:00", purpose="x", contact="901234567", now=NOW)
    with pytest.raises(ValueError, match="tushunmadim"):
        schedule(rec, target="candidate", when="keyinroq", purpose="x", contact="@new_person", now=NOW)
    assert len(rec.db.list_candidates(limit=500)) == before            # ortiqcha yozuv yaratilmadi


def test_schedule_by_contact_daily_limit(rec):
    rec.cfg.sources.daily_outreach_limit = 1
    schedule(rec, target="candidate", when="bugun 15:00", purpose="x", contact="@first_person", now=NOW)
    with pytest.raises(ValueError, match="kunlik limit"):
        schedule(rec, target="candidate", when="bugun 15:00", purpose="x", contact="@second_person", now=NOW)
    # tizimda bor odamga limit ta'sir qilmaydi
    schedule(rec, target="candidate", when="bugun 16:00", purpose="x", contact="@first_person", now=NOW)


def test_schedule_refuses_opted_out(rec):
    c = cand(rec)
    rec.db.update_candidate(c["id"], opted_out=True)
    with pytest.raises(ValueError, match="rad etgan"):
        schedule(rec, target="candidate", when="bugun 15:00", purpose="x", candidate_id=c["id"], now=NOW)


class ResolvingCalls(FakeCalls):
    def __init__(self, resolved=None, error=None, results=("done",)):
        super().__init__(results)
        self.resolved, self.error, self.asked = resolved, error, []

    async def resolve_user(self, c):
        self.asked.append(c["external_id"])
        if self.error:
            raise self.error
        return self.resolved


def test_loop_resolves_contact_then_calls(rec):
    row = schedule(rec, target="candidate", when="hozir", purpose="skrining", contact="@ali_valiyev", now=NOW)
    calls = ResolvingCalls(resolved=4242)
    tick(rec, calls, NOW)
    assert calls.asked == ["@ali_valiyev"] and calls.placed == [(4242, False, "skrining")]
    done = rec.db.get_scheduled_call(row["id"])
    assert (done["status"], done["tg_user_id"]) == ("done", 4242)


@pytest.mark.parametrize("err_name, text", [
    ("UsernameNotOccupiedError", "Telegramda topilmadi"),
    ("FloodWaitError", "vaqtincha chekladi"),
    ("PeerFloodError", "vaqtincha chekladi"),
])
def test_loop_explains_why_contact_unreachable(rec, err_name, text):
    row = schedule(rec, target="candidate", when="hozir", purpose="x", contact="@ghost_person", now=NOW)
    calls = ResolvingCalls(error=type(err_name, (Exception,), {})("x"))
    tick(rec, calls, NOW)
    assert calls.placed == []                                         # qo'ng'iroq qilinmadi
    assert rec.db.get_scheduled_call(row["id"])["status"] == "failed"  # qayta urinilmaydi
    assert len(rec.notes) == 1 and text in rec.notes[0]


def test_tg_error_result_maps_telegram_errors():
    def err(name, base=Exception):
        return type(name, (base,), {})("x")
    assert callsched.tg_error_result(err("UserPrivacyRestrictedError")) == "privacy"
    assert callsched.tg_error_result(err("FloodWaitError")) == "flood"
    assert callsched.tg_error_result(err("UserIsBlockedError")) == "blocked"
    assert callsched.tg_error_result(ValueError("No user has \"x\" as username")) == "not_found"
    assert callsched.tg_error_result(err("RPCError")) == "failed"


def _mgr(rec, play_error=None, resolver=None):
    from recruiter.voicecall import CallManager

    class Call:
        async def play(self, *a):
            if play_error:
                raise play_error

        async def record(self, *a):
            pass
    deps = SimpleNamespace(MediaStream=lambda *a: None, AudioParameters=lambda *a: None, CallConfig=lambda **k: None,
                           RecordStream=lambda *a: None, ExternalMedia=SimpleNamespace(AUDIO=1))
    mgr = CallManager(rec, None, deps=deps, live_factory=lambda *a: None, get_user=lambda _id: None,
                      settings_reader=lambda: {"live_calls": True, "live_model": "m", "live_max_minutes": 5},
                      resolver=resolver)
    mgr.call = Call()
    return mgr


def test_place_call_reports_privacy_block(rec):
    c = cand(rec)
    mgr = _mgr(rec, play_error=type("UserPrivacyRestrictedError", (Exception,), {})("x"))
    assert asyncio.run(mgr.place_call(555, owner=False, cand=c, purpose="x")) == "privacy"
    assert callsched.RESULT_TEXT["privacy"].startswith("bu odamning maxfiylik")


def test_resolve_user_by_contact(rec):
    async def resolver(c):
        return {"@person_one": SimpleNamespace(id=42), "@some_channel": SimpleNamespace(id=7, title="Kanal"),
                "@some_bot": SimpleNamespace(id=8, bot=True)}[c["external_id"]]
    mgr = _mgr(rec, resolver=resolver)
    assert asyncio.run(mgr.resolve_user({"external_id": "555"})) == 555
    assert asyncio.run(mgr.resolve_user({"external_id": "@person_one"})) == 42
    for ext in ("@some_channel", "@some_bot"):
        with pytest.raises(ValueError, match="shaxsiy Telegram akkaunti emas"):
            asyncio.run(mgr.resolve_user({"external_id": ext}))
    with pytest.raises(ValueError):
        asyncio.run(_mgr(rec).resolve_user({"external_id": "@person_one"}))


def test_first_contact_call_discloses_ai(rec):
    from recruiter import voicecall
    row = schedule(rec, target="candidate", when="bugun 15:00", purpose="x", contact="@new_person", now=NOW)
    fresh = rec.db.get_candidate(row["candidate_id"])
    conf = voicecall.live_config(rec, fresh, 5, owner=False, purpose="vakansiya")
    text = json.dumps(conf["system_instruction"], ensure_ascii=False)
    assert "sun'iy intellekt (AI) yordamchisi" in text and "BIRINCHI ALOQA" in text
    known = voicecall.live_config(rec, cand(rec), 5, owner=False, purpose="vakansiya")
    known_text = json.dumps(known["system_instruction"], ensure_ascii=False)
    assert "sun'iy intellekt (AI) yordamchisi" in known_text and "BIRINCHI ALOQA" not in known_text


def test_admin_schedules_call_to_unknown_person(rec):
    adm = rec.admin
    adm._owner = str(OWNER)
    ask = adm._calls_tool("schedule_call", {"target": "candidate", "candidate_id": None, "contact": None,
                                            "name": None, "when": "bugun 15:00", "purpose": "x"})
    assert "@username yoki telefon" in ask
    out = adm._calls_tool("schedule_call", {"target": "candidate", "candidate_id": None, "contact": "@ali_valiyev",
                                            "name": "Ali", "when": "ertaga 10:00", "purpose": "vakansiya"})
    assert "rejalashtirildi" in out and "yangi nomzod" in out
    schema = next(t for t in __import__("recruiter.admin", fromlist=["TOOLS"]).TOOLS if t["name"] == "schedule_call")
    assert {"contact", "name"} <= set(schema["input_schema"]["properties"])
