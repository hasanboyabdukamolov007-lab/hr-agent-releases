"""2.5.0: tezlik, aniqlik va tejash yangiliklari (tarmoqsiz, AI chaqirilmaydi).

Ishga tushirish:  python -m pytest tests/test_v250.py -q
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from recruiter import media, reports, upkeep  # noqa: E402
from recruiter.config import load_config  # noqa: E402
from recruiter.core import Recruiter  # noqa: E402
from recruiter.db import DB  # noqa: E402
from recruiter.evaluator import LOW_CONFIDENCE_REASON, UNKNOWN_FACTOR, compute_score  # noqa: E402
from recruiter.gemini import repair_json  # noqa: E402
from recruiter.interviewer import HISTORY_WINDOW, Interviewer, TurnResult  # noqa: E402
from recruiter.schemas import CriterionScore, EvaluationOut, FileDigest, KnockoutCheck, TestScore  # noqa: E402
from recruiter.settings import TEMPLATES_DIR, load_settings  # noqa: E402

CFG = load_config(TEMPLATES_DIR / "korporativ-sovgalar" / "config")


def _db() -> DB:
    return DB(Path(tempfile.mkdtemp()) / "t.db")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


@pytest.fixture()
def make_rec(monkeypatch, tmp_path):
    from recruiter.settings import create_workspace

    def make() -> Recruiter:
        monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
        slug = f"v250-{uuid.uuid4().hex[:8]}"
        create_workspace(slug, template="gift-master")
        data = tmp_path / slug
        data.mkdir()
        return Recruiter.create(replace(load_settings(slug), data_dir=data))
    return make


# ------------------------------------------------------------- 1. baza indekslari
def test_indexes_and_pragmas():
    db = _db()
    names = {r["name"] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_cand_updated", "ix_cand_phone", "ix_cand_channel_last", "ix_events_cand", "ix_sched_status"} <= names
    assert int(db.conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5000


# ------------------------------------------------------- 2. fon vazifasi filtrlari
def test_prefilters_pick_only_relevant_candidates():
    db = _db()
    now = datetime.now(timezone.utc)
    a = db.create_candidate("telegram", 1, name="A")
    db.add_message(a["id"], "candidate", "salom")            # javobsiz
    b = db.create_candidate("telegram", 2, name="B")
    db.add_message(b["id"], "candidate", "salom")
    db.add_message(b["id"], "agent", "assalomu alaykum")     # javob berilgan
    db.conn.execute("UPDATE candidates SET last_candidate_at=?, last_agent_at=? WHERE id=?",
                    (_iso(now - timedelta(minutes=5)), _iso(now - timedelta(minutes=4)), b["id"]))
    db.conn.commit()
    c = db.create_candidate("telegram", 3, name="C", ai_paused=True)
    db.add_message(c["id"], "candidate", "salom")            # AI to'xtatilgan
    ids = {x["id"] for x in db.candidates_maybe_unanswered("telegram")}
    assert a["id"] in ids and b["id"] not in ids and c["id"] not in ids

    db.update_candidate(a["id"], vacancy="haydovchi", progress={"eval_pending": True})
    assert [x["id"] for x in db.candidates_eval_pending()] == [a["id"]]

    old = _iso(now - timedelta(hours=30))
    db.conn.execute("UPDATE candidates SET stage='screening', last_agent_at=? WHERE id=?", (old, b["id"]))
    db.conn.commit()
    idle = [x["id"] for x in db.candidates_idle(["screening"], now - timedelta(hours=24))]
    assert idle == [b["id"]]
    assert db.candidates_idle(["screening"], now - timedelta(hours=40)) == []


# ------------------------------------------------- 3. suhbat tarixi oynasi
def test_history_window_trims_old_messages():
    db = _db()
    iv = Interviewer(CFG, db, SimpleNamespace())
    c = db.create_candidate("simulator", "s1", name="Ali")
    for i in range(HISTORY_WINDOW + 20):
        db.add_message(c["id"], "candidate" if i % 2 == 0 else "agent", f"xabar {i}")
    full = iv.history(c["id"])
    short = iv.history(c["id"], HISTORY_WINDOW)
    assert len(full) == HISTORY_WINDOW + 20
    assert short[0]["role"] == "user" and "qisqartirildi" in short[0]["content"]
    assert short[-1] == full[-1]
    assert sum(len(m["content"]) for m in short) < sum(len(m["content"]) for m in full)
    # qisqa suhbat o'zgarmaydi
    c2 = db.create_candidate("simulator", "s2", name="Vali")
    db.add_message(c2["id"], "candidate", "salom")
    assert iv.history(c2["id"], HISTORY_WINDOW) == iv.history(c2["id"])


# ------------------------------------------------- 4. fayl va ovoz keshi
class DigestLLM:
    def __init__(self, db):
        self.db, self.calls = db, 0

    async def parse(self, **_kw):
        self.calls += 1
        return FileDigest(is_resume=True, text="5 yil haydovchi")


def test_file_digest_is_cached_by_content():
    db = _db()
    llm = DigestLLM(db)
    d = Path(tempfile.mkdtemp())
    (d / "a.txt").write_text("Rezyume: haydovchi", encoding="utf-8")
    (d / "b.txt").write_text("Rezyume: haydovchi", encoding="utf-8")
    first = asyncio.run(media.digest_file(llm, d / "a.txt", "a.txt"))
    second = asyncio.run(media.digest_file(llm, d / "b.txt", "nusxa.txt"))
    assert llm.calls == 1
    assert "a.txt" in first and "nusxa.txt" in second and "5 yil haydovchi" in second


def test_transcription_is_cached(monkeypatch):
    db = _db()
    calls = []

    async def fake_gemini(settings, path, db=None):
        calls.append(path)
        return "salom, men haydovchiman"

    monkeypatch.setattr(media, "_gemini", fake_gemini)
    monkeypatch.setattr(media, "transcriber_mode", lambda s: "gemini")
    monkeypatch.setattr(media, "over_budget", lambda s, d: False)
    p = Path(tempfile.mkdtemp()) / "v.ogg"
    p.write_bytes(b"OggS-sinov")
    s = SimpleNamespace()
    assert asyncio.run(media.transcribe(s, p, db)) == "salom, men haydovchiman"
    assert asyncio.run(media.transcribe(s, p, db)) == "salom, men haydovchiman"
    assert len(calls) == 1


# -------------------------------------- 5. yuborilmay qolgan javob — AI'siz qayta
def test_failed_delivery_is_resent_without_ai(make_rec):
    rec = make_rec()
    c = rec.db.create_candidate("telegram", 77, name="Gul", stage="screening")
    rec.db.add_message(c["id"], "candidate", "maosh qancha?")
    ai_calls, sent = [], []
    fail = {"n": 1}

    async def respond(cand, voice=False):
        ai_calls.append(1)
        return TurnResult(reply="Maosh 5 mln so'm.", status="continue", stage="screening", finished=False)

    async def sender(cand, text):
        if fail["n"]:
            fail["n"] -= 1
            raise ConnectionError("tarmoq uzildi")
        sent.append(text)
        return "1"

    rec.interviewer.respond = respond   # type: ignore[assignment]
    rec.senders["telegram"] = sender
    with pytest.raises(ConnectionError):
        asyncio.run(rec.process(c["id"]))
    assert rec.has_unanswered(c["id"])
    assert rec.db.get_candidate(c["id"])["progress"]["pending_reply"]["text"] == "Maosh 5 mln so'm."
    assert asyncio.run(rec.process(c["id"])) == "Maosh 5 mln so'm."
    assert ai_calls == [1] and sent == ["Maosh 5 mln so'm."]
    assert "pending_reply" not in rec.db.get_candidate(c["id"])["progress"]
    assert not rec.has_unanswered(c["id"])


def test_telegram_send_retry_on_connection_error():
    from recruiter import telegram_agent as ta
    n = {"i": 0}

    async def send():
        n["i"] += 1
        if n["i"] < 3:
            raise ConnectionError("uzildi")
        return ["ok"]

    assert asyncio.run(ta._with_retry(send, delay=0)) == ["ok"] and n["i"] == 3

    async def timeout():
        n["i"] += 1
        raise TimeoutError

    n["i"] = 0
    with pytest.raises(TimeoutError):
        asyncio.run(ta._with_retry(timeout, delay=0))
    assert n["i"] == 1                  # kutish tugasa qayta yuborilmaydi (ikki marta ketmasin)


# --------------------------------------------- 6–7. baholash aniqligi
def _eval(v, score: int, evidence: str, confidence: str = "high") -> EvaluationOut:
    return EvaluationOut(
        knockouts=[KnockoutCheck(id=m.id, status="pass", evidence="ha") for m in CFG.must_haves(v)],
        criteria=[CriterionScore(id=c.id, score=score, evidence=evidence, comment="") for c in v.criteria],
        tests=[TestScore(question_id=t.id, score=5, comment="") for t in v.test],
        strengths=[], risks=[], missing_info=[], salary_expectation="", experience_summary="", summary="",
        interview_questions=[], recommendation="shortlist", confidence=confidence)


def test_score_without_evidence_is_not_inflated():
    v = CFG.vacancies["haydovchi"]
    proven = compute_score(CFG, v, _eval(v, 5, "10 yil yuk mashinasida ishladim"))
    unproven = compute_score(CFG, v, _eval(v, 5, "  "))
    assert proven.criteria_pct == 100
    assert unproven.criteria_pct == pytest.approx(100 * UNKNOWN_FACTOR, abs=0.2)
    assert all(c.get("unproven") for c in unproven.criteria)
    assert any("Dalilsiz" in r for r in unproven.reasons)
    low = compute_score(CFG, v, _eval(v, 1, ""))      # past ball dalilsiz ham o'zgarmaydi
    assert low.criteria_pct == pytest.approx(20, abs=0.2) and not any(c.get("unproven") for c in low.criteria)


def test_low_confidence_shortlist_is_flagged(make_rec):
    rec = make_rec()
    v = rec.cfg.vacancies.get("haydovchi") or next(iter(rec.cfg.vacancies.values()))
    c = rec.db.create_candidate("simulator", "e1", name="Ali", vacancy=v.slug, stage="screening")
    rec.db.add_message(c["id"], "candidate", "tajribam bor")

    async def parse(**_kw):
        return _eval(v, 5, "o'zi aytdi", confidence="low")

    rec.evaluator.llm = SimpleNamespace(parse=parse, model="sinov")
    out = asyncio.run(rec.evaluator.evaluate(c["id"]))
    assert out["verdict"] == "shortlisted"
    assert LOW_CONFIDENCE_REASON in out["data"]["reasons"]


# ----------------------------------------------------- 8. takroriy nomzod
def test_duplicate_by_phone_flagged_once(make_rec):
    rec = make_rec()
    notes = []

    async def notifier(text, files):
        notes.append(text)

    rec.notifiers.append(notifier)
    a = rec.db.create_candidate("telegram", 1, name="Ali", phone="+998901234567")
    b = rec.db.create_candidate("telegram", 2, name="Ali 2", phone="+998901234567")
    assert asyncio.run(rec.check_duplicate(b["id"]))["id"] == a["id"]
    assert asyncio.run(rec.check_duplicate(b["id"])) is None          # ikkinchi marta xabar berilmaydi
    assert len(notes) == 1 and "Takroriy" in notes[0]
    assert rec.db.get_candidate(b["id"])["progress"]["duplicate_of"] == a["id"]
    from recruiter.web.app import _row
    assert _row(rec.db.get_candidate(b["id"]))["duplicate_of"] == a["id"]
    c = rec.db.create_candidate("telegram", 3, name="Boshqa", phone="+998901111111")
    assert asyncio.run(rec.check_duplicate(c["id"])) is None


# ------------------------------------------------------- 9. JSON tuzatish
def test_repair_json():
    assert repair_json('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert repair_json('Mana javob: {"a": {"b": 2}} tamom') == '{"a": {"b": 2}}'
    assert repair_json("javob yo'q") is None
    assert repair_json("") is None


# ---------------------------------------------- 10. Telegram kontaktdan telefon
def test_own_contact_sets_phone_without_ai(make_rec):
    from recruiter.telegram_agent import TelegramAgent
    rec = make_rec()
    rec.settings = replace(rec.settings, tg_api_id=1, tg_api_hash="x")
    tg = TelegramAgent(rec)
    c = rec.db.create_candidate("telegram", 501, name="Ali")
    out = asyncio.run(tg._own_contact(c, "90 123 45 67"))
    assert out["phone"].endswith("901234567")
    assert out["profile"]["phone"]["value"] == out["phone"]


# -------------------------------------------------- 11. samaradorlik ko'rsatkichlari
def test_metrics_funnel_and_reply_time():
    db = _db()
    now = datetime.now(timezone.utc)
    a = db.create_candidate("telegram", 1, name="A", source="post:kanal1")
    db.set_stage(a["id"], "shortlisted")
    b = db.create_candidate("telegram", 2, name="B", source="inbound")
    db.set_stage(b["id"], "screening")
    db.create_candidate("telegram", 3, name="Lead", stage="lead")
    t0 = now - timedelta(minutes=10)
    for cid, role, dt in ((a["id"], "candidate", t0), (a["id"], "agent", t0 + timedelta(seconds=40)),
                          (b["id"], "candidate", t0), (b["id"], "agent", t0 + timedelta(seconds=80))):
        db.conn.execute("INSERT INTO messages (candidate_id, role, text, kind, created_at) VALUES (?,?,?,?,?)",
                        (cid, role, "x", "text", _iso(dt)))
    db.conn.commit()
    db.add_evaluation(a["id"], "haydovchi", 80, 80, None, "shortlisted", {}, "sinov")
    m = reports.metrics(db, 30)
    assert m["funnel"] == {"came": 2, "talked": 2, "evaluated": 1, "shortlisted": 1, "hired": 0}
    assert m["reply_median_sec"] == 60
    assert m["shortlist_rate"] == 50.0
    assert m["sources"][0]["source"] == "post:kanal1" and m["sources"][0]["good"] == 1
    text = reports.metrics_text(db, 7)
    assert "kelgan 2" in text and "60 soniya" in text
    assert reports.metrics_text(_db(), 7) == ""


# ------------------------------------------- 12–13. nazorat va zaxira nusxa
def test_scheduler_heartbeat_state():
    db = _db()
    assert upkeep.scheduler_state(db)["ok"] is None
    upkeep.heartbeat(db)
    assert upkeep.scheduler_state(db)["ok"] is True
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    assert upkeep.scheduler_state(db, now=later)["ok"] is False


def test_daily_backup_keeps_last_seven():
    db = _db()
    db.create_candidate("telegram", 1, full_name="Ali")
    data = Path(tempfile.mkdtemp())
    for d in range(1, 10):
        assert upkeep.daily_backup(db, data, today=f"2026-12-{d:02d}") is not None
    assert upkeep.daily_backup(db, data, today="2026-12-09") is None       # bugungisi bor
    files = sorted(p.name for p in upkeep.backups_dir(data).glob("*.db"))
    assert len(files) == 7 and files[-1] == "recruiter-2026-12-09.db" and files[0] == "recruiter-2026-12-03.db"
    copy = DB(upkeep.backups_dir(data) / files[-1])
    assert copy.find_candidate("telegram", 1)["full_name"] == "Ali"


def test_agent_status_reports_scheduler(make_rec):
    rec = make_rec()
    from recruiter.runtime import Agent
    ag = Agent.__new__(Agent)
    ag.rec, ag.tg_state, ag.tg_error, ag.tg_me = rec, "off", "", {}
    st = ag.status()
    assert "scheduler_ok" in st and st["scheduler_ok"] is None
