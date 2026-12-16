"""2.5.0: 24/7 ishlash uchun xizmat ishlari — fon vazifasining "yurak urishi" va bazaning kunlik zaxira nusxasi.
Hech biri AI chaqirmaydi."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .db import DB, now_iso, parse_iso

log = logging.getLogger("recruiter.upkeep")

HEARTBEAT_KEY = "sched_tick_at"
STALE_AFTER = timedelta(minutes=10)   # fon vazifasi shuncha vaqt ishlamasa — panelda ogohlantirish
BACKUP_KEEP = 7                      # nechta kunlik nusxa saqlanadi
BACKUP_PREFIX = "recruiter-"


def heartbeat(db: DB) -> None:
    db.kv_set(HEARTBEAT_KEY, now_iso())


def scheduler_state(db: DB, now: datetime | None = None) -> dict:
    """{"ok": bool | None, "last": ISO}: None — hali bir marta ham ishlamagan (endigina ishga tushdi)."""
    last = db.kv_get(HEARTBEAT_KEY)
    at = parse_iso(last)
    if at is None:
        return {"ok": None, "last": None}
    now = now or datetime.now(timezone.utc)
    return {"ok": now - at <= STALE_AFTER, "last": last}


def backups_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "backups"


def daily_backup(db: DB, data_dir: Path, *, today: str | None = None, keep: int = BACKUP_KEEP) -> Path | None:
    """Kuniga bir marta bazaning nusxasi (data/backups/recruiter-YYYY-MM-DD.db), eng yangi `keep` tasi qoladi.
    → yangi nusxa yo'li yoki None (bugun allaqachon olingan)."""
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    folder = backups_dir(data_dir)
    dest = folder / f"{BACKUP_PREFIX}{today}.db"
    if dest.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    db.backup_to(tmp)
    tmp.replace(dest)                 # yarim yozilgan nusxa hech qachon "tayyor" ko'rinmaydi
    olds = sorted(folder.glob(f"{BACKUP_PREFIX}*.db"))
    for p in olds[:-keep] if keep > 0 else []:
        try:
            p.unlink()
        except OSError:
            log.warning("Eski zaxira nusxa o'chirilmadi: %s", p)
    log.info("Baza zaxira nusxasi: %s", dest)
    return dest
