"""Keraksiz chatlarni tozalash (2.3.1).

Qaysi chatlar: bosqichi rad etilgan / nomzod emas / o'zi rad etgan / javob bermagan, va oxirgi yozishmadan
beri N kun (sozlama, standart 7) o'tgan nomzodlar. Rahbar, rejalashtirilgan qo'ng'iroqi bor nomzod va allaqachon
tozalangan (yangi xabarsiz) chatlar kirmaydi.

Nima o'chadi: Telegramdagi chat faqat agent akkauntida (revoke=False — nomzodda yozishma qoladi) va bazadagi
yozishma tarixi (HR ichki eslatmalari qoladi). Nomzod kartasi, profili, ball, xulosa va hodisalar panelda qoladi.

Hech narsa jimgina o'chmaydi: sozlama rahbar tomonidan yoqiladi; kuniga bir marta rahbarga ro'yxat yuboriladi va
u /tozalash deb tasdiqlagandagina (yoki panelda belgilab "O'chirish" bosganda) o'chiriladi.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from .db import now_iso, parse_iso
from .stages import label
from .textutil import local_now

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger("recruiter.cleanup")

STAGES = ("rejected", "not_candidate", "declined", "unresponsive")
DEFAULT_DAYS = 7
MIN_DAYS, MAX_DAYS = 1, 365
KV_ENABLED = "chat_cleanup"
KV_DAYS = "chat_cleanup_days"
KV_PROPOSAL = "chat_cleanup_proposal"      # {"ids": [...], "at": iso} — rahbarga ko'rsatilgan ro'yxat
KV_PROPOSED_ON = "chat_cleanup_proposed_on"  # mahalliy sana: kuniga bir marta
LIST_LIMIT = 30


def get_settings(rec: "Recruiter") -> dict:
    days = rec.db.kv_get(KV_DAYS, DEFAULT_DAYS)
    try:
        days = max(MIN_DAYS, min(MAX_DAYS, int(days)))
    except (TypeError, ValueError):
        days = DEFAULT_DAYS
    return {"enabled": bool(rec.db.kv_get(KV_ENABLED, False)), "days": days}


def set_settings(rec: "Recruiter", *, enabled: bool | None = None, days: int | None = None) -> dict:
    if enabled is not None:
        rec.db.kv_set(KV_ENABLED, bool(enabled))
        if not enabled:
            rec.db.kv_set(KV_PROPOSAL, None)
    if days is not None:
        rec.db.kv_set(KV_DAYS, max(MIN_DAYS, min(MAX_DAYS, int(days))))
    return get_settings(rec)


def _name(c: dict) -> str:
    return c.get("full_name") or (f"@{c['username']}" if c.get("username") else f"#{c['id']}")


def eligible(rec: "Recruiter", now: datetime | None = None, days: int | None = None) -> list[dict]:
    """Tozalash mumkin bo'lgan chatlar (eng eskisi birinchi)."""
    db = rec.db
    now = now or datetime.now(timezone.utc)
    days = days if days is not None else get_settings(rec)["days"]
    cutoff = now - timedelta(days=days)
    owners = {str(x) for x in (rec.settings.tg_owner_ids or [])}
    busy = {r.get("candidate_id") for r in db.list_scheduled_calls(upcoming_only=True)}
    out = []
    for c in db.list_candidates(stages=list(STAGES), limit=5000, order="updated"):
        if str(c.get("external_id")) in owners or c["id"] in busy:
            continue
        chat = [m for m in db.get_messages(c["id"]) if m["role"] != "note"]
        if not chat:
            continue                         # tozalanadigan narsa yo'q (yoki allaqachon tozalangan)
        ref = chat[-1]
        if rec.ignored(c):
            # Javob berilmaydigan (rad etilgan) odam yozishda davom etsa ham ro'yxatdan chiqib ketmasin:
            # bizning oxirgi xabarimiz (bo'lmasa — birinchi xabar) hisobga olinadi
            ours = [m for m in chat if m["role"] in ("agent", "hr")]
            ref = ours[-1] if ours else chat[0]
        last = parse_iso(ref["created_at"])
        if last is None or last > cutoff:
            continue
        out.append({"id": c["id"], "name": _name(c), "stage": c["stage"], "stage_label": label(c["stage"]),
                    "vacancy": c.get("vacancy"), "channel": c.get("channel"), "messages": len(chat),
                    "last_at": chat[-1]["created_at"], "score": c.get("score")})
    out.sort(key=lambda e: e["last_at"])
    return out


async def clear(rec: "Recruiter", ids) -> dict:
    """Belgilangan chatlarni tozalaydi. Har biri qayta tekshiriladi (ro'yxat eskirgan bo'lishi mumkin)."""
    db = rec.db
    ok = {e["id"] for e in eligible(rec)}
    cleared, failed, skipped = [], [], []
    for raw in ids or []:
        try:
            cid = int(raw)
        except (TypeError, ValueError):
            continue
        if cid not in ok:
            skipped.append(cid)
            continue
        cand = db.get_candidate(cid)
        if cand is None:
            skipped.append(cid)
            continue
        cleaner = getattr(rec, "chat_cleaners", {}).get(cand["channel"])
        if cleaner is None and cand["channel"] == "telegram":
            failed.append({"id": cid, "error": "Telegram ulanmagan"})
            continue
        if cleaner is not None:
            try:
                await cleaner(cand)
            except Exception as e:  # noqa: BLE001
                log.warning("Chat #%s Telegram'da o'chirilmadi", cid, exc_info=True)
                failed.append({"id": cid, "error": str(e)[:200]})
                continue
        n = db.delete_chat_messages(cid)
        prog = dict(cand.get("progress") or {})
        prog["chat_cleared_at"] = now_iso()
        db.update_candidate(cid, progress=prog)
        db.log(cid, "chat_cleared", f"{n} ta xabar o'chirildi (karta va xulosa saqlandi)")
        cleared.append(cid)
    if cleared or failed:
        log.info("Chat tozalash: %d ta tozalandi, %d ta xato, %d ta o'tkazildi", len(cleared), len(failed),
                 len(skipped))
    return {"cleared": cleared, "failed": failed, "skipped": skipped}


def proposal_text(rec: "Recruiter", items: list[dict], days: int) -> str:
    lines = [f"🧹 Keraksiz chatlar: {len(items)} ta (rad etilgan, nomzod emas, o'zi voz kechgan yoki javob bermagan; "
             f"{days} kundan beri yozishma yo'q):"]
    for e in items[:LIST_LIMIT]:
        lines.append(f"#{e['id']} {e['name']} — {e['stage_label']}, {e['messages']} ta xabar")
    if len(items) > LIST_LIMIT:
        lines.append(f"… yana {len(items) - LIST_LIMIT} ta (panelda: Sozlamalar → Hisobim → Chatlarni tozalash)")
    lines.append("\nTasdiqlasangiz /tozalash deb yozing: Telegramdagi chatlar faqat agent tomonida va yozishma tarixi "
                 "o'chiriladi. Nomzod kartasi, ball va xulosa panelda qoladi. Tozalamaslik uchun hech narsa qilmang.")
    return "\n".join(lines)


async def propose(rec: "Recruiter", now: datetime | None = None) -> bool:
    """Sozlama yoqilgan bo'lsa, kuniga bir marta rahbarga tozalanadigan chatlar ro'yxatini yuboradi."""
    conf = get_settings(rec)
    if not conf["enabled"]:
        return False
    today = local_now(rec.cfg.company.utc_offset_hours).date().isoformat()
    if rec.db.kv_get(KV_PROPOSED_ON) == today:
        return False
    rec.db.kv_set(KV_PROPOSED_ON, today)
    items = eligible(rec, now=now, days=conf["days"])
    if not items:
        rec.db.kv_set(KV_PROPOSAL, None)
        return False
    rec.db.kv_set(KV_PROPOSAL, {"ids": [e["id"] for e in items], "at": now_iso()})
    await rec.notify(proposal_text(rec, items, conf["days"]))
    return True


async def confirm(rec: "Recruiter") -> str:
    """Rahbarning /tozalash buyrug'i: oxirgi ko'rsatilgan ro'yxatni tozalaydi."""
    prop = rec.db.kv_get(KV_PROPOSAL) or {}
    ids = prop.get("ids") or []
    if not ids:
        if not get_settings(rec)["enabled"]:
            return ("Chatlarni tozalash o'chirilgan. Yoqish: panel → Sozlamalar → Hisobim → Chatlarni tozalash "
                    "(yoki u yerda ro'yxatni ko'rib, o'zingiz belgilab o'chirishingiz mumkin).")
        return "Hozir tozalash uchun ro'yxat yo'q. Ro'yxat kuniga bir marta yuboriladi."
    rec.db.kv_set(KV_PROPOSAL, None)
    res = await clear(rec, ids)
    parts = [f"🧹 {len(res['cleared'])} ta chat tozalandi (nomzod kartalari va xulosalar panelda qoldi)."]
    if res["skipped"]:
        parts.append(f"{len(res['skipped'])} tasi o'tkazib yuborildi: ro'yxatdan keyin yangi xabar kelgan yoki "
                     "holati o'zgargan.")
    if res["failed"]:
        parts.append("O'chmadi: " + ", ".join(f"#{f['id']} ({f['error']})" for f in res["failed"][:10]))
    return "\n".join(parts)
