"""2.3.1: keraksiz chatlarni tozalash, rad etilganlarga o'zi yozmaslik, qayta tanishtirmaslik — tarmoqsiz.

Ishga tushirish:  python -m pytest tests/test_cleanup.py -q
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

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from recruiter import cleanup, prompts  # noqa: E402

OWNER = 777
OLD = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")


@pytest.fixture()
def rec(monkeypatch, tmp_path):
    from recruiter.core import Recruiter
    from recruiter.settings import create_workspace, load_settings
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path / "app"))
    slug = f"cl-{uuid.uuid4().hex[:8]}"
    create_workspace(slug, template="gift-master")
    (tmp_path / "data").mkdir()
    r = Recruiter.create(replace(load_settings(slug), data_dir=tmp_path / "data", tg_owner_ids=[OWNER]))
    r.notes = []

    async def note(text, files=None):
        r.notes.append(text)
    monkeypatch.setattr(r, "notify", note)
    r.cleaned = []

    async def cleaner(cand):
        r.cleaned.append(cand["id"])
    r.chat_cleaners["telegram"] = cleaner
    return r


def cand(rec, ext, stage, *, old=True, note=False, channel="telegram"):
    db = rec.db
    c = db.create_candidate(channel, ext, full_name=f"Odam {ext}", stage=stage, source="inbound")
    db.add_message(c["id"], "candidate", "Salom")
    db.add_message(c["id"], "agent", "Assalomu alaykum, men AI yordamchiman")
    if note:
        db.add_message(c["id"], "note", "HR eslatmasi: telefon qilib bo'lmadi")
    if old:
        db._x("UPDATE messages SET created_at=? WHERE candidate_id=?", (OLD, c["id"]))
    return db.get_candidate(c["id"])


# ================================================================== qaysi chatlar
def test_eligible_only_closed_and_idle_chats(rec):
    rej = cand(rec, 1001, "rejected")
    dec = cand(rec, 1002, "declined")
    cand(rec, 1003, "rejected", old=False)              # yangi xabar bor — kirmaydi
    cand(rec, 1004, "screening")                        # jarayonda — kirmaydi
    cand(rec, OWNER, "not_candidate")                   # rahbar — hech qachon kirmaydi
    busy = cand(rec, 1005, "unresponsive")
    rec.db._x("INSERT INTO scheduled_calls (target, tg_user_id, candidate_id, due_at, purpose, status, attempts, "
              "created_by, created_at) VALUES ('candidate', NULL, ?, ?, 'x', 'pending', 0, 't', ?)",
              (busy["id"], OLD, OLD))
    ids = [e["id"] for e in cleanup.eligible(rec)]
    assert sorted(ids) == sorted([rej["id"], dec["id"]])
    assert cleanup.eligible(rec, days=60) == []          # chegara sozlamadan olinadi


def test_clear_keeps_card_summary_and_notes(rec):
    c = cand(rec, 1001, "rejected", note=True)
    rec.db.update_candidate(c["id"], score=4.5, verdict="Tajribasi kam")
    res = asyncio.run(cleanup.clear(rec, [c["id"], 999999]))
    assert res["cleared"] == [c["id"]] and res["skipped"] == [999999] and res["failed"] == []
    assert rec.cleaned == [c["id"]]
    left = rec.db.get_messages(c["id"])
    assert [m["role"] for m in left] == ["note"]
    after = rec.db.get_candidate(c["id"])
    assert after["score"] == 4.5 and after["verdict"] == "Tajribasi kam" and after["stage"] == "rejected"
    assert after["progress"]["chat_cleared_at"]
    assert any(e["kind"] == "chat_cleared" for e in rec.db.events(c["id"]))
    assert cleanup.eligible(rec) == []                   # tozalangani qayta chiqmaydi


def test_clear_rechecks_and_keeps_history_on_telegram_error(rec):
    c = cand(rec, 1001, "rejected")
    fresh = cand(rec, 1002, "rejected", old=False)

    async def broken(_cand):
        raise RuntimeError("FLOOD_WAIT")
    rec.chat_cleaners["telegram"] = broken
    res = asyncio.run(cleanup.clear(rec, [c["id"], fresh["id"]]))
    assert res["cleared"] == [] and res["skipped"] == [fresh["id"]]
    assert res["failed"][0]["id"] == c["id"] and "FLOOD_WAIT" in res["failed"][0]["error"]
    assert len(rec.db.get_messages(c["id"])) == 2         # Telegram xato — baza o'chmaydi

    rec.chat_cleaners.clear()                             # Telegram ulanmagan
    res = asyncio.run(cleanup.clear(rec, [c["id"]]))
    assert res["failed"][0]["error"] == "Telegram ulanmagan"
    assert len(rec.db.get_messages(c["id"])) == 2


# ================================================================== rahbar tasdig'i
def test_nothing_is_proposed_or_deleted_until_enabled_and_confirmed(rec):
    c = cand(rec, 1001, "rejected")
    assert asyncio.run(cleanup.propose(rec)) is False     # sozlama o'chiq
    assert rec.notes == [] and rec.cleaned == []
    assert "o'chirilgan" in asyncio.run(cleanup.confirm(rec))

    cleanup.set_settings(rec, enabled=True, days=7)
    assert asyncio.run(cleanup.propose(rec)) is True
    assert asyncio.run(cleanup.propose(rec)) is False     # kuniga bir marta
    text = rec.notes[0]
    assert f"#{c['id']}" in text and "/tozalash" in text and "panelda qoladi" in text
    assert rec.cleaned == [] and len(rec.db.get_messages(c["id"])) == 2   # taklif o'chirmaydi

    reply = asyncio.run(rec.admin.handle(str(OWNER), "/tozalash"))
    assert "1 ta chat tozalandi" in reply.text
    assert rec.cleaned == [c["id"]]
    assert "ro'yxat yo'q" in asyncio.run(cleanup.confirm(rec))


def test_turning_off_drops_pending_list(rec):
    cand(rec, 1001, "rejected")
    cleanup.set_settings(rec, enabled=True)
    asyncio.run(cleanup.propose(rec))
    cleanup.set_settings(rec, enabled=False)
    assert "o'chirilgan" in asyncio.run(cleanup.confirm(rec))
    assert rec.cleaned == []


def test_settings_are_clamped(rec):
    assert cleanup.get_settings(rec) == {"enabled": False, "days": 7}
    assert cleanup.set_settings(rec, days=0)["days"] == 1
    assert cleanup.set_settings(rec, days=9999)["days"] == 365


# ================================================================== rad etilganlar
def test_agent_never_messages_or_invites_rejected_candidates(rec):
    c = cand(rec, 1001, "rejected", old=False)
    sent = []

    async def sender(cnd, text, **_kw):
        sent.append(text)
    rec.senders["telegram"] = sender
    agent = rec.admin
    agent._owner = str(OWNER)
    out, _ = asyncio.run(agent._run_tool("message_candidate", {"candidate_id": c["id"], "text": "Yana bir imkoniyat"}))
    assert "rad etilgan" in out
    out, _ = asyncio.run(agent._run_tool("invite_to_interview", {"candidate_id": c["id"], "when": "ertaga 10:00",
                                                                  "extra": ""}))
    assert "rad etilgan" in out
    assert sent == []
    ok = cand(rec, 1002, "screening", old=False)
    out, _ = asyncio.run(agent._run_tool("message_candidate", {"candidate_id": ok["id"], "text": "Salom"}))
    assert out == "Yuborildi." and sent == ["Salom"]


def test_owner_call_tool_runs_admin_tools(rec):
    c = cand(rec, 1001, "screening", old=False)
    out, files = asyncio.run(rec.admin.call_tool(str(OWNER), "set_stage", {"candidate_id": c["id"],
                                                                            "stage": "reserve", "note": "qo'ng'iroq"}))
    assert "Zaxira" in out or "reserve" in out.lower() or "bosqichi" in out
    assert rec.db.get_candidate(c["id"])["stage"] == "reserve" and files == []
    out, _ = asyncio.run(rec.admin.call_tool(str(OWNER), "list_plans", {"all": None}))
    assert isinstance(out, str)


# ================================================================== qayta tanishtirmaslik (matn)
def test_text_agent_introduces_itself_only_once(rec):
    iv = rec.interviewer
    plan = iv.plan
    c = rec.db.create_candidate("telegram", 2001, full_name="Yangi", stage="new", source="inbound")
    assert "tanishtir" in iv._instruction(c, plan(c))
    rec.db.add_message(c["id"], "agent", "Assalomu alaykum, men AI yordamchiman")   # masalan, qo'ng'iroqdan keyin
    c = rec.db.get_candidate(c["id"])
    instr = iv._instruction(c, plan(c))
    assert "o'zingni tanishtir" not in instr and "salomlash va tanishtirish" not in instr


def test_interviewer_rules_forbid_repeat_intro():
    src = Path(prompts.__file__).read_text(encoding="utf-8")
    assert "qayta tanishtirma" in src


# ================================================================== panel
def test_cleanup_api():
    from test_panel import agent_of, fresh_client
    client, app = fresh_client()
    agent = agent_of(client, app)
    r = client.get("/api/cleanup").json()
    assert r["enabled"] is False and r["days"] == 7 and r["items"] == [] and "rejected" in r["stages"]
    assert client.post("/api/cleanup/settings", json={"enabled": True, "days": 3}).json() == {"enabled": True,
                                                                                              "days": 3}
    db = agent.rec.db
    c = db.create_candidate("simulator", "s1", full_name="Sim", stage="rejected", source="inbound")
    db.add_message(c["id"], "candidate", "salom")
    db._x("UPDATE messages SET created_at=? WHERE candidate_id=?", (OLD, c["id"]))
    items = client.get("/api/cleanup").json()["items"]
    assert [i["id"] for i in items] == [c["id"]] and items[0]["messages"] == 1
    assert client.post("/api/cleanup/run", json={"ids": []}).status_code == 400
    res = client.post("/api/cleanup/run", json={"ids": [c["id"]]}).json()
    assert res["cleared"] == [c["id"]] and db.get_messages(c["id"]) == []
    assert db.get_candidate(c["id"]) is not None
