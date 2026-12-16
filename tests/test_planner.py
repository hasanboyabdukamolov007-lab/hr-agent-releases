"""Rahbar topshiriqlari: reja tuzish, tasdiq, bosqichma-bosqich bajarish (recruiter/planner.py) — tarmoqsiz, soxta AI.

Ishga tushirish:  python -m pytest tests/test_planner.py -q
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

from recruiter import planner  # noqa: E402
from recruiter.planner import PlanOut, PlanStepOut  # noqa: E402

OFF = 5.0
TZ = timezone(timedelta(hours=OFF))
NOW = datetime(2026, 12, 15, 11, 0, tzinfo=TZ).astimezone(timezone.utc)   # seshanba, mahalliy 11:00
NIGHT = datetime(2026, 12, 15, 23, 0, tzinfo=TZ).astimezone(timezone.utc)
OWNER = 777


def step(title, tools, kind="auto", detail="aniq ish"):
    return PlanStepOut(title=title, detail=detail, tools=tools, kind=kind)


def plan_out(steps, questions=(), understood="Pechatnik topish", success="5 ta saralangan nomzod"):
    return PlanOut(understood=understood, questions=list(questions), steps=steps, success=success)


class FakeLLM:
    """parse → navbatdagi PlanOut; run_tools → skript bo'yicha handler chaqiriladi."""

    def __init__(self):
        self.plans: list[PlanOut] = []
        self.scripts: list = []          # har biri: [(tool, args), ...] yoki Exception
        self.calls: list[dict] = []
        self.is_blocked = False

    async def parse(self, *, system, messages, schema, purpose, **_kw):
        self.calls.append({"purpose": purpose, "text": messages[0]["content"]})
        return self.plans.pop(0)

    async def run_tools(self, *, system, messages, tools, handler, purpose, **_kw):
        self.calls.append({"purpose": purpose, "text": messages[0]["content"], "tools": [t["name"] for t in tools]})
        script = self.scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        results = []
        for name, args in script:
            results.append(await handler(name, args))
        self.last_results = results
        return "matn javob"

    def blocked(self):
        return self.is_blocked


@pytest.fixture()
def rec(monkeypatch, tmp_path):
    from recruiter.core import Recruiter
    from recruiter.settings import create_workspace, load_settings
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
    slug = f"pl-{uuid.uuid4().hex[:8]}"
    create_workspace(slug, template="gift-master")
    (tmp_path / "data").mkdir()
    r = Recruiter.create(replace(load_settings(slug), data_dir=tmp_path / "data", tg_owner_ids=[OWNER]))
    r.cfg.company.utc_offset_hours = OFF
    r.cfg.company.working_hours.start, r.cfg.company.working_hours.end = "09:00", "20:00"
    r.notes = []
    r.paused = False

    async def note(text, files=None):
        r.notes.append(text)
    monkeypatch.setattr(r, "notify", note)
    fake = FakeLLM()
    r.llm = fake
    r.fake = fake
    return r


def make(rec, steps, **kw):
    rec.fake.plans.append(plan_out(steps, **kw))
    return asyncio.run(planner.create_plan(rec, "Ertaga 2 ta pechatnik top", source="telegram",
                                           created_by=str(OWNER)))


def tick(rec, now=NOW):
    return asyncio.run(planner.tick(rec, now=now))


# ================================================================== reja tuzish
def test_plan_without_outreach_starts_at_once(rec):
    p = make(rec, [step("Holatni ko'rish", ["pipeline_overview"]), step("Hisobot", ["shortlist_report", "foo"])])
    assert p["status"] == "running" and p["approved_at"] and not p["needs_approval"]
    assert p["steps"][1]["tools"] == ["shortlist_report"]          # noma'lum vosita olib tashlandi
    text = planner.format_plan(p)
    assert "Reja #" in text and "Pechatnik topish" in text and "1. Holatni ko'rish" in text and "🔒" not in text
    assert "Rahbar topshirig'i" in rec.fake.calls[0]["text"]


def test_plan_with_outreach_waits_for_approval(rec):
    p = make(rec, [step("Nomzodlarni ko'rish", ["list_candidates"]),
                   step("Saralanganlarga yozish", ["message_candidate"])])
    assert p["status"] == "awaiting_approval" and p["needs_approval"] and not p["approved_at"]
    assert p["steps"][1]["needs_approval"] and "🔒" in planner.format_plan(p) and "/reja_ok" in planner.format_plan(p)
    assert tick(rec) == 0                                           # tasdiqsiz hech narsa bajarilmaydi
    p = planner.approve(rec, p["id"])
    assert p["status"] == "running" and p["approved_at"]


def test_questions_then_revise(rec):
    p = make(rec, [], questions=["Qaysi filial uchun?"])
    assert p["status"] == "needs_info" and "Qaysi filial uchun?" in planner.format_plan(p)
    with pytest.raises(ValueError):
        planner.approve(rec, p["id"])
    rec.fake.plans.append(plan_out([step("Topshiriq yaratish", ["create_hiring_task"])]))
    p = asyncio.run(planner.revise_plan(rec, p["id"], "Chilonzor filiali"))
    assert p["status"] == "running" and p["questions"] == [] and "Chilonzor" in p["instruction"]
    assert "Qaysi filial uchun?" in rec.fake.calls[-1]["text"]


def test_toolless_step_becomes_manual(rec):
    p = make(rec, [step("Yuzma-yuz suhbat", [], kind="auto"), step("Shartnoma", ["xyz"], kind="manual")])
    assert [s["kind"] for s in p["steps"]] == ["manual", "manual"]
    assert p["status"] == "running"


# ================================================================== bajarish
def test_steps_run_one_by_one_and_final_report(rec):
    p = make(rec, [step("Holat", ["pipeline_overview"]), step("Yakun", ["notify_lead"])])
    rec.fake.scripts += [[("pipeline_overview", {}), ("step_done", {"summary": "3 ta yangi nomzod"})],
                         [("notify_lead", {"text": "Oraliq natija"}), ("step_done", {"summary": "yuborildi"})]]
    assert tick(rec) == 2
    p = rec.db.get_plan(p["id"])
    assert [s["status"] for s in p["steps"]] == ["done", "done"] and p["status"] == "done"
    assert p["steps"][0]["result"] == "3 ta yangi nomzod"
    assert any("Oraliq natija" in n for n in rec.notes)
    assert any("bajarildi" in n and "3 ta yangi nomzod" in n for n in rec.notes)
    # ikkinchi qadam birinchisining natijasini ko'radi va faqat o'z vositalarini oladi
    second = [c for c in rec.fake.calls if c["purpose"] == "plan_step"][1]
    assert "3 ta yangi nomzod" in second["text"]
    assert set(second["tools"]) == {"notify_lead", "step_done", "step_wait", "step_failed"}


def test_tool_outside_step_is_refused(rec):
    make(rec, [step("Holat", ["pipeline_overview"])])
    rec.fake.scripts.append([("message_candidate", {"candidate_id": 1, "text": "salom"}),
                             ("step_done", {"summary": "ok"})])
    tick(rec)
    assert "vositasi yo'q" in rec.fake.last_results[0]


def test_outreach_blocked_without_approval(rec, monkeypatch):
    from recruiter import admin
    called = []

    async def fake_run_tool(self, name, args):
        called.append(name)
        return "yuborildi", []
    monkeypatch.setattr(admin.AdminAgent, "_run_tool", fake_run_tool)
    p = make(rec, [step("Yozish", ["message_candidate"])])
    rec.fake.scripts.append([("message_candidate", {"candidate_id": 1, "text": "salom"}),
                             ("step_failed", {"reason": "ruxsat yo'q"})])
    out = asyncio.run(planner.execute_step(rec, p, p["steps"][0]))
    assert "tasdiqlanmagan" in rec.fake.last_results[0] and called == [] and out.kind == "failed"
    # tasdiqdan keyin — ruxsat, lekin bir qadamda 15 tadan oshmaydi
    p = planner.approve(rec, p["id"])
    rec.fake.scripts.append([("message_candidate", {"candidate_id": i, "text": "salom"}) for i in range(17)]
                            + [("step_done", {"summary": "15 ta"})])
    asyncio.run(planner.execute_step(rec, p, p["steps"][0]))
    assert len(called) == planner.MAX_SENDS_PER_STEP and "15 tadan" in rec.fake.last_results[-2]


def test_outreach_only_in_working_hours(rec):
    p = make(rec, [step("Yozish", ["message_candidate"])])
    planner.approve(rec, p["id"])
    assert tick(rec, NIGHT) == 0 and rec.fake.scripts == []
    rec.fake.scripts.append([("step_done", {"summary": "ok"})])
    assert tick(rec, NOW) >= 1 and rec.db.get_plan(p["id"])["status"] == "done"


def test_errors_retry_then_block(rec):
    p = make(rec, [step("Holat", ["pipeline_overview"])])
    rec.fake.scripts += [RuntimeError("tarmoq"), RuntimeError("tarmoq"), RuntimeError("tarmoq")]
    now = NOW
    tick(rec, now)
    s = rec.db.get_plan(p["id"])["steps"][0]
    assert s["status"] == "pending" and s["attempts"] == 1 and s["wait_until"]
    assert tick(rec, now + timedelta(minutes=1)) == 0                 # kutish vaqti kelmagan
    tick(rec, now + timedelta(minutes=6))
    tick(rec, now + timedelta(minutes=30))
    p = rec.db.get_plan(p["id"])
    assert p["status"] == "blocked" and p["steps"][0]["status"] == "failed"
    assert any("to'xtadi" in n and "/reja_davom" in n for n in rec.notes)
    p = planner.resume(rec, p["id"])
    assert p["status"] == "running" and p["steps"][0]["status"] == "pending" and p["steps"][0]["attempts"] == 0


def test_wait_step_rechecks_later(rec):
    p = make(rec, [step("Javoblarni kutish", ["list_candidates"], kind="wait"), step("Hisobot", ["shortlist_report"])])
    rec.fake.scripts.append([("step_wait", {"recheck_minutes": 5, "reason": "hozircha 2 ta"})])
    tick(rec)
    s = rec.db.get_plan(p["id"])["steps"][0]
    assert s["status"] == "waiting" and s["waits"] == 1 and "hozircha 2 ta" in s["result"]
    due = datetime.fromisoformat(s["wait_until"])
    assert due - NOW == timedelta(minutes=30)                          # 30 daqiqadan kam emas
    assert tick(rec, NOW + timedelta(minutes=20)) == 0
    c = rec.db.create_candidate("telegram", 501, name="Ali")              # yangi javob keldi
    rec.db.add_message(c["id"], "candidate", "salom")
    rec.fake.scripts.append([("step_done", {"summary": "6 ta saralandi"})])
    tick(rec, NOW + timedelta(minutes=31))
    assert rec.db.get_plan(p["id"])["steps"][0]["status"] == "done"


def test_wait_step_skips_ai_when_nothing_changed(rec):
    """Kutish qadamida hech narsa o'zgarmagan bo'lsa AI chaqirilmaydi; 3 soatda bir baribir tekshiriladi."""
    p = make(rec, [step("Javoblarni kutish", ["list_candidates"], kind="wait"), step("Hisobot", ["shortlist_report"])])
    rec.fake.scripts.append([("step_wait", {"recheck_minutes": 30, "reason": "hozircha 2 ta"})])
    tick(rec)
    n = len(rec.fake.calls)
    tick(rec, NOW + timedelta(minutes=31))                                # o'zgarish yo'q — so'rov yo'q
    assert len(rec.fake.calls) == n
    s = rec.db.get_plan(p["id"])["steps"][0]
    assert s["status"] == "waiting" and s["skips"] == 1
    assert datetime.fromisoformat(s["wait_until"]) == NOW + timedelta(minutes=61)
    rec.fake.scripts.append([("step_done", {"summary": "tayyor"})])
    tick(rec, NOW + timedelta(hours=3, minutes=5))                        # majburiy qayta tekshiruv
    assert len(rec.fake.calls) > n
    assert rec.db.get_plan(p["id"])["steps"][0]["status"] == "done"


def test_failed_step_blocks_and_asks_lead(rec):
    p = make(rec, [step("Topshiriq", ["create_hiring_task"])])
    rec.fake.scripts.append([("step_failed", {"reason": "vakansiya yo'q"})])
    tick(rec)
    assert rec.db.get_plan(p["id"])["status"] == "blocked"
    assert any("vakansiya yo'q" in n for n in rec.notes)


def test_manual_step_tells_lead(rec):
    p = make(rec, [step("Yuzma-yuz suhbat", [], kind="manual")])
    tick(rec)
    assert any("sizniki" in n and "Yuzma-yuz suhbat" in n for n in rec.notes)
    tick(rec)
    assert rec.db.get_plan(p["id"])["status"] == "done"


def test_pause_cancel_and_agent_pause(rec):
    p = make(rec, [step("Holat", ["pipeline_overview"])])
    planner.pause(rec, p["id"])
    assert tick(rec) == 0
    planner.resume(rec, p["id"])
    rec.paused = True
    assert tick(rec) == 0
    rec.paused = False
    planner.cancel(rec, p["id"])
    assert tick(rec) == 0 and rec.db.get_plan(p["id"])["status"] == "cancelled"
    with pytest.raises(ValueError):
        planner.cancel(rec, p["id"])


def test_recover_requeues_running_step(rec):
    p = make(rec, [step("Holat", ["pipeline_overview"])])
    steps = p["steps"]
    steps[0]["status"] = "running"
    rec.db.update_plan(p["id"], steps=steps)
    assert planner.recover(rec) == 1 and rec.db.get_plan(p["id"])["steps"][0]["status"] == "pending"


def test_call_owner_key():
    assert planner.owner_key({"created_by": "call:123"}) == "123"
    assert planner.owner_key({"created_by": "panel:1"}) == "panel:1"


# ================================================================== rahbar buyruqlari
def test_owner_quick_commands(rec):
    p = make(rec, [step("Yozish", ["message_candidate"])])
    adm = rec.admin
    adm._owner = str(OWNER)
    assert f"Reja #{p['id']}" in adm.quick("/rejalar").text
    assert "tasdiqlandi" in adm.quick(f"/reja_ok {p['id']}").text
    assert rec.db.get_plan(p["id"])["status"] == "running"
    assert "pauza" in adm.quick(f"/reja_pauza {p['id']}").text
    assert "bekor" in adm.quick(f"/reja_bekor {p['id']}").text
    assert "Faol rejalar yo'q" in adm.quick("/rejalar").text


def test_admin_create_plan_tool_shows_plan_verbatim(rec):
    rec.fake.plans.append(plan_out([step("Holat", ["pipeline_overview"])]))
    adm = rec.admin
    adm._owner = str(OWNER)
    out, shown = asyncio.run(adm._plan_tool("create_plan", {"instruction": "Pechatnik top"}))
    assert "tuzildi" in out and shown.startswith("📋") and rec.db.list_plans()[0]["created_by"] == str(OWNER)


# ================================================================== qo'ng'iroqda topshiriq
def test_call_give_task_creates_plan_and_sends_it(rec):
    from recruiter import voicecall
    rec.fake.plans.append(plan_out([step("Holat", ["pipeline_overview"])]))
    mgr = voicecall.CallManager(rec, None, deps=SimpleNamespace(), live_factory=lambda *a: None,
                                settings_reader=lambda: {}, get_user=lambda _id: None)
    owner_s, cand_s = SimpleNamespace(owner=True, chat_id=OWNER), SimpleNamespace(owner=False, chat_id=1)

    async def main():
        assert "Faqat rahbar" in mgr.owner_lookup(cand_s, "give_task", {"instruction": "pechatnik top"})
        assert "bo'sh" in mgr.owner_lookup(owner_s, "give_task", {"instruction": " "})
        assert "qabul qilindi" in mgr.owner_lookup(owner_s, "give_task", {"instruction": "Ertaga 2 ta pechatnik top"})
        await asyncio.gather(*list(mgr._tasks))
    asyncio.run(main())
    p = rec.db.list_plans()[0]
    assert p["source"] == "call" and planner.owner_key(p) == str(OWNER)
    assert any("Qo'ng'iroqda bergan topshirig'ingiz" in n and f"Reja #{p['id']}" in n for n in rec.notes)
    cfg = voicecall.live_config(rec, {"id": None}, 5, owner=True)
    assert "give_task" in {d["name"] for t in cfg["tools"] for d in t["function_declarations"]}


# ================================================================== panel API
def test_plans_api(monkeypatch):
    os.environ["HR_AGENT_AUTOSTART"] = "0"
    monkeypatch.setenv("HR_AGENT_DATA", tempfile.mkdtemp())
    from fastapi.testclient import TestClient
    from recruiter import always_on
    monkeypatch.setattr(always_on, "is_windows", lambda: False)   # Windows CI'da ham registrga tegmaymiz

    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "HR", "username": "admin", "password": "parol123",
                                                   "company": "ALCANA", "template": "alcana"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    rec = app.state.runtime.agents[ws].rec
    fake = FakeLLM()
    rec.llm = fake
    fake.plans.append(plan_out([step("Yozish", ["message_candidate"])]))
    r = client.post("/api/plans", json={"text": "2 ta pechatnik top"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["status"] == "awaiting_approval" and p["source"] == "panel" and p["progress"] == {"done": 0, "total": 1}
    assert [x["id"] for x in client.get("/api/plans").json()] == [p["id"]]
    assert client.post(f"/api/plans/{p['id']}/approve", json={}).json()["status"] == "running"
    assert client.post(f"/api/plans/{p['id']}/approve", json={}).status_code == 409
    assert client.post(f"/api/plans/{p['id']}/nonsense", json={}).status_code == 404
    assert client.post("/api/plans/999/cancel", json={}).status_code == 404
    assert client.post(f"/api/plans/{p['id']}/cancel", json={}).json()["status"] == "cancelled"
    assert client.get("/api/plans").json() == [] and len(client.get("/api/plans?all=true").json()) == 1
    assert client.post(f"/api/plans/{p['id']}/revise", json={"text": "x"}).status_code == 409
    st = client.get("/api/always-on").json()
    assert st["supported"] is False and st["autostart"] is False
    assert client.post("/api/always-on", json={"autostart": True}).status_code == 400
    assert client.post("/api/always-on", json={"keep_awake": True}).json()["keep_awake"] is True


# ================================================================== halol yakun va real muddat
def _vac(rec):
    return next(iter(rec.cfg.vacancies))


def _shortlist(rec, vac, n):
    for i in range(n):
        c = rec.db.create_candidate("telegram", f"sl-{uuid.uuid4().hex[:6]}", vacancy=vac, name=f"Nomzod {i}")
        rec.db.set_stage(c["id"], "shortlisted", "test")


def test_wait_step_without_tools_gets_read_tools(rec):
    p = make(rec, [step("Javoblarni kutish", [], kind="wait")])
    assert p["steps"][0]["kind"] == "wait" and p["steps"][0]["tools"] == planner.WAIT_TOOLS


def test_manual_step_in_the_middle_waits_for_lead(rec):
    p = make(rec, [step("Holat", ["pipeline_overview"]), step("E'lonni tasdiqlash", [], kind="manual"),
                   step("Hisobot", ["notify_lead"])])
    rec.fake.scripts.append([("step_done", {"summary": "ok"})])
    tick(rec)
    p = rec.db.get_plan(p["id"])
    assert p["status"] == "waiting_owner" and p["steps"][1]["status"] == "owner_wait"
    assert p["steps"][2]["status"] == "pending"                       # rahbar qadamidan o'tib ketmadi
    assert any("sizniki" in n and "/reja_ok" in n for n in rec.notes)
    assert tick(rec) == 0 and not any("bajarildi" in n for n in rec.notes)
    assert "waiting_owner" in planner.ACTIVE
    p = planner.approve(rec, p["id"])                                  # «Bajardim»
    assert p["status"] == "running" and p["steps"][1]["status"] == "manual"
    rec.fake.scripts.append([("notify_lead", {"text": "natija"}), ("step_done", {"summary": "yuborildi"})])
    tick(rec)
    assert rec.db.get_plan(p["id"])["status"] == "done"


def test_owner_quick_ok_for_waiting_step(rec):
    p = make(rec, [step("E'lonni tasdiqlash", [], kind="manual"), step("Holat", ["pipeline_overview"])])
    tick(rec)
    assert rec.db.get_plan(p["id"])["status"] == "waiting_owner"
    rec.admin._owner = str(OWNER)
    out = rec.admin.quick(f"/reja_ok {p['id']}")
    assert "qabul qilindi" in out.text and rec.db.get_plan(p["id"])["status"] == "running"


def test_plan_with_empty_task_is_not_done(rec):
    """Foydalanuvchi xatosi: 0/6 saralangan bo'lsa ham "Reja bajarildi" deyilgan edi."""
    vac = _vac(rec)
    p = make(rec, [step("Topshiriq", ["create_hiring_task"]), step("Hisobot", ["shortlist_report"])])
    rec.fake.scripts += [
        [("create_hiring_task", {"vacancy": vac, "headcount": 2, "deadline": "2026-12-25"}),
         ("step_done", {"summary": "topshiriq yaratildi"})],
        [("shortlist_report", {"vacancy": vac}), ("step_done", {"summary": "hisobot (0 ta)"})]]
    tick(rec)
    p = rec.db.get_plan(p["id"])
    assert p["meta"]["task_ids"]
    s = p["steps"][1]
    assert s["status"] == "waiting" and "0/6" in s["result"]          # bo'sh hisobot "bajarildi" emas
    assert p["status"] == "running" and not any("bajarildi" in n for n in rec.notes)


def test_plan_closes_honestly_then_blocks(rec):
    vac = _vac(rec)
    p = make(rec, [step("Topshiriq", ["create_hiring_task"]), step("Xabar", ["notify_lead"])])
    rec.fake.scripts += [
        [("create_hiring_task", {"vacancy": vac, "headcount": 1, "deadline": "2026-12-25"}),
         ("step_done", {"summary": "yaratildi"})],
        [("notify_lead", {"text": "boshladim"}), ("step_done", {"summary": "xabar berildi"})]]
    tick(rec)
    p = rec.db.get_plan(p["id"])
    assert p["status"] == "running" and len(p["steps"]) == 4                # mezonni kutish + topshirish qo'shildi
    assert p["steps"][2]["kind"] == "wait" and p["meta"]["goal_rounds"] == 1
    assert any("hali bajarilmadi" in n and "0/3" in n for n in rec.notes)
    assert not any("✅" in n for n in rec.notes)
    # mezonni kutish qadami yana "bajarildi" desa ham — topshiriq tayyor emas, kutishda qoladi
    rec.fake.scripts.append([("step_done", {"summary": "tayyor"})])
    tick(rec, NOW + timedelta(hours=1))
    assert rec.db.get_plan(p["id"])["steps"][2]["status"] == "waiting"
    # nomzodlar saralandi → mezon bajarildi → topshirish → "bajarildi"
    _shortlist(rec, vac, 3)
    rec.fake.scripts += [[("step_done", {"summary": "3 ta saralandi"})],
                         [("notify_lead", {"text": "ro'yxat"}), ("step_done", {"summary": "topshirildi"})]]
    tick(rec, NOW + timedelta(hours=3))
    p = rec.db.get_plan(p["id"])
    assert p["status"] == "done" and any("✅" in n and "3/3" in n for n in rec.notes)


def test_second_miss_blocks_and_asks_lead(rec):
    vac = _vac(rec)
    p = make(rec, [step("Topshiriq", ["create_hiring_task"])])
    rec.fake.scripts.append([("create_hiring_task", {"vacancy": vac, "headcount": 1, "deadline": "2026-12-25"}),
                             ("step_done", {"summary": "yaratildi"})])
    tick(rec)
    p = rec.db.get_plan(p["id"])
    for s in p["steps"]:                     # qo'shilgan qadamlarni AI "bajardi", lekin nomzod yo'q
        s.update(status="done")
    rec.db.update_plan(p["id"], steps=p["steps"])
    tick(rec, NOW + timedelta(hours=1))
    p = rec.db.get_plan(p["id"])
    assert p["status"] == "blocked" and "0/3" in p["result"]
    assert any("yakunlanmadi" in n and "/reja_bekor" in n for n in rec.notes)
    p = planner.resume(rec, p["id"])                                   # rahbar: davom et
    assert p["status"] == "running" and p["meta"]["goal_rounds"] == 0


def test_ai_check_can_refuse_done(rec):
    p = make(rec, [step("Xabar", ["notify_lead"])])
    rec.fake.scripts += [[("notify_lead", {"text": "x"}), ("step_done", {"summary": "ok"})],
                         [("goal_not_met", {"progress": "Mezon: 5 ta, hozir 1 ta"})]]
    tick(rec)
    p = rec.db.get_plan(p["id"])
    assert p["status"] == "running" and any("hali bajarilmadi" in n and "hozir 1 ta" in n for n in rec.notes)
    verify = [c for c in rec.fake.calls if c["purpose"] == "plan_verify"][0]
    assert "goal_met" in verify["tools"] and "notify_lead" not in verify["tools"]


def test_ai_check_confirms_done(rec):
    make(rec, [step("Xabar", ["notify_lead"])])
    rec.fake.scripts += [[("notify_lead", {"text": "x"}), ("step_done", {"summary": "ok"})],
                         [("goal_met", {"summary": "5 ta saralangan, ro'yxat yuborildi"})]]
    tick(rec)
    assert any("✅" in n and "5 ta saralangan" in n for n in rec.notes)


def _deadline_plan(rec, deadline, *, new=True, realistic=True, note=""):
    out = plan_out([step("Topshiriq", ["create_hiring_task"])])
    out.deadline, out.needs_new_candidates, out.realistic, out.realistic_note = deadline, new, realistic, note
    rec.fake.plans.append(out)
    return asyncio.run(planner.create_plan(rec, "20 daqiqa ichida 2 ta harf yasovchi top", source="telegram",
                                           created_by=str(OWNER), now=NOW))


def test_short_deadline_asks_for_more_time(rec):
    p = _deadline_plan(rec, "2026-12-15 11:20")
    assert p["status"] == "needs_info" and p["questions"][0].startswith(planner.DEADLINE_MARK)
    assert "20 daqiqa" in p["questions"][0] and "uzaytiraymi" in p["questions"][0]
    assert p["meta"]["deadline_local"] == "15.12.2026 11:20" and p["meta"]["suggested"]
    assert "Muddat" in planner.format_plan(p)
    # rahbar javob berdi — muddat savoli qayta berilmaydi
    out = plan_out([step("Topshiriq", ["create_hiring_task"])])
    out.deadline, out.needs_new_candidates = "2026-12-18", True
    rec.fake.plans.append(out)
    p = asyncio.run(planner.revise_plan(rec, p["id"], "Mayli, 18-dekabrgacha", now=NOW))
    assert p["status"] == "running" and p["questions"] == [] and p["meta"]["deadline_local"].startswith("18.12.2026")


def test_realistic_deadline_starts_at_once(rec):
    p = _deadline_plan(rec, "2026-12-19")
    assert p["status"] == "running" and p["meta"]["deadline_local"].startswith("19.12.2026")
    assert planner.plan_json(p)["deadline"].startswith("19.12.2026")


def test_existing_candidates_short_deadline_ok_but_ai_doubt_asks(rec):
    assert _deadline_plan(rec, "2026-12-15 15:00", new=False)["status"] == "running"
    p = _deadline_plan(rec, "2026-12-20", realistic=False, note="bu soha bo'yicha mutaxassis kam")
    assert p["status"] == "needs_info" and "mutaxassis kam" in p["questions"][0]


def test_overdue_plan_tells_lead_once(rec):
    p = _deadline_plan(rec, "2026-12-19")
    rec.fake.scripts.append([("step_wait", {"recheck_minutes": 600, "reason": "kutilmoqda"})])
    late = NOW + timedelta(days=5)
    tick(rec, late)
    tick(rec, late + timedelta(minutes=5))
    notes = [n for n in rec.notes if "muddati" in n and "o'tdi" in n]
    assert len(notes) == 1 and f"/reja_bekor {p['id']}" in notes[0]


def test_post_approval_completes_lead_step(rec):
    vac = _vac(rec)
    p = make(rec, [step("E'lonni tasdiqlash", [], kind="manual", detail="Panelda e'lonni tasdiqlang"),
                   step("Holat", ["pipeline_overview"])])
    tick(rec)
    post = rec.db.add_post(vac, "matn", ["@kanal"])
    planner._meta_add(rec, p["id"], "post_ids", [post["id"]])
    tick(rec)
    assert rec.db.get_plan(p["id"])["status"] == "waiting_owner"     # hali tasdiqlanmagan
    rec.db.update_post(post["id"], status="sent")
    rec.fake.scripts.append([("step_done", {"summary": "ok"})])
    tick(rec)
    p = rec.db.get_plan(p["id"])
    assert p["steps"][0]["status"] == "manual" and "tasdiqlandi" in p["steps"][0]["result"]
    assert p["status"] == "done"


def test_short_hiring_task_warns_agent(rec):
    from recruiter import admin
    from recruiter.hiring import _today
    agent = admin.AdminAgent(rec)
    res, _ = asyncio.run(agent._run_tool("create_hiring_task", {"vacancy": _vac(rec), "headcount": 2,
                                                                 "deadline": _today(rec).isoformat()}))
    assert "DIQQAT" in res and "muddat" in res
    res, _ = asyncio.run(agent._run_tool("create_hiring_task", {
        "vacancy": _vac(rec), "headcount": 2, "deadline": (_today(rec) + timedelta(days=5)).isoformat()}))
    assert "DIQQAT" not in res
