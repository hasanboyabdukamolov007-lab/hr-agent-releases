"""2.11.0: kanallar sozlamasi va holati bazada. Maxfiy qiymatlar (token, parol) faqat shifrlangan holda saqlanadi
va panelga hech qachon qaytmaydi — faqat «o'rnatilgan» belgisi va oxirgi 4 belgisi."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..store import _load_key, seal, unseal
from .base import KINDS, WINDOW_DEFAULT, WINDOW_MAX, ChannelError

if TYPE_CHECKING:
    from ..db import DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (            -- 2.11.0: qo'shimcha kanallar (har turdan bittadan)
    kind        TEXT PRIMARY KEY,
    enabled     INTEGER NOT NULL DEFAULT 0,
    config      TEXT NOT NULL DEFAULT '{}',        -- JSON: maxfiy bo'lmagan sozlamalar
    secret      TEXT NOT NULL DEFAULT '',          -- shifrlangan JSON (tokenlar, parol)
    status      TEXT NOT NULL DEFAULT 'off',       -- off | on | error
    last_error  TEXT NOT NULL DEFAULT '',
    last_ok     TEXT,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_events (      -- takror kelgan xabarni ikki marta qayta ishlamaslik uchun
    kind      TEXT NOT NULL,
    event_id  TEXT NOT NULL,
    at        TEXT NOT NULL,
    PRIMARY KEY (kind, event_id)
);
CREATE TABLE IF NOT EXISTS channel_contacts (    -- javob oynasi va javob konteksti
    kind         TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    name         TEXT NOT NULL DEFAULT '',
    last_in_at   TEXT,
    last_out_at  TEXT,
    meta         TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (kind, external_id)
);
CREATE TABLE IF NOT EXISTS channel_outbox (      -- sayt chati: tashrif buyuruvchi oladigan javoblar navbati
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    text         TEXT NOT NULL,
    at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_channel_outbox ON channel_outbox(kind, external_id, id);
"""

# Panelda tahrirlanadigan maxfiy bo'lmagan maydonlar (turi bilan). Qolganlarini panel o'zgartira olmaydi.
CONFIG_FIELDS: dict[str, dict[str, type]] = {
    "tgbot": {},
    "whatsapp": {"phone_number_id": str, "waba_id": str},
    "instagram": {"ig_user_id": str},
    "messenger": {"page_id": str},
    "youtube": {"client_id": str, "reply_cap": int, "poll_minutes": int, "mode": str, "reply_text": str,
                "keywords": str},
    "email": {"imap_host": str, "imap_port": int, "smtp_host": str, "smtp_port": int, "username": str,
              "address": str, "from_name": str},
    "webchat": {"origins": list, "title": str, "greeting": str, "color": str, "lang": str},
}
SECRET_FIELDS: dict[str, tuple[str, ...]] = {
    "tgbot": ("token",),
    "whatsapp": ("access_token", "app_secret"),
    "instagram": ("access_token", "app_secret"),
    "messenger": ("page_token", "app_secret"),
    "youtube": ("client_secret",),
    "email": ("password",),
    "webchat": (),
}
# Ulanish uchun majburiy maydonlar
REQUIRED: dict[str, tuple[str, ...]] = {
    "tgbot": ("token",),
    "whatsapp": ("phone_number_id", "access_token", "app_secret"),
    "instagram": ("ig_user_id", "access_token", "app_secret"),
    "messenger": ("page_id", "page_token", "app_secret"),
    "youtube": ("client_id", "client_secret"),
    "email": ("imap_host", "smtp_host", "username", "password"),
    "webchat": ("origins",),
}
EVENTS_KEEP = timedelta(days=7)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _loads(s: str | None, default: Any) -> Any:
    try:
        v = json.loads(s or "")
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _clean_value(kind: str, key: str, value: Any, typ: type) -> Any:
    if typ is int:
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise ChannelError("bad_field", key) from None
        limits = {"imap_port": (1, 65535), "smtp_port": (1, 65535), "reply_cap": (0, 200), "poll_minutes": (5, 1440)}
        lo, hi = limits.get(key, (0, 10**6))
        if not lo <= v <= hi:
            raise ChannelError("bad_field", key)
        return v
    if typ is list:
        items = value if isinstance(value, list) else str(value or "").replace(",", "\n").splitlines()
        out = []
        for it in items:
            it = str(it).strip().rstrip("/")
            if it and it not in out:
                if not it.startswith(("https://", "http://localhost", "http://127.0.0.1")) or len(it) > 200:
                    raise ChannelError("bad_origin", it[:80])
                out.append(it)
        return out[:20]
    v = " ".join(str(value or "").split())[:300]
    if key.endswith("_id") and v and not all(c.isalnum() or c in "-_." for c in v):
        raise ChannelError("bad_field", key)
    if key in ("imap_host", "smtp_host") and v and not all(c.isalnum() or c in ".-" for c in v):
        raise ChannelError("bad_field", key)
    if key == "lang" and v not in ("", "uz", "ru", "en"):
        raise ChannelError("bad_field", key)
    if key == "mode" and v not in ("approve", "auto"):
        raise ChannelError("bad_field", key)
    if key == "color" and v and not (v.startswith("#") and len(v) in (4, 7)
                                     and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
        raise ChannelError("bad_field", key)
    return v


class ChannelBook:
    def __init__(self, db: "DB", workspace_dir: Path):
        self.db = db
        self.key_path = Path(workspace_dir) / "channels.key"
        with db.lock:
            db.conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ qatorlar
    def _row(self, kind: str) -> dict:
        if kind not in KINDS:
            raise ChannelError("bad_kind")
        rows = self.db._q("SELECT * FROM channels WHERE kind=?", (kind,))
        if rows:
            return dict(rows[0])
        return {"kind": kind, "enabled": 0, "config": "{}", "secret": "", "status": "off", "last_error": "",
                "last_ok": None, "updated_at": None}

    def _write(self, kind: str, **fields: Any) -> None:
        row = self._row(kind)
        row.update(fields)
        row["updated_at"] = now_iso()
        self.db._x("INSERT INTO channels (kind, enabled, config, secret, status, last_error, last_ok, updated_at) "
                   "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(kind) DO UPDATE SET enabled=excluded.enabled, "
                   "config=excluded.config, secret=excluded.secret, status=excluded.status, "
                   "last_error=excluded.last_error, last_ok=excluded.last_ok, updated_at=excluded.updated_at",
                   (kind, int(bool(row["enabled"])), row["config"], row["secret"], row["status"],
                    row["last_error"], row["last_ok"], row["updated_at"]))

    def config(self, kind: str) -> dict:
        cfg = _loads(self._row(kind)["config"], {})
        if kind in ("whatsapp", "instagram", "messenger") and not cfg.get("verify_token"):
            cfg["verify_token"] = secrets.token_urlsafe(18)
            self._write(kind, config=json.dumps(cfg))
        return cfg

    def secret(self, kind: str) -> dict:
        raw = self._row(kind)["secret"]
        if not raw:
            return {}
        return _loads(unseal(raw, _load_key(self.key_path, create=False)), {})

    def _seal(self, data: dict) -> str:
        data = {k: v for k, v in data.items() if v not in ("", None)}
        if not data:
            return ""
        return seal(json.dumps(data), lambda: _load_key(self.key_path, create=True))

    def enabled(self, kind: str) -> bool:
        return bool(self._row(kind)["enabled"])

    def enabled_kinds(self) -> list[str]:
        return [r["kind"] for r in self.db._q("SELECT kind FROM channels WHERE enabled=1 ORDER BY kind")
                if r["kind"] in KINDS]

    def window_hours(self, kind: str) -> int:
        cfg = self.config(kind)
        hours = int(cfg.get("window_hours") or WINDOW_DEFAULT.get(kind, 0))
        return max(0, min(hours, WINDOW_MAX.get(kind, 0)))

    # ------------------------------------------------------------------ panel
    def public(self, kind: str) -> dict:
        row = self._row(kind)
        sec = self.secret(kind)
        cfg = self.config(kind)
        secret_info = {}
        for f in SECRET_FIELDS[kind]:
            v = str(sec.get(f) or "")
            secret_info[f] = {"set": bool(v), "last4": v[-4:] if len(v) >= 12 else ""}
        shown = {k: cfg.get(k) for k in CONFIG_FIELDS[kind]}
        for k in ("verify_token", "channel_id", "channel_title", "bot_username", "page_name", "ig_username"):
            if cfg.get(k):
                shown[k] = cfg[k]
        missing = [f for f in REQUIRED[kind] if not (cfg.get(f) if f in CONFIG_FIELDS[kind] else sec.get(f))]
        if kind == "youtube" and not sec.get("refresh_token"):
            missing.append("oauth")
        return {"kind": kind, "enabled": bool(row["enabled"]), "status": row["status"] if row["enabled"] else "off",
                "last_error": row["last_error"], "last_ok": row["last_ok"], "config": shown, "secret": secret_info,
                "window_hours": self.window_hours(kind), "missing": missing, "updated_at": row["updated_at"]}

    def save(self, kind: str, fields: dict) -> dict:
        """Panel formasi: maxfiy maydon bo'sh kelsa — eskisi saqlanadi (o'chirish uchun disconnect())."""
        row = self._row(kind)
        cfg = self.config(kind)
        sec = self.secret(kind)
        for key, typ in CONFIG_FIELDS[kind].items():
            if key in fields:
                cfg[key] = _clean_value(kind, key, fields[key], typ)
        if "window_hours" in fields and WINDOW_MAX.get(kind):
            try:
                w = int(fields["window_hours"])
            except (TypeError, ValueError):
                raise ChannelError("bad_field", "window_hours") from None
            if not 1 <= w <= WINDOW_MAX[kind]:
                raise ChannelError("bad_field", "window_hours")
            cfg["window_hours"] = w
        changed_secret = False
        for key in SECRET_FIELDS[kind]:
            v = str(fields.get(key) or "").strip()
            if v:
                if len(v) > 4000 or any(c.isspace() for c in v) and key != "password":
                    raise ChannelError("bad_field", key)
                sec[key] = v
                changed_secret = True
        if kind == "youtube" and (changed_secret or cfg.get("client_id") != _loads(
                row["config"], {}).get("client_id")):
            for k in ("refresh_token", "access_token", "expires_at"):   # boshqa ilova — eski tokenlar yaroqsiz
                sec.pop(k, None)
            cfg.pop("channel_id", None)
            cfg.pop("channel_title", None)
        self._write(kind, config=json.dumps(cfg, ensure_ascii=False), secret=self._seal(sec))
        return self.public(kind)

    def set_secret(self, kind: str, **values: Any) -> None:
        sec = self.secret(kind)
        sec.update(values)
        self._write(kind, secret=self._seal(sec))

    def set_config(self, kind: str, **values: Any) -> None:
        cfg = self.config(kind)
        cfg.update(values)
        self._write(kind, config=json.dumps(cfg, ensure_ascii=False))

    def set_enabled(self, kind: str, on: bool) -> dict:
        if on:
            missing = self.public(kind)["missing"]
            if missing:
                raise ChannelError("missing_fields", ", ".join(missing))
        self._write(kind, enabled=on, status="off" if not on else self._row(kind)["status"])
        return self.public(kind)

    def disconnect(self, kind: str) -> dict:
        """Kanalni o'chiradi va barcha maxfiy qiymatlarni o'chirib tashlaydi (sozlamalar qoladi)."""
        cfg = self.config(kind)
        for k in ("channel_id", "channel_title", "bot_username"):
            cfg.pop(k, None)
        self._write(kind, enabled=0, secret="", status="off", last_error="", config=json.dumps(cfg))
        return self.public(kind)

    def set_status(self, kind: str, status: str, error: str = "") -> None:
        row = self._row(kind)
        last_ok = now_iso() if status == "on" else row["last_ok"]
        if row["status"] == status and row["last_error"] == error[:300] and status != "on":
            return
        self._write(kind, status=status, last_error=error[:300], last_ok=last_ok)

    # ------------------------------------------------------------------ hodisalar va kontaktlar
    def seen(self, kind: str, event_id: str) -> bool:
        """True — bu hodisa avval kelgan (qayta ishlanmaydi). Aks holda yozib qo'yadi."""
        event_id = str(event_id)[:200]
        if not event_id:
            return False
        if self.db._q("SELECT 1 FROM channel_events WHERE kind=? AND event_id=?", (kind, event_id)):
            return True
        self.db._x("INSERT OR IGNORE INTO channel_events (kind, event_id, at) VALUES (?,?,?)", (kind, event_id, now_iso()))
        return False

    def prune(self) -> None:
        old = (datetime.now(timezone.utc) - EVENTS_KEEP).isoformat(timespec="seconds")
        self.db._x("DELETE FROM channel_events WHERE at < ?", (old,))
        self.db._x("DELETE FROM channel_outbox WHERE at < ?", (old,))

    def contact(self, kind: str, external_id: str) -> dict | None:
        rows = self.db._q("SELECT * FROM channel_contacts WHERE kind=? AND external_id=?", (kind, str(external_id)))
        if not rows:
            return None
        c = dict(rows[0])
        c["meta"] = _loads(c["meta"], {})
        return c

    def touch_in(self, kind: str, external_id: str, name: str = "", meta: dict | None = None) -> None:
        now = now_iso()
        cur = self.contact(kind, external_id)
        m = dict(cur["meta"]) if cur else {}
        m.update(meta or {})
        m.pop("window_notice", None)          # yangi xabar — oyna qayta ochildi
        self.db._x("INSERT INTO channel_contacts (kind, external_id, name, last_in_at, meta) VALUES (?,?,?,?,?) "
                   "ON CONFLICT(kind, external_id) DO UPDATE SET last_in_at=excluded.last_in_at, meta=excluded.meta, "
                   "name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE channel_contacts.name END",
                   (kind, str(external_id), name[:120], now, json.dumps(m, ensure_ascii=False)))

    def touch_out(self, kind: str, external_id: str, meta: dict | None = None) -> None:
        cur = self.contact(kind, external_id)
        m = dict(cur["meta"]) if cur else {}
        m.update(meta or {})
        self.db._x("INSERT INTO channel_contacts (kind, external_id, last_out_at, meta) VALUES (?,?,?,?) "
                   "ON CONFLICT(kind, external_id) DO UPDATE SET last_out_at=excluded.last_out_at, meta=excluded.meta",
                   (kind, str(external_id), now_iso(), json.dumps(m, ensure_ascii=False)))

    def set_meta(self, kind: str, external_id: str, **values: Any) -> None:
        cur = self.contact(kind, external_id)
        if cur is None:
            return
        m = dict(cur["meta"])
        m.update(values)
        self.db._x("UPDATE channel_contacts SET meta=? WHERE kind=? AND external_id=?",
                   (json.dumps(m, ensure_ascii=False), kind, str(external_id)))

    def window_open(self, kind: str, external_id: str, now: datetime | None = None) -> bool:
        hours = self.window_hours(kind)
        if hours <= 0:
            return True
        c = self.contact(kind, external_id)
        if not c or not c["last_in_at"]:
            return False                      # suhbatdosh hech qachon yozmagan — birinchi bo'lib yozilmaydi
        try:
            last = datetime.fromisoformat(c["last_in_at"])
        except ValueError:
            return False
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        # 5 daqiqa zaxira: soatlar farqi yoki yuborish kechikishi oyna chegarasida xatoga olib kelmasin
        return (now or datetime.now(timezone.utc)) - last < timedelta(hours=hours) - timedelta(minutes=5)

    # ------------------------------------------------------------------ sayt chati navbati
    def outbox_put(self, kind: str, external_id: str, text: str) -> int:
        return self.db._x("INSERT INTO channel_outbox (kind, external_id, text, at) VALUES (?,?,?,?)",
                          (kind, str(external_id), text, now_iso()))

    def outbox_after(self, kind: str, external_id: str, after: int, limit: int = 50) -> list[dict]:
        rows = self.db._q("SELECT id, text, at FROM channel_outbox WHERE kind=? AND external_id=? AND id>? "
                          "ORDER BY id LIMIT ?", (kind, str(external_id), int(after), limit))
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ webhook manzili
    def hook_token(self) -> str:
        """Webhook va sayt chati manzilidagi tasodifiy kalit — begona manzilni topib bo'lmasin."""
        tok = self.db.kv_get("channels_hook_token")
        if not tok:
            tok = secrets.token_urlsafe(16)
            self.db.kv_set("channels_hook_token", tok)
        return tok

    def rotate_hook_token(self) -> str:
        tok = secrets.token_urlsafe(16)
        self.db.kv_set("channels_hook_token", tok)
        return tok
