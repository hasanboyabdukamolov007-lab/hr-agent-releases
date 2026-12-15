"""HR rahbari topshiriqlari: "N ta X kerak, D sanagacha" → agent ishlaydi → tayyor ro'yxat topshiriladi.

Topshiriq holati deterministik hisoblanadi (bazadagi baholashlardan), AI'siz:
- goal      — HRga tanlash uchun kerakli saralangan nomzodlar soni (har o'ringa SHORTLIST_PER_SEAT ta)
- risk      — dedlaynga qolgan vaqt va hozirgi tezlikka qarab: ok | risk | overdue
E'lon qoralamasi avtomatik tayyorlanadi, lekin kanalga FAQAT panel tasdig'idan keyin chiqadi.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from . import reports
from .db import parse_iso
from .stages import IN_PROGRESS

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger("recruiter.hiring")
SHORTLIST_PER_SEAT = 3          # bitta o'ringa HR 3 ta saralangan nomzoddan tanlaydi
REPOST_AFTER_DAYS = 3           # oqim bo'lmasa, yangi e'lon qoralamasi taklif qilinadi


def _today(rec: "Recruiter") -> date:
    off = rec.cfg.company.utc_offset_hours
    return (datetime.now(timezone.utc) + timedelta(hours=off)).date()


def progress(rec: "Recruiter", task: dict) -> dict:
    """Topshiriq holati: nechta saralangan, nechta jarayonda, dedlaynga necha kun, xavf darajasi."""
    since = parse_iso(task["created_at"]) or datetime.now(timezone.utc)
    short = in_work = total = 0
    for c in rec.db.list_candidates(vacancy=task["vacancy"], limit=5000):
        created = parse_iso(c.get("created_at"))
        if created and created < since - timedelta(days=30):   # juda eski bazani hisobga olmaymiz
            continue
        total += 1
        if c["stage"] in ("shortlisted", "interview", "hired"):
            short += 1
        elif c["stage"] in IN_PROGRESS or c["stage"] == "lead":
            in_work += 1
    goal = max(1, int(task["headcount"])) * SHORTLIST_PER_SEAT
    try:
        deadline = date.fromisoformat(task["deadline"])
    except ValueError:
        deadline = _today(rec)
    today = _today(rec)
    days_left = (deadline - today).days
    span = max(1, (deadline - since.date()).days)
    elapsed = min(1.0, max(0.0, (today - since.date()).days / span))
    pct = min(100, round(short * 100 / goal))
    if task["status"] in ("delivered", "cancelled"):
        risk = "done"
    elif days_left < 0:
        risk = "overdue"
    elif short < goal and (days_left <= 1 or (elapsed >= 0.5 and pct < elapsed * 100 * 0.6)):
        risk = "risk"
    else:
        risk = "ok"
    return {"shortlisted": short, "in_work": in_work, "total": total, "goal": goal, "percent": pct,
            "days_left": days_left, "risk": risk, "ready": short >= goal}


def tasks_with_progress(rec: "Recruiter", statuses: tuple[str, ...] | None = None) -> list[dict]:
    out = []
    for t in rec.db.list_tasks(statuses):
        v = rec.cfg.vacancy(t["vacancy"])
        out.append({**t, "vacancy_title": v.title if v else t["vacancy"], "progress": progress(rec, t)})
    return out


async def draft_post(rec: "Recruiter", vacancy: str, task_id: int | None = None, link: str = "") -> dict:
    """AI e'lon matnini yozadi va tasdiq navbatiga qo'yadi (kanalga o'zi chiqarmaydi)."""
    text = (await rec.generate_vacancy_post(vacancy)).strip()
    chats = [str(c) for c in rec.cfg.sources.post_chats]
    post = rec.db.add_post(vacancy, text, chats, task_id=task_id)
    if link:
        rec.db.update_post(post["id"], text=f"{text}\n\n👉 Ariza: {link.replace('%23P0', f'%23P{post['id']}')}")
    return rec.db.get_post(post["id"])  # type: ignore[return-value]


async def tick(rec: "Recruiter", apply_link=None) -> None:
    """Scheduler har daqiqada chaqiradi: tayyor bo'lgan topshiriqlar, dedlayn ogohlantirishi, e'lon qoralamasi."""
    for t in rec.db.list_tasks(("active",)):
        p = progress(rec, t)
        if p["ready"]:
            rec.db.update_task(t["id"], status="ready")
            await rec.notify(f"✅ Topshiriq #{t['id']} tayyor: {t['vacancy']} — {p['shortlisted']} ta saralangan nomzod. "
                             "Panelda ro'yxatni ko'rib, HR ga topshiring.")
            continue
        key = f"task_warn_{t['id']}_{p['risk']}"
        if p["risk"] in ("risk", "overdue") and not rec.db.kv_get(key):
            rec.db.kv_set(key, "1")
            await rec.notify(f"⚠️ Topshiriq #{t['id']} ({t['vacancy']}): {p['shortlisted']}/{p['goal']} saralangan, "
                             f"dedlaynga {p['days_left']} kun. E'lonni kengroq kanallarga chiqarish tavsiya etiladi.")
        if rec.llm.blocked() or not rec.cfg.vacancy(t["vacancy"]):
            continue
        recent = [x for x in rec.db.list_posts(vacancy=t["vacancy"], limit=5)
                  if x["status"] in ("draft", "sending")
                  or (parse_iso(x.get("sent_at") or x["created_at"]) or datetime.min.replace(tzinfo=timezone.utc))
                  > datetime.now(timezone.utc) - timedelta(days=REPOST_AFTER_DAYS)]
        if not recent and p["in_work"] < max(3, p["goal"]):
            try:
                link = apply_link(0) if apply_link else ""
                await draft_post(rec, t["vacancy"], t["id"], link)
                rec.db.log(None, "post_drafted", f"topshiriq #{t['id']}")
            except Exception:  # noqa: BLE001
                log.exception("E'lon qoralamasi tayyorlanmadi (topshiriq #%s)", t["id"])


def handoff(rec: "Recruiter", task_id: int) -> list[Path]:
    """HR rahbariga topshirish: Word (eng saralari, batafsil) + Excel (hammasi). Topshiriq 'delivered' bo'ladi."""
    t = rec.db.get_task(task_id)
    if not t:
        raise ValueError("task_not_found")
    out = rec.settings.reports_dir
    files = [reports.export_docx(rec.cfg, rec.db, out, t["vacancy"], top_n=max(5, int(t["headcount"]) * 3)),
             reports.export_xlsx(rec.cfg, rec.db, out, t["vacancy"])]
    rec.db.update_task(task_id, status="delivered", delivered_at=datetime.now(timezone.utc).isoformat())
    rec.db.log(None, "handoff", f"topshiriq #{task_id}")
    return files


def channel_ranking(rec: "Recruiter") -> list[dict]:
    """Kanallar samaradorligi: qayerdan ko'p va sifatli nomzod kelyapti (saralanganlar ulushi)."""
    stats = rec.db.source_stats()
    posted: dict[str, int] = {}
    for p in rec.db.list_posts(("sent",), limit=500):
        for chat, r in (p.get("result") or {}).items():
            if r == "ok":
                posted[chat] = posted.get(chat, 0) + 1
    chats = set(stats) | set(posted) | {str(c) for c in rec.cfg.sources.post_chats}
    rows = []
    for c in chats:
        s = stats.get(c, {"candidates": 0, "shortlisted": 0})
        rows.append({"chat": c, "posts": posted.get(c, 0), **s,
                     "quality": round(s["shortlisted"] * 100 / s["candidates"]) if s["candidates"] else 0})
    rows.sort(key=lambda r: (-r["shortlisted"], -r["candidates"], r["chat"]))
    return rows
