"""2.4.4: panelda tahrirlangan HAR BIR sozlama agentga (nomzod tomoni va rahbar tomoni) qayta ishga tushirmasdan
yetib borishi, eski suhbat tarixi esa joriy sozlamani bosib ketmasligi.

Tarmoqsiz. Ishga tushirish:  python -m pytest tests/test_settings_audit.py -q
"""
from __future__ import annotations

import asyncio
import base64
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from recruiter import prompts  # noqa: E402
from recruiter.admin import AdminAgent  # noqa: E402
from recruiter.interviewer import TurnResult  # noqa: E402


@pytest.fixture()
def panel():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    r = client.post("/api/auth/register", json={"name": "Mahmudxon", "username": "admin", "password": "parol123",
                                                "company": "Test MChJ", "template": "gift-master", "lang": "uz"})
    assert r.status_code == 200, r.text
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")

    def rec():
        return app.state.runtime.agents[ws].rec
    return client, rec


def both(rec) -> tuple[str, str]:
    """(nomzod agenti tizim matni, rahbar agenti tizim matni) — aynan modelga boradigan ko'rinish."""
    return rec.interviewer.system, rec.admin.system


def post(client, url, body):
    r = client.post(url, json=body)
    assert r.status_code == 200, r.text
    return r


# ---------------------------------------------------------------- kompaniya maydonlari
COMPANY = {
    "name": "Yangi Nom MChJ",
    "industry": "Mebel ishlab chiqarish",
    "about": "Oshxona mebellari yasaymiz",
    "address": "Toshkent sh., Yunusobod tumani, Amir Temur 1",
    "contacts": "+998 90 000 00 00",
    "office_hours": "Dushanba–Juma, 08:30–17:30",
    "greeting": "Salom! Yangi Nom HR yordamchisiman.",
    "tone": "Juda rasmiy, qisqa",
    "response_sla": "3 ish kuni",
}


@pytest.mark.parametrize("field,value", list(COMPANY.items()))
def test_company_field_reaches_both_agents_live(panel, field, value):
    client, rec = panel
    post(client, "/api/settings/company", {field: value})
    cand, admin = both(rec())
    if field == "greeting":                       # salomlashish birinchi javob ko'rsatmasida ishlatiladi
        cand = rec().interviewer.greeting
    assert value in cand, f"nomzod agenti {field} ni bilmayapti"
    assert value in admin, f"rahbar agenti {field} ni bilmayapti"


def test_policies_and_links_reach_both_agents(panel):
    client, rec = panel
    post(client, "/api/settings/company", {"policies": ["Nomzodga maoshni faqat oraliqda ayt"],
                                           "links": [{"title": "IQ test", "url": "https://example.org/iq-yangi"}]})
    for text in both(rec()):
        assert "Nomzodga maoshni faqat oraliqda ayt" in text
        assert "https://example.org/iq-yangi" in text


def test_working_hours_and_interview_reach_both_agents(panel):
    client, rec = panel
    post(client, "/api/settings/company", {"working_hours": {"start": "08:15", "end": "19:45"},
                                           "interview": {"place": "2-qavat, 204-xona", "slots": "Seshanba 11:00",
                                                         "what_to_bring": "Diplom nusxasi",
                                                         "contact_person": "Dilnoza opa"}})
    cand, admin = both(rec())
    for s in ("2-qavat, 204-xona", "Seshanba 11:00", "Diplom nusxasi", "Dilnoza opa"):
        assert s in cand and s in admin, s
    assert "08:15" in admin and "19:45" in admin


def test_notify_rejected_reaches_manager(panel):
    client, rec = panel
    post(client, "/api/settings/company", {"notify_rejected": True})
    assert "Rad etilganlarga muloyim javob: yuboriladi" in rec().admin.system
    post(client, "/api/settings/company", {"notify_rejected": False})
    assert "Rad etilganlarga muloyim javob: yuborilmaydi" in rec().admin.system


# ---------------------------------------------------------------- vakansiyalar
def test_vacancy_edit_reaches_both_agents(panel):
    client, rec = panel
    slug = next(iter(rec().cfg.vacancies))
    post(client, f"/api/vacancies/{slug}", {"salary": {"min": 7_700_000, "max": 9_900_000}, "schedule": "5/2, 10:00–19:00",
                                            "must_have": [{"text": "Rus tilini biladi"}]})
    cand, admin = both(rec())
    for s in ("7.7 mln", "9.9 mln", "5/2, 10:00–19:00", "Rus tilini biladi"):
        assert s in cand and s in admin, s


def test_paused_vacancy_status_shown_to_manager(panel):
    client, rec = panel
    slug = next(iter(rec().cfg.vacancies))
    post(client, f"/api/vacancies/{slug}/status", {"status": "paused"})
    assert f"{slug}: " in rec().admin.system and "(pauzada)" in rec().admin.system


# ---------------------------------------------------------------- saralash, ovoz, qo'ng'iroq
def test_form_and_tests_switches_reach_candidate_steps(panel):
    client, rec = panel
    post(client, "/api/screening", {"form_enabled": False, "tests_enabled": False})
    cand, admin = both(rec())
    assert "anketa va onlayn testlar sozlamalarda o'chirilgan" in cand.lower()
    assert "anketa" in admin.lower()
    post(client, "/api/screening", {"tests_enabled": True,
                                    "tests": [{"id": "iq", "title": "Yangi IQ sinovi", "url": "https://example.org/x"}]})
    cand = rec().interviewer.system
    assert "Yangi IQ sinovi" in cand and "o'chirilgan" not in cand.split("Yangi IQ sinovi")[0][-200:]


def test_text_first_controls_voice_rule(panel):
    client, rec = panel
    post(client, "/api/settings/voice", {"replies": "always", "voice": "Kore"})
    post(client, "/api/screening", {"text_first": True})
    assert "ovozli xabar yuborishni taklif qilma" in rec().interviewer.system
    assert "Avval matn orqali saralash" in rec().admin.system
    post(client, "/api/screening", {"text_first": False})
    assert "ovozli xabarda ham gaplashish mumkin" in rec().interviewer.system
    assert "Avval matn orqali saralash" not in rec().admin.system


def test_voice_modes_reach_manager(panel):
    client, rec = panel
    post(client, "/api/settings/voice", {"replies": "never", "voice": "Puck", "owner": "always"})
    admin = rec().admin.system
    assert "Nomzodga ovozli javob: faqat matn" in admin and "ovoz: Puck" in admin
    assert "Rahbarga: har doim ovoz bilan" in admin


def test_incoming_calls_offtopic_and_reminder_reach_manager(panel):
    client, rec = panel
    post(client, "/api/screening", {"incoming_calls": "never", "offtopic_limit": 4, "reminder_after_hours": 30})
    admin = rec().admin.system
    assert "ko'tarmaydi" in admin and "4 marta" in admin and "30 soatdan keyin eslatma qo'ng'irog'i" in admin


def test_live_calls_toggle_seen_by_manager_without_restart(panel):
    client, rec = panel
    assert "Jonli qo'ng'iroqlar (AI gaplashadi): O'CHIRILGAN" in rec().admin.system
    post(client, "/api/settings/live", {"live_calls": True})
    assert "Jonli qo'ng'iroqlar (AI gaplashadi): YOQILGAN" in rec().admin.system


def test_planner_uses_same_current_settings(panel):
    client, rec = panel
    post(client, "/api/settings/company", {"address": "Samarqand sh., Registon 5"})
    text = rec().admin_prompt()
    assert "Samarqand sh., Registon 5" in text and "{address}" not in text


def test_owner_call_prompt_has_settings(panel):
    client, rec = panel
    post(client, "/api/settings/company", {"office_hours": "Har kuni 07:00–23:00"})
    from recruiter.voicecall import owner_instruction
    assert "Har kuni 07:00–23:00" in owner_instruction(rec(), 5)


# ---------------------------------------------------------------- til, qayta ishga tushirmasdan
def test_panel_language_applies_to_reports_without_restart(panel):
    client, rec = panel
    before = rec()
    post(client, "/api/me", {"lang": "ru"})
    assert rec() is before                      # agent qayta yaratilmadi
    assert rec().settings.report_lang == "ru"
    assert rec().evaluator.system == prompts.evaluator_system(rec().view, "ru")


# ---------------------------------------------------------------- eski suhbat va tarix
def test_settings_change_flagged_in_candidate_state(panel):
    client, rec = panel
    r = rec()
    c = r.db.create_candidate("telegram", "900", stage="screening", vacancy=next(iter(r.cfg.vacancies)))
    time.sleep(1.1)
    r.db.add_message(c["id"], "agent", "Maosh 4 mln", kind="text")
    c = r.db.get_candidate(c["id"])
    assert "sozlamalarni o'zgartirgan" not in r.interviewer.state_message(c, r.interviewer.plan(c))
    time.sleep(1.1)
    post(client, "/api/settings/company", {"office_hours": "Har kuni 10:00–16:00"})
    r = rec()
    c = r.db.get_candidate(c["id"])
    assert "sozlamalarni o'zgartirgan" in r.interviewer.state_message(c, r.interviewer.plan(c))
    time.sleep(1.1)
    r.db.add_message(c["id"], "agent", "Yangi javob", kind="text")   # o'zgarishdan keyin yozildi
    assert "sozlamalarni o'zgartirgan" not in r.interviewer.state_message(c, r.interviewer.plan(c))


def test_manager_history_gets_settings_changed_note(panel):
    client, rec = panel
    r = rec()
    seen: list[list[dict]] = []

    async def fake_run_tools(*, system, messages, tools, handler, purpose, effort):
        seen.append(messages)
        return "ok"
    r.llm.run_tools = fake_run_tools
    asyncio.run(r.admin.handle("777", "Salom"))
    asyncio.run(r.admin.handle("777", "Ish vaqti qanday?"))
    assert "panel sozlamalari o'zgargan" not in seen[-1][-1]["content"]
    time.sleep(0.05)
    post(client, "/api/settings/company", {"office_hours": "Har kuni 09:00–12:00"})
    r = rec()
    r.llm.run_tools = fake_run_tools
    asyncio.run(r.admin.handle("777", "Ish vaqti qanday?"))
    assert "panel sozlamalari o'zgargan" in seen[-1][-1]["content"]
    asyncio.run(r.admin.handle("777", "Rahmat"))
    assert "panel sozlamalari o'zgargan" not in seen[-1][-1]["content"]


def test_old_conversation_gets_enabled_form(panel):
    client, rec = panel
    r = rec()
    # fayl yuklanmagan va ochiq manzil yo'q (3.6.0: onlayn anketa ham ishlamaydi) — agent so'ramaydi
    assert "anketasini to'ldirib" not in r.interviewer.active_system("telegram")
    post(client, "/api/screening/form", {"name": "Anketa.docx", "data": base64.b64encode(b"anketa").decode()})
    r = rec()
    assert r.interviewer.form_file is not None and "anketasini to'ldirib" in r.interviewer.active_system("telegram")
    c = r.db.create_candidate("telegram", "901", stage="screening", vacancy=next(iter(r.cfg.vacancies)))
    r.db.update_candidate(c["id"], progress={"agent_turns": 6})          # 2.4.0 dan oldin boshlangan
    assert r.interviewer.plan(r.db.get_candidate(c["id"])).phase == "form"


def test_followup_note_uses_configured_hours(panel):
    client, rec = panel
    r = rec()
    notes: list[str] = []

    async def fake_respond(cand, *, next_step="", **kw):   # 2.6.4: eslatma — maxsus qadam (next_step)
        notes.append(next_step)
        return TurnResult(reply="Suhbatni davom ettiramizmi?", status="continue", stage="screening", finished=False)
    r.interviewer.respond = fake_respond
    r.interviewer.llm.blocked = lambda: False
    r.interviewer.cfg.company.followup.after_hours = 6
    c = r.db.create_candidate("telegram", "f1", full_name="Ali", stage="screening")
    asyncio.run(r.interviewer.followup(c))
    assert notes[-1].startswith("Nomzod 6 soatdan beri")


def test_admin_agent_system_is_built_per_call(panel):
    _, rec = panel
    assert isinstance(AdminAgent.__dict__["system"], property)
