"""API tejash: kunlik chegara, javobsiz qoldirilgan xabar qayta yuborilmasligi, sourcing takrorlari (tarmoqsiz).

Ishga tushirish:  python -m pytest tests/test_savings.py -q
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import pricing, reports  # noqa: E402
from recruiter.budget import Budget, seconds_to_reset  # noqa: E402
from recruiter.config import load_config  # noqa: E402
from recruiter.core import Recruiter  # noqa: E402
from recruiter.db import DB  # noqa: E402
from recruiter.llm import LLM, LLMError, LLMQuotaError  # noqa: E402
from recruiter.settings import TEMPLATES_DIR, parse_budget  # noqa: E402
from recruiter.sourcer import Sourcer  # noqa: E402

CFG = load_config(TEMPLATES_DIR / "korporativ-sovgalar" / "config")
KEY = "A" * 39


def _db() -> DB:
    return DB(Path(tempfile.mkdtemp()) / "t.db")


# ------------------------------------------------------------------ kunlik chegara
def test_parse_budget():
    assert parse_budget("") == 0.0
    assert parse_budget(None) == 0.0
    assert parse_budget("2,5") == 2.5
    assert parse_budget(" 10 ") == 10.0
    assert parse_budget("-3") == 0.0
    assert parse_budget("abc") == 0.0
    assert parse_budget(10 ** 9) == 0.0


def test_seconds_to_reset():
    now = datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc)
    assert seconds_to_reset(now) == 3600
    assert seconds_to_reset(datetime(2026, 12, 16, 23, 59, 59, tzinfo=timezone.utc)) == 60


def test_budget_counts_todays_usage():
    db = _db()
    assert not Budget(db, 0).exceeded()                  # 0 — chegara yo'q
    db.add_usage("gemini-3.8-flash", "interview", 2_000_000, 200_000, 0, 0)
    spent = sum(pricing.row_cost(r) for r in db.usage_since(1))
    assert spent > 0.1
    assert Budget(db, 0.1).exceeded()
    assert not Budget(db, spent + 5).exceeded()


def test_llm_stops_when_budget_is_used_up():
    db = _db()
    llm = LLM("gemini-3.8-flash", "gemini-3.5-flash-lite", db, gemini_key=KEY, daily_budget=0.05)
    assert not llm.over_budget()
    db.add_usage("gemini-3.8-flash", "interview", 2_000_000, 200_000, 0, 0)
    llm.budget._at = -1e9                                  # keshni eskirtirish
    sent = []

    async def call():
        sent.append(1)
        return "ok"

    with pytest.raises(LLMQuotaError) as e:
        asyncio.run(llm._guard(call()))
    assert sent == []                                       # so'rov yuborilmadi
    assert "chegarasi" in str(e.value)
    assert llm.blocked() and llm.status()["kind"] == "quota"


def test_cost_summary_shows_budget_and_purposes():
    db = _db()
    db.add_usage("gemini-3.8-flash", "interview", 1_000_000, 100_000, 0, 0)
    db.add_usage("gemini-3.8-flash", "plan_step", 100_000, 10_000, 0, 0)
    c = reports.cost_summary(db, budget=0.5)
    assert c["budget"] == 0.5 and c["over_budget"]
    assert [p["purpose"] for p in c["by_purpose"]][:2] == ["interview", "plan_step"]
    assert reports.cost_summary(db)["over_budget"] is False


# ------------------------------------------------- javobsiz qoldirilgan xabar
def test_handled_message_is_not_unanswered():
    db = _db()
    rec = SimpleNamespace(db=db)
    c = db.create_candidate("telegram", 11, name="Vali")
    db.add_message(c["id"], "candidate", "rahmat")
    assert Recruiter.has_unanswered(rec, c["id"])
    last = db.last_message(c["id"])
    db.update_candidate(c["id"], progress={"handled_msg": last["id"]})   # AI javob bermaslikni tanladi
    assert not Recruiter.has_unanswered(rec, c["id"])
    db.add_message(c["id"], "candidate", "yana savol")                     # yangi xabar — yana javob kerak
    assert Recruiter.has_unanswered(rec, c["id"])


def test_recover_retries_at_most_every_30_minutes(monkeypatch):
    from recruiter import scheduler as sched
    db = _db()
    c = db.create_candidate("telegram", 12, name="Gul")
    db.add_message(c["id"], "candidate", "salom")
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    db.conn.execute("UPDATE candidates SET last_candidate_at=? WHERE id=?", (old, c["id"]))
    db.conn.commit()
    calls = []

    async def process(cid):
        calls.append(cid)
        raise RuntimeError("telegram yetkazmadi")           # xato boshqa nomzodlarni to'xtatmasin

    rec = SimpleNamespace(db=db, should_reply=lambda cand: True, process=process,
                          llm=SimpleNamespace(blocked=lambda: False))
    rec.has_unanswered = lambda cid, cand=None: Recruiter.has_unanswered(rec, cid, cand)
    s = sched.Scheduler.__new__(sched.Scheduler)
    s.rec = rec
    s.telegram = SimpleNamespace(is_busy=lambda cid: False)
    asyncio.run(s._recover_unanswered())
    asyncio.run(s._recover_unanswered())                    # keyingi daqiqa — qayta chaqirilmaydi
    assert calls == [c["id"]]


# ------------------------------------------------------------------ sourcing
class CountingLLM:
    def __init__(self):
        self.calls = 0

    async def parse(self, **_kw):
        self.calls += 1
        raise LLMError("sinov")


def test_sourcer_skips_repeats_and_known_authors():
    db = _db()
    llm = CountingLLM()
    src = Sourcer(CFG, db, llm)  # type: ignore[arg-type]
    kw = (CFG.sources.keywords or ["ish qidiryapman"])[0]
    text = f"Assalomu alaykum, {kw}. Tajribam 3 yil, Toshkentdaman, telefonim bor."

    def check(msg_id, body=text, **kw2):
        return asyncio.run(src.check_post(chat_title="Ish", chat_id=-100, msg_id=msg_id, text=body, **kw2))

    check(1)
    assert llm.calls == 1
    check(2, body=text.upper() + "  ")                       # boshqa guruhga tarqatilgan xuddi shu post
    assert llm.calls == 1
    db.create_candidate("telegram", 555, name="Ali")
    check(3, body=text + " Yangi.", author_id=555)           # muallif allaqachon nomzod
    assert llm.calls == 1
    check(4, body=text + " Boshqa.", author_id=556)
    assert llm.calls == 2
