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
    assert {d["name"] for t in cand_cfg["tools"] for d in t["function_declarations"]} == {"end_call"}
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

        def __init__(self, *_a):
            pass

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
        await tg.stop()
        assert tg._call_loop is None
    asyncio.run(main())
