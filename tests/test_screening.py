"""2.4.0: tejamkor saralash — matn birinchi, anketa, onlayn testlar, filtr, eslatma qo'ng'iroq, sozlamalar API.

Tarmoqsiz. Ishga tushirish:  python -m pytest tests/test_screening.py -q
"""
from __future__ import annotations

import asyncio
import base64
import os
import sys
import tempfile
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from recruiter import cleanup, screening  # noqa: E402
from recruiter.interviewer import TurnResult  # noqa: E402
from recruiter.schemas import ExtResult, InterviewTurn  # noqa: E402

OWNER = 777
OLD = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")


@pytest.fixture()
def rec(monkeypatch, tmp_path):
    from recruiter.core import Recruiter
    from recruiter.settings import create_workspace, load_settings
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
    slug = f"scr-{uuid.uuid4().hex[:8]}"
    create_workspace(slug, template="gift-master")
    (tmp_path / "data").mkdir()
    r = Recruiter.create(replace(load_settings(slug), data_dir=tmp_path / "data", tg_owner_ids=[OWNER]))
    r.notes, r.sent, r.files = [], [], []

    async def note(text, files=None):
        r.notes.append(text)
    monkeypatch.setattr(r, "notify", note)

    async def sender(cand, text, voice=False):
        r.sent.append(text)
        return (None, False) if voice else None
    r.senders["telegram"] = sender

    async def fsender(cand, path, caption=""):
        r.files.append(Path(path).name)
        return None
    r.file_senders["telegram"] = fsender
    return r


def with_form(rec) -> Path:
    name = screening.save_form(rec.settings.config_dir, "Ishga olish anketasi.docx", b"anketa")
    rec.cfg.company.screening.form_file = name
    rec.interviewer.form_file = screening.form_path(rec.cfg, rec.settings.config_dir)
    return rec.interviewer.form_file


def turn(**kw) -> InterviewTurn:
    base = dict(reply="ok", language="uz_latn", vacancy=None, facts=[], covered=[], test_asked=[], test_answers=[],
                status="continue", hr_note="", form_status="none", ext_results=[], off_topic=False)
    base.update(kw)
    return InterviewTurn(**base)


def slug_of(rec) -> str:
    return next(iter(rec.cfg.open_vacancies())).slug


# ================================================================== standart sozlamalar
def test_defaults_text_first_and_test_links():
    from recruiter.config import Screening
    s = Screening()
    assert s.text_first and s.incoming_calls == "after_screening" and s.ignore_unsuitable
    assert [t.url for t in s.tests] == ["https://www.mensa.org/mensa-iq-challenge/#test",
                                        "https://www.16personalities.com/uz"]
    with pytest.raises(ValueError):
        Screening(tests=[s.tests[0], s.tests[0]])


# ================================================================== reja: anketa → testlar → saralash
def test_plan_form_then_tests_then_screening(rec):
    iv = rec.interviewer
    form = with_form(rec)
    c = rec.db.create_candidate("telegram", "501", stage="new")
    assert iv.plan(c).phase == "identify"
    # Vakansiya aniqlangan xabarning o'zida anketa ilova qilinadi
    r = iv.apply(c, iv.plan(c), turn(vacancy=slug_of(rec)))
    assert r.attach == form
    c = rec.db.get_candidate(c["id"])
    assert c["progress"]["form"] == "sent" and iv.plan(c).phase == "form"
    assert rec.file_mode(c) == "store"            # to'ldirilgan anketa AI'ga yuborilmaydi
    # Nomzod anketani yubordi → onlayn testlar
    r = iv.apply(c, iv.plan(c), turn(form_status="received"))
    assert r.attach is None
    c = rec.db.get_candidate(c["id"])
    p = iv.plan(c)
    assert p.phase == "ext_tests" and [t.id for t in p.ext_pending] == ["mensa_iq", "personality_16p"]
    assert rec.file_mode(c) == "digest"           # test skrinshotlarini AI o'qiydi
    iv.apply(c, p, turn(ext_results=[ExtResult(test_id="mensa_iq", result="IQ 124"),
                                    ExtResult(test_id="nomalum", result="x")]))
    c = rec.db.get_candidate(c["id"])
    assert c["progress"]["ext_results"] == {"mensa_iq": "IQ 124"}
    iv.apply(c, iv.plan(c), turn(ext_results=[ExtResult(test_id="personality_16p", result="ENTJ-A")]))
    c = rec.db.get_candidate(c["id"])
    assert iv.plan(c).phase == "screening"
    assert c["profile"]["personality_16p"]["value"] == "ENTJ-A"


def test_form_is_never_attached_on_custom_steps_and_without_file(rec):
    iv = rec.interviewer
    c = rec.db.create_candidate("telegram", "502", stage="new")
    r = iv.apply(c, iv.plan(c), turn(vacancy=slug_of(rec)))
    assert r.attach is None                       # anketa yuklanmagan — so'ralmaydi
    c = rec.db.get_candidate(c["id"])
    assert iv.plan(c).phase == "ext_tests"
    with_form(rec)
    c2 = rec.db.create_candidate("telegram", "503", stage="new")
    assert iv.apply(c2, iv.plan(c2), turn(vacancy=slug_of(rec)), custom=True).attach is None


def test_unanswered_phases_move_on(rec):
    iv = rec.interviewer
    with_form(rec)
    c = rec.db.create_candidate("telegram", "504", stage="new")
    iv.apply(c, iv.plan(c), turn(vacancy=slug_of(rec)))
    for _ in range(3):
        c = rec.db.get_candidate(c["id"])
        iv.apply(c, iv.plan(c), turn())
    c = rec.db.get_candidate(c["id"])
    assert iv.plan(c).phase == "ext_tests"
    for _ in range(5):
        c = rec.db.get_candidate(c["id"])
        iv.apply(c, iv.plan(c), turn())
    c = rec.db.get_candidate(c["id"])
    assert iv.plan(c).phase == "screening"


def test_old_conversations_get_form_until_practical_test(rec):
    """2.4.4: eski suhbat ham (agent_turns>0, flow2 yo'q) sozlamada yoqilgan anketani oladi —
    faqat amaliy test savollari boshlangan bo'lsa, suhbat buzilmaydi."""
    iv = rec.interviewer
    with_form(rec)
    c = rec.db.create_candidate("telegram", "505", stage="screening", vacancy=slug_of(rec))
    rec.db.update_candidate(c["id"], progress={"agent_turns": 4})
    assert iv.plan(rec.db.get_candidate(c["id"])).phase == "form"
    t = rec.cfg.vacancy(slug_of(rec)).test
    rec.db.update_candidate(c["id"], progress={"agent_turns": 4, "test_asked": [t[0].id] if t else ["q1"]})
    assert iv.plan(rec.db.get_candidate(c["id"])).phase != "form"


def test_instruction_explains_tests_with_links(rec):
    iv = rec.interviewer
    c = rec.db.create_candidate("telegram", "506", stage="screening", vacancy=slug_of(rec))
    p = iv.plan(c)
    assert p.phase == "ext_tests"
    text = iv._instruction(c, p, first=False)
    assert "https://www.mensa.org/mensa-iq-challenge/#test" in text and "https://www.16personalities.com/uz" in text


def test_process_sends_form_file_after_reply(rec, monkeypatch):
    form = with_form(rec)
    c = rec.db.create_candidate("telegram", "507", stage="screening", vacancy=slug_of(rec))
    rec.db.add_message(c["id"], "candidate", "Salom, ishga kirmoqchiman")

    async def respond(cand, **kw):
        return TurnResult(reply="Anketani to'ldirib yuboring", stage="screening", status="continue",
                          finished=False, attach=form)
    monkeypatch.setattr(rec.interviewer, "respond", respond)
    monkeypatch.setattr(rec.llm, "blocked", lambda: False)
    asyncio.run(rec.process(c["id"]))
    assert rec.sent == ["Anketani to'ldirib yuboring"] and rec.files == [form.name]
    msgs = rec.db.get_messages(c["id"])
    assert msgs[-1]["role"] == "agent" and form.name in msgs[-1]["text"]


# ================================================================== mavzudan chetga chiqish
def test_offtopic_alert_once_after_limit(rec):
    iv = rec.interviewer
    rec.cfg.company.screening.offtopic_limit = 2
    c = rec.db.create_candidate("telegram", "508", stage="screening", vacancy=slug_of(rec))
    alerts = []
    for _ in range(6):
        c = rec.db.get_candidate(c["id"])
        alerts.append(iv.apply(c, iv.plan(c), turn(off_topic=True)).alert)
    assert alerts == ["", "", "", "offtopic", "", ""]
    c = rec.db.get_candidate(c["id"])
    assert c["progress"]["offtopic"] == 6
    assert "jiddiy" in iv.state_message(c, iv.plan(c)).lower()


# ================================================================== API tejash: ovoz, qo'ng'iroq, rad etilganlar
def test_ignored_candidates_are_not_read_or_answered(rec):
    rej = rec.db.create_candidate("telegram", "509", stage="rejected")
    ok = rec.db.create_candidate("telegram", "510", stage="screening")
    assert rec.ignored(rej) and not rec.should_reply(rej) and rec.file_mode(rej) == "skip"
    assert not rec.ignored(ok) and rec.should_reply(ok) and rec.file_mode(ok) == "digest"
    rec.cfg.company.screening.ignore_unsuitable = False
    assert not rec.ignored(rej) and rec.file_mode(rej) == "digest"


def test_voice_only_after_text_screening(rec):
    rec.cfg.company.voice.replies = "always"
    rec.voice_channels.add("telegram")
    early = rec.db.create_candidate("telegram", "511", stage="screening")
    later = rec.db.create_candidate("telegram", "512", stage="shortlisted")
    assert not rec.wants_voice(early) and rec.wants_voice(later)
    rec.cfg.company.screening.text_first = False
    assert rec.wants_voice(early)


def test_call_allowed_by_setting(rec):
    s = rec.cfg.company.screening
    early, later = {"stage": "screening"}, {"stage": "interview"}
    assert not screening.call_allowed(rec.cfg, early) and screening.call_allowed(rec.cfg, later)
    s.incoming_calls = "all"
    assert screening.call_allowed(rec.cfg, early)
    s.incoming_calls = "never"
    assert not screening.call_allowed(rec.cfg, later)


def test_after_ignored_call_texts_once(rec):
    c = rec.db.create_candidate("telegram", "513", stage="screening")
    assert asyncio.run(screening.after_ignored_call(rec, c))
    assert not asyncio.run(screening.after_ignored_call(rec, rec.db.get_candidate(c["id"])))
    assert rec.sent == [rec.cfg.company.screening.call_text]


def test_incoming_call_during_text_screening_is_not_answered():
    from tests.test_voicecall import CHAT, Harness
    h = Harness()
    h.rec.cfg.company.screening.incoming_calls = "after_screening"
    h.rec.db.create_candidate("telegram", str(CHAT), stage="screening")

    async def run():
        return await asyncio.wait_for(h.mgr.handle_incoming(CHAT), 2)
    assert asyncio.run(run()) == "text_first"
    assert h.lives == []                              # Gemini Live ochilmadi — API sarflanmadi


def test_cleanup_lists_ignored_chats_by_our_last_message(rec):
    c = rec.db.create_candidate("telegram", "514", stage="rejected", source="inbound")
    rec.db.add_message(c["id"], "agent", "Afsuski, rad javobi")
    rec.db._x("UPDATE messages SET created_at=? WHERE candidate_id=?", (OLD, c["id"]))
    rec.db.add_message(c["id"], "candidate", "Nega?")           # yangi, lekin o'qilmaydi — hisobga olinmaydi
    assert c["id"] in [e["id"] for e in cleanup.eligible(rec)]


# ================================================================== test natijalari va vakansiya filtri
def test_parse_results():
    assert screening.parse_iq("Sizning IQ: 128 (top 3%)") == 128
    assert screening.parse_iq("16 savol, 7 daqiqa") is None
    assert screening.parse_type("Shaxsiyat: Commander (ENTJ-A)") == "ENTJ"
    assert screening.parse_type("natija yo'q") is None
    assert screening.type_matches("ENTJ", ["xNTx"]) and screening.type_matches("ENTJ", ["E"])
    assert screening.type_matches("ENFP", ["ISTJ", "NF"]) and not screening.type_matches("INTP", ["E", "xxFx"])


def test_vacancy_filter_rejects_and_flags_unknown(rec):
    from recruiter.config import ExtFilter
    v = rec.cfg.vacancies[slug_of(rec)]
    v.ext_filter = ExtFilter(min_iq=110, personality=["xNTx"])
    good = {"progress": {"ext_results": {"mensa_iq": "IQ 121", "personality_16p": "INTJ-T"}}}
    low = {"progress": {"ext_results": {"mensa_iq": "IQ 95", "personality_16p": "ESFP"}}}
    none = {"progress": {}}
    assert screening.filter_check(rec.cfg, v, good) == ([], [])
    fails, unknown = screening.filter_check(rec.cfg, v, low)
    assert len(fails) == 2 and not unknown
    fails, unknown = screening.filter_check(rec.cfg, v, none)
    assert not fails and len(unknown) == 2
    assert "110" in screening.filter_text(v)


# ================================================================== eslatma qo'ng'iroq
def test_reminder_calls_once_per_unanswered_message(rec, monkeypatch):
    from recruiter import callsched
    calls = []
    monkeypatch.setattr(callsched, "schedule", lambda r, **kw: calls.append(kw) or {"id": len(calls)})
    quiet = rec.db.create_candidate("telegram", "515", stage="shortlisted")
    rec.db.add_message(quiet["id"], "agent", "Ertaga suhbatga kela olasizmi?")
    replied = rec.db.create_candidate("telegram", "516", stage="shortlisted")
    rec.db.add_message(replied["id"], "candidate", "Ha")
    early = rec.db.create_candidate("telegram", "517", stage="screening")
    rec.db.add_message(early["id"], "agent", "Anketani yubordingizmi?")
    rec.db._x("UPDATE messages SET created_at=?", (OLD,))
    owner = rec.db.create_candidate("telegram", str(OWNER), stage="shortlisted")
    rec.db.add_message(owner["id"], "agent", "x")
    rec.db._x("UPDATE messages SET created_at=? WHERE candidate_id=?", (OLD, owner["id"]))

    assert asyncio.run(screening.reminder_calls(rec)) == 1
    assert calls[0]["candidate_id"] == quiet["id"] and calls[0]["created_by"] == "eslatma"
    assert asyncio.run(screening.reminder_calls(rec)) == 0           # shu xabar uchun qayta qo'ng'iroq yo'q
    rec.cfg.company.screening.reminder_call = False
    rec.db.add_message(quiet["id"], "agent", "Yana bir eslatma")
    rec.db._x("UPDATE messages SET created_at=? WHERE candidate_id=?", (OLD, quiet["id"]))
    assert screening.reminder_candidates(rec) == []


# ================================================================== anketa fayli
def test_save_form_validates_and_replaces(tmp_path):
    with pytest.raises(ValueError, match="form_type"):
        screening.save_form(tmp_path, "virus.exe", b"x")
    with pytest.raises(ValueError, match="form_empty"):
        screening.save_form(tmp_path, "a.docx", b"")
    with pytest.raises(ValueError, match="form_too_big"):
        screening.save_form(tmp_path, "a.pdf", b"x" * (screening.MAX_FORM_BYTES + 1))
    a = screening.save_form(tmp_path, "../../eski.doc", b"1")
    b = screening.save_form(tmp_path, "yangi.pdf", b"2")
    files = sorted(p.name for p in screening.forms_dir(tmp_path).iterdir())
    assert files == [b] and "/" not in a


# ================================================================== Sozlamalar → Saralash API
def test_screening_api_roundtrip():
    from tests.test_panel import agent_of, fresh_client
    client, app = fresh_client("gift-master")
    agent = agent_of(client, app)
    r = client.get("/api/screening")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["form"] is None and d["incoming_calls"] == "after_screening" and len(d["tests"]) == 2
    slug = d["vacancies"][0]["slug"]

    body = {"incoming_calls": "never", "offtopic_limit": 3, "reminder_after_hours": 24,
            "reminder_stages": ["shortlisted", "hired", "testing"],
            "tests": [{"id": "", "title": "Mensa IQ", "url": "https://www.mensa.org/mensa-iq-challenge/#test"}],
            "filters": [{"slug": slug, "min_iq": 105, "personality": ["entj", "xNTx"], "note": "Sotuv"}]}
    r = client.post("/api/screening", json=body)
    assert r.status_code == 200, r.text
    s = agent.rec.cfg.company.screening
    assert s.incoming_calls == "never" and s.offtopic_limit == 3 and s.reminder_stages == ["testing", "shortlisted"]
    assert [t.title for t in s.tests] == ["Mensa IQ"]
    f = agent.rec.cfg.vacancies[slug].ext_filter
    assert f.min_iq == 105 and f.personality == ["ENTJ", "XNTX"] and f.note == "Sotuv"

    for bad, code in [({"offtopic_limit": 0}, "bad_offtopic"), ({"reminder_after_hours": 0}, "bad_hours"),
                      ({"tests": [{"id": "", "title": "x", "url": "ftp://x"}]}, "bad_url"),
                      ({"filters": [{"slug": "yoq", "personality": []}]}, "bad_vacancy"),
                      ({"filters": [{"slug": slug, "min_iq": 20, "personality": []}]}, "bad_iq"),
                      ({"filters": [{"slug": slug, "personality": ["ABCD"]}]}, "bad_type")]:
        r = client.post("/api/screening", json=bad)
        assert r.status_code == 400 and r.json()["detail"] == code, (bad, r.text)

    assert client.get("/api/screening/form").status_code == 404
    data = "data:application/msword;base64," + base64.b64encode(b"anketa matni").decode()
    r = client.post("/api/screening/form", json={"name": "Anketa.doc", "data": data})
    assert r.status_code == 200 and r.json()["form"]["name"] == "Anketa.doc"
    assert agent.rec.interviewer.form_file is not None
    assert client.get("/api/screening/form").content == b"anketa matni"
    r = client.post("/api/screening/form", json={"name": "x.exe", "data": base64.b64encode(b"x").decode()})
    assert r.status_code == 400 and r.json()["detail"] == "form_type"
    r = client.delete("/api/screening/form")
    assert r.status_code == 200 and r.json()["form"] is None
    assert agent.rec.interviewer.form_file is None


# ================================================================== 2.4.3: rahbar agenti anketani biladi va yuboradi
def test_admin_prompt_knows_form_settings(rec):
    from recruiter import prompts
    s = rec.cfg.company.screening
    s.form_enabled, s.form_file = True, ""
    p = prompts.admin_system(rec.cfg, form_ready=False)
    assert "FAYLI YUKLANMAGAN" in p and "Sozlamalar → Nomzod bilan ishlash" in p
    with_form(rec)
    p = prompts.admin_system(rec.cfg, form_ready=True)
    assert "fayl yuklangan (Ishga olish anketasi.docx)" in p and "YOQILGAN" in p and "send_form" in p
    rec._build()                                    # sozlama saqlanganda agent qayta quriladi
    assert "fayl yuklangan" in rec.admin.system


def test_owner_sends_form_to_old_conversation(rec):
    form = with_form(rec)
    c = rec.db.create_candidate("telegram", "601", stage="screening", vacancy=slug_of(rec))
    rec.db.update_candidate(c["id"], progress={"agent_turns": 5, "test_asked": ["q1"]})   # eski suhbat, amaliy testda
    c = rec.db.get_candidate(c["id"])
    assert rec.interviewer.plan(c).phase != "form"                   # avtomatik yuborilmaydi
    out, _ = asyncio.run(rec.admin.call_tool(str(OWNER), "send_form", {"candidate_ids": [c["id"], 99999]}))
    assert "anketa yuborildi" in out and "#99999: nomzod topilmadi" in out
    assert rec.files == [form.name] and rec.sent == [rec.cfg.company.screening.form_message.strip()]
    c = rec.db.get_candidate(c["id"])
    assert c["progress"]["form"] == "sent" and c["progress"]["form_manual"]
    assert rec.interviewer.plan(c).phase == "form" and rec.file_mode(c) == "store"   # to'ldirilganini kutadi


def test_owner_send_form_without_file_and_rejected(rec):
    c = rec.db.create_candidate("telegram", "602", stage="rejected", vacancy=slug_of(rec))
    out, _ = asyncio.run(rec.admin.call_tool(str(OWNER), "send_form", {"candidate_ids": [c["id"]]}))
    assert "yuklanmagan" in out and rec.files == []
    with_form(rec)
    out, _ = asyncio.run(rec.admin.call_tool(str(OWNER), "send_form", {"candidate_ids": [c["id"]]}))
    assert "rad etilgan" in out and rec.files == []
