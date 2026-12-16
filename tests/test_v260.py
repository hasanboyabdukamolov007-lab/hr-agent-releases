"""2.6.0: halol saralash, muddatlar, oflayn suhbat va e'lon kanallari (tarmoqsiz, AI chaqirilmaydi).

Ishga tushirish:  python -m pytest tests/test_v260.py -q
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from recruiter import adplace, discipline, integrity, interviews  # noqa: E402
from recruiter.db import parse_iso  # noqa: E402
from recruiter.schemas import AdReply, InterviewTurn  # noqa: E402
from recruiter.textutil import local_tz  # noqa: E402

OWNER = 777


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def rec(monkeypatch, tmp_path):
    from recruiter.core import Recruiter
    from recruiter.settings import create_workspace, load_settings
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
    slug = f"v260-{uuid.uuid4().hex[:8]}"
    create_workspace(slug, template="gift-master")
    (tmp_path / "data").mkdir()
    r = Recruiter.create(replace(load_settings(slug), data_dir=tmp_path / "data", tg_owner_ids=[OWNER]))
    r.notes, r.sent = [], []

    async def note(text, files=None):
        r.notes.append(text)
    monkeypatch.setattr(r, "notify", note)

    async def sender(cand, text, voice=False):
        r.sent.append(text)
        return (None, False) if voice else None
    r.senders["telegram"] = sender
    return r


def local(cfg, y, mo, d, h, mi=0) -> datetime:
    """Kompaniya mahalliy vaqti → UTC."""
    return datetime(y, mo, d, h, mi, tzinfo=local_tz(cfg.company.utc_offset_hours)).astimezone(timezone.utc)


def fmt_local(cfg, dt: datetime) -> str:
    return dt.astimezone(local_tz(cfg.company.utc_offset_hours)).strftime("%Y-%m-%d %H:%M")


def turn(**kw) -> InterviewTurn:
    base = dict(reply="ok", language="uz_latn", vacancy=None, facts=[], covered=[], test_asked=[], test_answers=[],
                status="continue", hr_note="", form_status="none", ext_results=[], off_topic=False)
    base.update(kw)
    return InterviewTurn(**base)


def cand(rec, stage="screening", ext="1", **kw) -> dict:
    v = next(iter(rec.cfg.open_vacancies()))
    return rec.db.create_candidate("telegram", ext, full_name=kw.pop("name", "Ali Valiyev"), vacancy=v.slug,
                                   stage=stage, **kw)


# ================================================================== 1. muddatlar va intizom belgilari
def test_default_deadline_is_six_hours_and_night_moves_to_morning(rec):
    cfg = rec.cfg
    n = local(cfg, 2026, 12, 21, 10)
    d = discipline.open_item({}, "form", cfg, now=n)
    assert parse_iso(d["due"]) == n + timedelta(hours=6) and d["reason"] == "" and d["status"] == "pending"
    late = local(cfg, 2026, 12, 21, 19)                  # 19:00 + 6 soat = tun → ertasi 10:00
    d = discipline.open_item({}, "tests", cfg, now=late)
    assert parse_iso(d["due"]) == local(cfg, 2026, 12, 22, 10) and d["reason"] == "tun vaqti"
    assert discipline.open_item({}, "boshqa", cfg, now=n) is None
    cfg.company.screening.deadlines = False
    assert discipline.open_item({}, "form", cfg, now=n) is None


def test_agreed_deadline_is_capped_without_reason_and_up_to_three_days_with_reason(rec):
    cfg = rec.cfg
    n = local(cfg, 2026, 12, 21, 10)
    far = fmt_local(cfg, n + timedelta(days=5))
    d = discipline.open_item({}, "form", cfg, agreed=far, now=n)
    assert parse_iso(d["due"]) == n + timedelta(hours=6)            # sababsiz — 6 soatdan oshmaydi
    d = discipline.open_item({}, "form", cfg, agreed=far, reason="ertaga safardaman", now=n)
    assert parse_iso(d["due"]) == n + timedelta(days=3) and d["reason"] == "ertaga safardaman"
    soon = fmt_local(cfg, n + timedelta(minutes=5))
    d = discipline.open_item({}, "form", cfg, agreed=soon, now=n)
    assert parse_iso(d["due"]) == n + discipline.MIN_AHEAD


def test_warned_extension_is_not_a_minus_and_on_time_is_punctual(rec):
    cfg = rec.cfg
    n = local(cfg, 2026, 12, 21, 10)
    prog: dict = {}
    discipline.open_item(prog, "form", cfg, now=n)
    assert prog["dl_next"] == prog["deadlines"]["form"]["due"]
    later = n + timedelta(hours=3)
    d = discipline.extend(prog, "form", cfg, fmt_local(cfg, n + timedelta(hours=26)), "ishdaman", now=later)
    assert d["warned"] and not d.get("broken") and d["ext"] == 1
    discipline.complete(prog, "form", now=n + timedelta(hours=20))
    assert discipline.marks(prog)["punctual"] and "dl_next" not in prog
    delta, why = discipline.score_delta(cfg, prog)
    assert delta == cfg.company.screening.punctual_bonus and "Punktual" in why[0]
    assert discipline.badge(prog) == "✅ punktual"
    assert "oldindan ogohlantirib" in discipline.summary(cfg, prog)


def test_missed_deadline_gives_one_minus(rec):
    cfg = rec.cfg
    n = local(cfg, 2026, 12, 21, 10)
    prog: dict = {}
    discipline.open_item(prog, "tests", cfg, now=n)
    after = n + timedelta(hours=7)
    assert discipline.overdue(prog, n + timedelta(hours=6, minutes=5)) == []   # imtiyoz vaqti
    assert discipline.overdue(prog, after) == ["tests"]
    assert discipline.mark_missed(prog, "tests", after) and not discipline.mark_missed(prog, "tests", after)
    assert discipline.overdue(prog, after) == [] and "dl_next" not in prog
    # muddat o'tgandan keyin uzaytirish — minus qoladi
    d = discipline.extend(prog, "tests", cfg, fmt_local(cfg, after + timedelta(hours=3)), now=after)
    assert d["broken"] and not d.get("warned")
    discipline.complete(prog, "tests", now=after + timedelta(hours=1))
    delta, why = discipline.score_delta(cfg, prog)
    assert delta == -cfg.company.screening.late_penalty and "Va'daga xilof" in why[0]
    assert discipline.badge(prog).startswith("⚠️ va'daga xilof")


def test_late_completion_is_broken(rec):
    cfg = rec.cfg
    n = local(cfg, 2026, 12, 21, 10)
    prog: dict = {}
    discipline.open_item(prog, "form", cfg, now=n)
    d = discipline.complete(prog, "form", now=n + timedelta(hours=8))
    assert d["on_time"] is False and d["broken"]
    assert discipline.complete(prog, "form", now=n) is None            # ikkinchi marta o'zgarmaydi


def test_missed_text_languages(rec):
    due = local(rec.cfg, 2026, 12, 21, 16).isoformat()
    assert "Anketa uchun kelishilgan muddat (21.12.2026 16:00)" in discipline.missed_text(rec.cfg, "form", due,
                                                                                             "uz_latn")
    assert "онлайн-тесты" in discipline.missed_text(rec.cfg, "tests", due, "ru")
    assert discipline.missed_text(rec.cfg, "form", due, "xx").startswith("Assalomu alaykum")


# ================================================================== 2. halollik belgilari
def test_ai_markers():
    assert "albatta" in integrity.ai_markers("Albatta! Men bu ishni yaxshi bilaman.")
    assert any("markdown" in m for m in integrity.ai_markers("**Tajriba:** 5 yil\n## Ko'nikmalar"))
    assert integrity.ai_markers("5 yil haydovchi bo'lib ishlaganman") == []


def test_test_results_too_fast_without_proof_and_high_iq(rec):
    c = cand(rec)
    prog = {"deadlines": {"tests": {"asked_at": (datetime.now(timezone.utc) - timedelta(minutes=3))
                                    .isoformat(timespec="seconds"), "status": "pending"}}}
    rec.db.add_message(c["id"], "candidate", "IQ 145 chiqdi, INTJ")
    integrity.check_results(rec.cfg, rec.db, c["id"], prog, {"mensa_iq": "145", "personality_16p": "INTJ"})
    kinds = {(f["kind"], f["tid"]) for f in prog["integrity"]["flags"]}
    assert ("too_fast", "mensa_iq") in kinds and ("too_fast", "personality_16p") in kinds
    assert ("no_proof", "mensa_iq") in kinds and ("high_iq", "mensa_iq") in kinds
    assert integrity.needs_verification(prog) and integrity.unverified_tests(prog) == {"mensa_iq", "personality_16p"}
    n = len(prog["integrity"]["flags"])
    integrity.check_results(rec.cfg, rec.db, c["id"], prog, {"mensa_iq": "145"})
    assert len(prog["integrity"]["flags"]) == n                       # bir xil belgi takrorlanmaydi
    prog["integrity"]["verify_asked"] = "x"
    assert not integrity.needs_verification(prog)


def test_proof_and_normal_speed_raise_no_flags(rec):
    c = cand(rec)
    prog = {"ext_asked_at": (datetime.now(timezone.utc) - timedelta(minutes=40)).isoformat(timespec="seconds")}
    rec.db.add_message(c["id"], "candidate", "natija: https://www.mensa.org/result/123 — 118")
    integrity.check_results(rec.cfg, rec.db, c["id"], prog, {"mensa_iq": "118"})
    assert not (prog.get("integrity") or {}).get("flags")
    rec.cfg.company.screening.honesty_check = False
    integrity.check_results(rec.cfg, rec.db, c["id"], {}, {"mensa_iq": "150"})


def test_long_answer_typed_too_fast_is_flagged(rec):
    c = cand(rec)
    rec.db.add_message(c["id"], "agent", "Tajribangiz haqida yozing")
    rec.db.add_message(c["id"], "candidate", "Albatta! **Tajriba:** " + "men ko'p yillar ishladim. " * 15)
    prog: dict = {}
    integrity.check_message(rec.cfg, rec.db, c["id"], prog)
    kinds = {f["kind"] for f in prog["integrity"]["flags"]}
    assert {"ai_style", "fast_typing"} <= kinds
    seen = prog["integ_seen"]
    integrity.check_message(rec.cfg, rec.db, c["id"], prog)          # o'sha xabar qayta tekshirilmaydi
    assert prog["integ_seen"] == seen


# ================================================================== 3. halol baholash
def _eval(v, cfg, integrity_mark="ok", notes=""):
    from recruiter.schemas import CriterionScore, EvaluationOut, KnockoutCheck, TestScore
    return EvaluationOut(
        knockouts=[KnockoutCheck(id=m.id, status="pass", evidence="ha") for m in cfg.must_haves(v)],
        criteria=[CriterionScore(id=c.id, score=4, evidence="5 yil tajriba", comment="") for c in v.criteria],
        tests=[TestScore(question_id=t.id, score=4, comment="") for t in v.test],
        strengths=[], risks=[], missing_info=[], salary_expectation="", experience_summary="", summary="",
        interview_questions=[], recommendation="shortlist", confidence="high", integrity=integrity_mark,
        integrity_notes=notes)


def _evaluate(rec, mark, ext, prog=None):
    v = next(iter(rec.cfg.open_vacancies()))
    c = rec.db.create_candidate("simulator", ext, name="Ali", vacancy=v.slug, stage="screening",
                                progress=prog or {})
    rec.db.add_message(c["id"], "candidate", "tajribam bor")

    async def parse(**_kw):
        return _eval(v, rec.cfg, mark, "testni 3 daqiqada yechdi")
    rec.evaluator.llm = SimpleNamespace(parse=parse, model="sinov")
    return run(rec.evaluator.evaluate(c["id"]))


def test_integrity_and_discipline_change_score_and_verdict(rec):
    rec.cfg.company.screening.tests_enabled = False
    ok = _evaluate(rec, "ok", "a")
    doubt = _evaluate(rec, "doubtful", "b")
    dis = _evaluate(rec, "dishonest", "c")
    assert round(ok["total"] - doubt["total"], 1) == 5
    assert round(ok["total"] - dis["total"], 1) == 15
    assert dis["verdict"] != "shortlisted"
    assert any("Halollik buzilgan" in r for r in dis["data"]["reasons"])
    assert any("Halollik shubhali" in r for r in doubt["data"]["reasons"])
    broken = {"deadlines": {"form": {"status": "done", "broken": True, "due": "2026-12-01T00:00:00+00:00"}}}
    late = _evaluate(rec, "ok", "d", broken)
    assert round(ok["total"] - late["total"], 1) == rec.cfg.company.screening.late_penalty
    assert any("Va'daga xilof" in r for r in late["data"]["reasons"])


# ================================================================== 4. suhbatdoshning javoblari
def test_apply_extends_open_deadline_with_reason(rec):
    c = cand(rec)
    prog: dict = {"flow2": True, "ext_asked": True,
                  "ext_asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    discipline.open_item(prog, "tests", rec.cfg)
    c = rec.db.update_candidate(c["id"], progress=prog)
    plan = rec.interviewer.plan(c)
    assert plan.phase == "ext_tests"
    until = fmt_local(rec.cfg, datetime.now(timezone.utc) + timedelta(hours=30))
    rec.interviewer.apply(c, plan, turn(deadline_until=until, deadline_reason="ishdan kech qaytaman"))
    d = rec.db.get_candidate(c["id"])["progress"]["deadlines"]["tests"]
    assert d["warned"] and d["reason"] == "ishdan kech qaytaman" and d["ext"] == 1 and not d.get("broken")


def test_apply_interview_answer_alerts_once(rec):
    c = cand(rec, stage="interview")
    prog: dict = {}
    interviews.set_interview(rec.cfg, prog, datetime.now(timezone.utc) + timedelta(days=2))
    c = rec.db.update_candidate(c["id"], progress=prog)
    plan = rec.interviewer.plan(c)
    res = rec.interviewer.apply(c, plan, turn(interview_answer="reschedule", interview_alt="payshanba 10:00"))
    assert res.alert == "interview_reschedule"
    c = rec.db.get_candidate(c["id"])
    iv = c["progress"]["interview"]
    assert iv["cand"] == "reschedule" and iv["alt"] == "payshanba 10:00"
    res = rec.interviewer.apply(c, rec.interviewer.plan(c), turn(interview_answer="reschedule",
                                                                 interview_alt="payshanba 10:00"))
    assert res.alert == ""
    assert "boshqa vaqt so'radi" in interviews.answer_message(rec.cfg, c, iv)


# ================================================================== 5. baza va fon tekshiruvi
def test_candidates_json_due(rec):
    n = datetime.now(timezone.utc)
    a = cand(rec, ext="1", progress={"dl_next": (n - timedelta(minutes=1)).isoformat(timespec="seconds")})
    cand(rec, ext="2", progress={"dl_next": (n + timedelta(hours=1)).isoformat(timespec="seconds")})
    cand(rec, ext="3")
    assert [c["id"] for c in rec.db.candidates_json_due("$.dl_next", n)] == [a["id"]]
    with pytest.raises(ValueError):
        rec.db.candidates_json_due("$.x') OR 1=1 --", n)


def test_scheduler_marks_missed_deadline_and_reminds_once(rec):
    from recruiter.scheduler import Scheduler
    cfg = rec.cfg
    n = local(cfg, 2026, 12, 21, 12)
    prog: dict = {}
    discipline.open_item(prog, "form", cfg, now=n - timedelta(hours=8))
    c = cand(rec, progress=prog)
    s = Scheduler(rec)
    run(s._deadlines(now=n))
    c = rec.db.get_candidate(c["id"])
    assert c["progress"]["deadlines"]["form"]["broken"] and "dl_next" not in c["progress"]
    assert len(rec.sent) == 1 and "muddat" in rec.sent[0]
    run(s._deadlines(now=n + timedelta(minutes=5)))
    assert len(rec.sent) == 1
    night = cand(rec, ext="9", progress=discipline.open_item({}, "form", cfg, now=n) and
                 {"deadlines": {"form": {"due": (n - timedelta(hours=1)).isoformat(), "status": "pending"}},
                  "dl_next": (n - timedelta(hours=1)).isoformat()})
    run(s._deadlines(now=local(cfg, 2026, 12, 21, 23)))             # tunda yozilmaydi
    assert not rec.db.get_candidate(night["id"])["progress"]["deadlines"]["form"].get("broken")


# ================================================================== 6. oflayn suhbat va eslatmalar
def test_remind_at_rules():
    n = datetime(2026, 12, 21, 6, tzinfo=timezone.utc)
    assert interviews.remind_at(n + timedelta(days=2), n) == (n + timedelta(days=1), "day")
    assert interviews.remind_at(n + timedelta(hours=10), n) == (n + timedelta(hours=7), "short")
    assert interviews.remind_at(n + timedelta(hours=2), n) == (None, "")


def test_suhbat_command_sets_time_invites_and_reminds_both(rec, monkeypatch):
    from recruiter.llm import LLMError

    async def respond(*_a, **_kw):
        raise LLMError("sinov")
    monkeypatch.setattr(rec.interviewer, "respond", respond)
    c = cand(rec, stage="shortlisted")
    assert run(interviews.command(rec, "/suhbat")) == interviews.USAGE
    assert "topilmadi" in run(interviews.command(rec, "/suhbat 999 ertaga 15:00"))
    past = run(interviews.command(rec, f"/suhbat {c['id']} 01.01.2020 10:00"))
    assert not past.startswith("✅") and rec.sent == []
    day3 = (datetime.now(timezone.utc) + timedelta(days=3)).astimezone(local_tz(rec.cfg.company.utc_offset_hours))
    out = run(interviews.command(rec, f"/suhbat {c['id']} {day3:%d.%m.%Y} 15:00", by="head_hr"))
    assert out.startswith("✅") and "1 kun oldin" in out
    c = rec.db.get_candidate(c["id"])
    iv = c["progress"]["interview"]
    assert c["stage"] == "interview" and iv["by"] == "head_hr" and iv["remind_kind"] == "day" and iv["cand"] == "pending"
    assert rec.sent and "suhbat" in rec.sent[-1].lower()
    assert iv["label"] in interviews.list_text(rec)

    # eslatma vaqti keldi — nomzodga ham, bosh HR'ga ham (kontakt yo'q → rahbarga)
    rem = parse_iso(iv["remind_at"])
    day = rem.astimezone(local_tz(rec.cfg.company.utc_offset_hours)).replace(hour=12).astimezone(timezone.utc)
    before = len(rec.sent)
    sent = run(interviews.send_reminders(rec, now=max(rem, day) + timedelta(minutes=1)))
    assert sent == 2 and len(rec.sent) == before + 1 and "Eslatma" in rec.sent[-1]
    assert any("⏰ Eslatma" in x for x in rec.notes)
    assert run(interviews.send_reminders(rec, now=max(rem, day) + timedelta(minutes=2))) == 0


def test_reminders_wait_for_morning_and_go_to_head_hr(rec):
    cfg = rec.cfg
    got = []

    async def head(text):
        got.append(text)
        return True
    rec.head_hr_sender = head
    cfg.company.screening.head_hr_contact = "@bosh_hr"
    c = cand(rec, stage="interview")
    prog: dict = {}
    interviews.set_interview(cfg, prog, local(cfg, 2026, 12, 23, 15), now=local(cfg, 2026, 12, 20, 10))
    rec.db.update_candidate(c["id"], progress=prog)
    assert run(interviews.send_reminders(rec, now=local(cfg, 2026, 12, 22, 23))) == 0    # tun
    assert run(interviews.send_reminders(rec, now=local(cfg, 2026, 12, 23, 8, 30))) == 2
    assert len(got) == 1 and got[0].startswith("⏰ Eslatma: bugun, 23.12.2026")
    assert not rec.notes


def test_notify_head_hr_falls_back_to_owner(rec):
    assert run(rec.notify_head_hr("salom")) is False and rec.notes == ["salom"]
    rec.cfg.company.screening.head_hr_contact = "@bosh_hr"

    async def broken(_t):
        return False
    rec.head_hr_sender = broken
    assert run(rec.notify_head_hr("x")) is False and "yetkazilmadi" in rec.notes[-1]


# ================================================================== 7. sozlamalar API
def test_screening_api_new_fields():
    from tests.test_panel import agent_of, fresh_client
    client, app = fresh_client("gift-master")
    agent = agent_of(client, app)
    body = {"deadlines": True, "deadline_hours": 4, "deadline_max_days": 2, "punctual_bonus": 3, "late_penalty": 6,
            "honesty_check": True, "head_hr_name": "Dilnoza", "head_hr_contact": "t.me/dilnoza_hr",
            "interview_reminder": False}
    r = client.post("/api/screening", json=body)
    assert r.status_code == 200, r.text
    s = agent.rec.cfg.company.screening
    assert (s.deadline_hours, s.deadline_max_days, s.punctual_bonus, s.late_penalty) == (4, 2, 3, 6)
    assert s.head_hr_name == "Dilnoza" and s.head_hr_contact == "@dilnoza_hr" and not s.interview_reminder
    d = client.get("/api/screening").json()
    assert d["head_hr_contact"] == "@dilnoza_hr" and d["deadline_hours"] == 4
    for bad, code in [({"deadline_hours": 8}, "bad_deadline"), ({"deadline_max_days": 5}, "bad_deadline"),
                      ({"late_penalty": 50}, "bad_points"), ({"head_hr_contact": "salom dunyo"}, "bad_contact")]:
        r = client.post("/api/screening", json=bad)
        assert r.status_code == 400 and r.json()["detail"] == code, (bad, r.text)


def test_channels_api_ad_settings_and_actions():
    from tests.test_panel import agent_of, fresh_client
    client, app = fresh_client("gift-master")
    agent = agent_of(client, app)
    d = client.get("/api/channels").json()
    assert d["ad_placement"] is True and d["ads"] == []
    r = client.post("/api/channels", json={"post_chats": [], "monitor_chats": [], "keywords": [],
                                           "daily_outreach_limit": 10, "owner_ids": "", "report_chat": "",
                                           "ad_placement": False, "ad_queries": ["haydovchi ish", " "],
                                           "ad_min_members": 2000, "ad_daily_contacts": 3})
    assert r.status_code == 200, r.text
    agent = agent_of(client, app)                     # kanallar saqlanganda agent qayta ishga tushadi
    src = agent.rec.cfg.sources
    assert not src.ad_placement and src.ad_queries == ["haydovchi ish"] and src.ad_min_members == 2000 \
        and src.ad_daily_contacts == 3
    ch = agent.rec.db.add_ad_channel("@ish_bor", title="Ish bor", members=5000, posts_per_day=4.0, job_share=0.8,
                                     admin="@ish_admin", status="found")
    assert client.get("/api/channels").json()["ads"][0]["ref"] == "@ish_bor"
    r = client.post(f"/api/ads/{ch['id']}/approve", json={})
    assert r.status_code == 200 and r.json()["ads"][0]["status"] == "approved"
    assert client.post(f"/api/ads/{ch['id']}/xyz", json={}).status_code == 404
    assert client.post("/api/ads/9999/approve", json={}).status_code == 404


# ================================================================== 8. e'lon kanallari
class FakeTG:
    def __init__(self, now: datetime):
        self.now = now
        self.sent: list[tuple] = []
        self.searched: list[str] = []

    async def search_chats(self, q, limit=20):
        self.searched.append(q)
        return [{"username": "@ish_bor_uz", "title": "Ish bor UZ", "members": 12000, "kind": "channel"},
                {"username": "@kichik_kanal", "title": "Kichik", "members": 100, "kind": "channel"},
                {"username": "@jim_kanal", "title": "Jim", "members": 9000, "kind": "channel"}]

    async def chat_info(self, ref, sample=30):
        if ref == "@jim_kanal":
            return {"about": "", "members": 9000, "admins": [], "texts": ["salom"],
                    "dates": [self.now - timedelta(days=40), self.now - timedelta(days=30)]}
        return {"about": "Reklama uchun: @ish_reklama_admin. Kanal: @ish_bor_uz", "members": 12000, "admins": [],
                "texts": ["Vakansiya: haydovchi kerak", "Ish bor: sotuvchi", "Yangiliklar"],
                "dates": [self.now - timedelta(hours=h) for h in (2, 10, 20, 30)]}

    async def send_admin(self, ref, text):
        self.sent.append((ref, text))
        return 4242

    def apply_link(self, post_id):
        return f"https://t.me/agent?text=%23P{post_id}%20Salom"


def test_analyse_channel():
    n = datetime(2026, 12, 21, 6, tzinfo=timezone.utc)
    a = adplace.analyse("@ish_bor_uz", {"about": "Reklama: @ish_reklama_admin, kanal @ish_bor_uz, bot @ishbot",
                                        "members": 12000, "texts": ["Vakansiya bor", "salom"],
                                        "dates": [n - timedelta(days=2), n - timedelta(hours=1)]}, n)
    assert a["admin"] == "@ish_reklama_admin" and a["job_share"] == 0.5 and a["posts_per_day"] == 1.0
    assert a["score"] > 0
    old = adplace.analyse("@x", {"dates": [n - timedelta(days=30), n - timedelta(days=20)], "admins": ["@g_admin"]}, n)
    assert old["posts_per_day"] == 0 and old["admin"] == "@g_admin"


def test_discover_once_a_day_and_filters(rec):
    n = datetime.now(timezone.utc)
    tg = FakeTG(n)
    found = run(adplace.discover(rec, tg, now=n))
    assert [c["ref"] for c in found] == ["@ish_bor_uz"]                # kichik va jim kanal o'tkazildi
    assert found[0]["admin"] == "@ish_reklama_admin" and found[0]["status"] == "found"
    assert run(adplace.discover(rec, tg, now=n)) == []                 # kuniga bir marta
    assert run(adplace.discover(rec, tg, force=True, now=n)) == []     # allaqachon bazada
    assert "/kanal_ok" in adplace.found_text(found)


def _approved(rec, **kw):
    ch = rec.db.add_ad_channel("@ish_bor_uz", title="Ish bor UZ", members=12000, posts_per_day=3.0, job_share=0.6,
                               admin=kw.pop("admin", "@ish_reklama_admin"), status="found", score=10)
    run(adplace.command(rec, f"/kanal_ok {ch['id']}"))
    return rec.db.get_ad_channel(ch["id"])


def test_contact_needs_owner_approval_and_respects_limits(rec):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg = FakeTG(n)
    rec.db.add_ad_channel("@boshqa", title="Boshqa", admin="@adm", status="found")
    assert run(adplace.contact_step(rec, tg, n)) is None and tg.sent == []   # ruxsatsiz yozilmaydi
    assert run(adplace.command(rec, "/kanal_ok 1", by="head_hr")) == "Bu buyruq faqat rahbar uchun."
    ch = _approved(rec)
    assert ch["status"] == "approved"
    assert run(adplace.contact_step(rec, tg, local(rec.cfg, 2026, 12, 21, 23))) is None   # tunda emas
    out = run(adplace.contact_step(rec, tg, n))
    assert out["status"] == "contacted" and out["admin_id"] == 4242 and tg.sent[0][0] == "@ish_reklama_admin"
    assert "narxi va shartlari" in tg.sent[0][1].lower()
    assert run(adplace.contact_step(rec, tg, n + timedelta(minutes=1))) is None          # 10 daqiqa oraliq


def test_contact_without_admin_tells_owner(rec):
    n = local(rec.cfg, 2026, 12, 21, 11)
    ch = _approved(rec, admin="")
    out = run(adplace.contact_step(rec, FakeTG(n), n))
    assert out["status"] == "no_admin" and "admin kontakti yo'q" in rec.notes[-1]


def test_contact_flood_pauses(rec):
    n = local(rec.cfg, 2026, 12, 21, 11)
    _approved(rec)

    class PeerFloodError(Exception):
        pass

    class Flood(FakeTG):
        async def send_admin(self, ref, text):
            raise PeerFloodError()
    assert run(adplace.contact_step(rec, Flood(n), n)) is None
    assert parse_iso(rec.db.kv_get("outreach_paused_until")) > n and "24 soat" in rec.notes[-1]


def _llm(rec, out: AdReply):
    calls = []

    async def parse(**kw):
        calls.append(kw)
        return out
    rec.llm = SimpleNamespace(parse=parse, blocked=lambda: False)
    return calls


def _reply(**kw) -> AdReply:
    base = dict(price="", amount=0, currency="", terms="", declined=False, published=False, post_link="", reply="")
    base.update(kw)
    return AdReply(**base)


def test_admin_price_goes_to_hr_as_payment_request_then_paid_then_posted(rec, monkeypatch):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg = FakeTG(n)
    rec.ad_tg = tg
    _approved(rec)
    ch = run(adplace.contact_step(rec, tg, n))
    calls = _llm(rec, _reply(price="150 000 so'm, 24 soat tepada", amount=150000, currency="UZS",
                              terms="24 soat pin", reply="Rahmat! HR menejerimizga yetkazaman."))
    head = []

    async def notify_head(text):
        head.append(text)
        return True
    monkeypatch.setattr(rec, "notify_head_hr", notify_head)
    reply = run(adplace.on_admin_message(rec, tg, ch, "Narxi 150 ming, karta: 8600 ...", n))
    assert reply.startswith("Rahmat") and calls[0]["fast"] is True and calls[0]["schema"] is AdReply
    ch = rec.db.get_ad_channel(ch["id"])
    assert ch["status"] == "offer" and ch["amount"] == 150000 and ch["currency"] == "UZS"
    assert head and head[0].startswith("💳 To'lov so'rovi") and "Nima uchun" in head[0] and "/tolandi" in head[0]
    assert "tekshiring" in head[0]
    assert "to'lov va'da qilma" in calls[0]["system"]

    async def post_text(_slug):
        return "Haydovchi kerak! Maosh yaxshi."
    monkeypatch.setattr(rec, "generate_vacancy_post", post_text)
    out = run(adplace.command(rec, f"/tolandi {ch['id']}", by="head_hr"))
    assert out.startswith("✅") and "yuborildi" in out
    ch = rec.db.get_ad_channel(ch["id"])
    assert ch["status"] == "paid" and ch["post_id"]
    assert tg.sent[-1][0] == 4242 and f"%23P{ch['post_id']}" in tg.sent[-1][1]
    post = rec.db.get_post(ch["post_id"])
    assert post["chats"] == ["@ish_bor_uz"]

    _llm(rec, _reply(published=True, post_link="https://t.me/ish_bor_uz/555", reply="Joylandi"))
    run(adplace.on_admin_message(rec, tg, ch, "Joyladim: https://t.me/ish_bor_uz/555", n))
    ch = rec.db.get_ad_channel(ch["id"])
    assert ch["status"] == "posted" and ch["meta"]["link"].endswith("/555")
    assert rec.db.get_post(ch["post_id"])["status"] == "sent" and "E'lon chiqdi" in head[-1]

    # shu e'lon orqali kelgan nomzodlar samaradorlikka yoziladi
    v = next(iter(rec.cfg.open_vacancies()))
    rec.db.create_candidate("telegram", "a1", name="A", vacancy=v.slug, stage="shortlisted",
                            source="post:@ish_bor_uz")
    rec.db.create_candidate("telegram", "a2", name="B", vacancy=v.slug, stage="screening",
                            source="post:@ish_bor_uz")
    eff = adplace.effectiveness(rec)
    assert eff[0]["candidates"] == 2 and eff[0]["shortlisted"] == 1 and eff[0]["per_shortlisted"] == 150000
    rep = adplace.recommendations(rec)
    assert "Eng samaralisi: @ish_bor_uz" in rep and "1 saralangan ≈ 150000 UZS" in rep


def test_admin_decline_and_turn_limit(rec):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg = FakeTG(n)
    _approved(rec)
    ch = run(adplace.contact_step(rec, tg, n))
    _llm(rec, _reply(declined=True, reply="Tushunarli, rahmat!"))
    run(adplace.on_admin_message(rec, tg, ch, "Reklama olmaymiz", n))
    assert rec.db.get_ad_channel(ch["id"])["status"] == "declined" and "qabul qilmadi" in rec.notes[-1]
    calls = _llm(rec, _reply(reply="ok"))
    ch = rec.db.update_ad_channel(ch["id"], status="contacted",   # 2.6.2: rad etilgan kanalga AI umuman yozmaydi
                                  meta={**rec.db.get_ad_channel(ch["id"])["meta"], "turns": adplace.MAX_ADMIN_TURNS})
    assert run(adplace.on_admin_message(rec, tg, ch, "yana savol", n)) is None and not calls
    assert "uzaydi" in rec.notes[-1]


def test_paid_requires_offer_and_nopay_notifies_admin(rec):
    n = local(rec.cfg, 2026, 12, 21, 11)
    tg = FakeTG(n)
    rec.ad_tg = tg
    ch = rec.db.add_ad_channel("@k", title="K", admin="@k_admin", status="found")
    assert "to'lov belgilanmadi" in run(adplace.command(rec, f"/tolandi {ch['id']}"))
    rec.db.update_ad_channel(ch["id"], status="offer", admin_id=55)
    out = run(adplace.command(rec, f"/tolamaymiz {ch['id']}", by="head_hr"))
    assert "o'tkazib yuborildi" in out and tg.sent[-1][0] == 55
    assert rec.db.get_ad_channel(ch["id"])["status"] == "skipped"
    assert run(adplace.command(rec, "/tolandi")) == adplace.USAGE
    assert "topilmadi" in run(adplace.command(rec, "/tolandi 999"))
    assert run(adplace.command(rec, "salom")) is None
    assert "E'lon kanallari" in run(adplace.command(rec, "/kanallar"))


def test_admin_routes_ad_and_interview_commands(rec):
    rec.db.add_ad_channel("@k", title="K", admin="@k_admin", status="found")
    assert "E'lon kanallari" in run(rec.admin.handle("o1", "/kanallar")).text
    assert "Belgilangan suhbat yo'q" in run(rec.admin.handle("o1", "/suhbatlar")).text


def test_db_ad_channels(rec):
    a = rec.db.add_ad_channel("@Ish_Bor", title="Ish", members=10, score=5, status="found")
    again = rec.db.add_ad_channel("@Ish_Bor", members=20)
    assert again["id"] == a["id"] and again["members"] == 20
    assert rec.db.find_ad_channel("@ish_bor")["id"] == a["id"]
    rec.db.update_ad_channel(a["id"], status="contacted", admin_id=99, meta={"x": 1})
    assert rec.db.find_ad_admin(99, None, adplace.ACTIVE)["id"] == a["id"]
    assert rec.db.find_ad_admin(1, None, adplace.ACTIVE) is None
    assert rec.db.get_ad_channel(a["id"])["meta"] == {"x": 1}
    assert [c["id"] for c in rec.db.list_ad_channels(("contacted",))] == [a["id"]]


def test_tick_weekly_report_once(rec, monkeypatch):
    n = datetime.now(timezone.utc)
    tg = FakeTG(n)
    monkeypatch.setattr(adplace, "WEEKDAY_REPORT",
                        datetime.now(local_tz(rec.cfg.company.utc_offset_hours)).weekday())
    run(adplace.tick(rec, tg, n))
    reports = [x for x in rec.notes if x.startswith("📊")]
    assert len(reports) == 1 and any(x.startswith("🔎") for x in rec.notes)
    run(adplace.tick(rec, tg, n))
    assert len([x for x in rec.notes if x.startswith("📊")]) == 1
    rec.cfg.sources.ad_placement = False
    before = len(tg.searched)
    rec.db.kv_set("ad_discover_day", "")
    run(adplace.tick(rec, tg, n))
    assert len(tg.searched) == before
