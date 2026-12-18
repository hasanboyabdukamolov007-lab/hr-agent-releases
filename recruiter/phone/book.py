"""2.12.0: telefon sozlamalari, qo'ng'iroqlar jurnali va qo'ng'iroq ruxsatlari bazada.

Maxfiy qiymatlar (ElevenLabs kaliti, Twilio token, SIP parol, webhook siri) faqat shifrlangan holda saqlanadi va
panelga qaytmaydi — faqat «o'rnatilgan» belgisi va oxirgi 4 belgisi. Jadvallar `CREATE TABLE IF NOT EXISTS` bilan
qo'shiladi: eski bazadagi ma'lumotlarga tegilmaydi.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..store import _load_key, seal, unseal
from .eleven import AGENT_TTS_MODELS, PhoneError

if TYPE_CHECKING:
    from ..db import DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS phone_config (        -- 2.12.0: bitta qator — telefon sozlamalari
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    config      TEXT NOT NULL DEFAULT '{}',      -- JSON: panel sozlamalari
    secret      TEXT NOT NULL DEFAULT '',        -- shifrlangan JSON: kalitlar
    state       TEXT NOT NULL DEFAULT '{}',      -- JSON: agent_id, raqam, sinxron holati
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS phone_calls (         -- qo'ng'iroqlar jurnali (kiruvchi va chiquvchi)
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  TEXT NOT NULL UNIQUE,
    direction        TEXT NOT NULL DEFAULT '',   -- inbound | outbound | web
    number           TEXT NOT NULL DEFAULT '',   -- suhbatdosh raqami
    candidate_id     INTEGER,
    status           TEXT NOT NULL DEFAULT '',   -- initiated | in-progress | processing | done | failed
    result           TEXT NOT NULL DEFAULT '',   -- answered | voicemail | busy | no_answer | failed
    started_at       TEXT,
    duration         INTEGER NOT NULL DEFAULT 0,
    success          TEXT NOT NULL DEFAULT '',   -- success | failure | unknown
    title            TEXT NOT NULL DEFAULT '',
    summary          TEXT NOT NULL DEFAULT '',
    transcript       TEXT NOT NULL DEFAULT '[]',
    purpose          TEXT NOT NULL DEFAULT '',
    started_by       TEXT NOT NULL DEFAULT '',
    processed        INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_phone_calls_created ON phone_calls(created_at);
CREATE TABLE IF NOT EXISTS phone_consents (      -- kimga qo'ng'iroq qilish mumkin / mumkin emas
    phone    TEXT PRIMARY KEY,
    allowed  INTEGER NOT NULL,                   -- 1 — rozilik bor, 0 — «qo'ng'iroq qilmang»
    note     TEXT NOT NULL DEFAULT '',
    at       TEXT NOT NULL
);
"""

LANGS = ("uz", "uz_cyrl", "ru", "en")
PROVIDERS = ("twilio", "sip_trunk")
SECRET_FIELDS = ("api_key", "twilio_token", "sip_password", "webhook_secret")
DEFAULTS: dict[str, Any] = {"role": "", "lang": "", "voice_id": "", "voice_name": "", "tts_model": AGENT_TTS_MODELS[0],
                            "greeting_extra": "", "inbound": True, "outbound": False, "daily_limit": 20,
                            "keep_days": 90, "notify": True, "voice_messages": False,
                            "eleven_voice": True}
MAX_TURNS = 200
MAX_TURN_CHARS = 1000
E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _loads(s: str | None, default: Any) -> Any:
    try:
        v = json.loads(s or "")
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _text(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def clean_settings(fields: dict) -> dict:
    """Panel formasini tekshiradi. Noma'lum maydon — e'tiborsiz; noto'g'ri qiymat — PhoneError."""
    out: dict[str, Any] = {}
    for k, v in fields.items():
        if k not in DEFAULTS:
            continue
        if k in ("inbound", "outbound", "notify", "voice_messages", "eleven_voice"):
            out[k] = bool(v)
        elif k in ("daily_limit", "keep_days"):
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise PhoneError("bad_field", k) from None
            lo, hi = (1, 200) if k == "daily_limit" else (7, 365)
            if not lo <= n <= hi:
                raise PhoneError("bad_field", k)
            out[k] = n
        elif k == "lang":
            if v not in ("", *LANGS):
                raise PhoneError("bad_field", k)
            out[k] = v
        elif k == "tts_model":
            if v not in AGENT_TTS_MODELS:
                raise PhoneError("bad_field", k)
            out[k] = v
        elif k == "voice_id":
            s = str(v or "").strip()
            if s and (len(s) > 64 or not s.isalnum()):
                raise PhoneError("bad_field", k)
            out[k] = s
        elif k == "role":
            s = str(v or "").strip()
            if s and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,48}", s):
                raise PhoneError("bad_field", k)
            out[k] = s
        elif k == "greeting_extra":
            out[k] = _text(v, 300)
        else:
            out[k] = _text(v, 80)
    return out


def clean_number(fields: dict) -> dict:
    """Raqam ulash formasi: provayder, raqam va ulanish ma'lumotlari (maxfiylari alohida qaytadi)."""
    provider = str(fields.get("provider") or "")
    if provider not in PROVIDERS:
        raise PhoneError("bad_field", "provider")
    number = re.sub(r"[\s()-]", "", str(fields.get("number") or ""))
    if not E164.match(number):
        raise PhoneError("bad_number", number[:20])
    out = {"provider": provider, "number": number, "label": _text(fields.get("label") or number, 60)}
    if provider == "twilio":
        sid = str(fields.get("twilio_sid") or "").strip()
        if not re.fullmatch(r"AC[0-9a-fA-F]{32}", sid):
            raise PhoneError("bad_field", "twilio_sid")
        out["twilio_sid"] = sid
        if not str(fields.get("twilio_token") or "").strip():
            raise PhoneError("missing_fields", "twilio_token")
    else:
        addr = str(fields.get("sip_address") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9.-]{3,253}(:\d{1,5})?", addr):
            raise PhoneError("bad_field", "sip_address")
        transport = str(fields.get("sip_transport") or "auto")
        enc = str(fields.get("sip_encryption") or "allowed")
        if transport not in ("auto", "udp", "tcp", "tls"):
            raise PhoneError("bad_field", "sip_transport")
        if enc not in ("disabled", "allowed", "required"):
            raise PhoneError("bad_field", "sip_encryption")
        out.update(sip_address=addr, sip_transport=transport, sip_encryption=enc,
                   sip_username=_text(fields.get("sip_username"), 80))
    return out


def clean_transcript(items: Any) -> list[dict]:
    out = []
    for t in (items if isinstance(items, list) else [])[:MAX_TURNS]:
        if not isinstance(t, dict):
            continue
        msg = str(t.get("message") or "").strip()
        if not msg:
            continue
        role = "agent" if t.get("role") == "agent" else "user"
        try:
            sec = int(t.get("time_in_call_secs") or 0)
        except (TypeError, ValueError):
            sec = 0
        out.append({"role": role, "text": msg[:MAX_TURN_CHARS], "t": sec})
    return out


class PhoneBook:
    def __init__(self, db: "DB", workspace_dir: Path):
        self.db = db
        self.key_path = Path(workspace_dir) / "phone.key"
        with db.lock:
            db.conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ bitta qator
    def _row(self) -> dict:
        rows = self.db._q("SELECT * FROM phone_config WHERE id=1")
        return dict(rows[0]) if rows else {"config": "{}", "secret": "", "state": "{}", "updated_at": None}

    def _write(self, **fields: Any) -> None:
        row = self._row()
        row.update(fields)
        self.db._x("INSERT INTO phone_config (id, config, secret, state, updated_at) VALUES (1,?,?,?,?) "
                   "ON CONFLICT(id) DO UPDATE SET config=excluded.config, secret=excluded.secret, "
                   "state=excluded.state, updated_at=excluded.updated_at",
                   (row["config"], row["secret"], row["state"], now_iso()))

    def settings(self) -> dict:
        return {**DEFAULTS, **_loads(self._row()["config"], {})}

    def save_settings(self, fields: dict) -> dict:
        cfg = {**_loads(self._row()["config"], {}), **clean_settings(fields)}
        self._write(config=json.dumps(cfg, ensure_ascii=False))
        return self.settings()

    def secret(self) -> dict:
        raw = self._row()["secret"]
        if not raw:
            return {}
        return _loads(unseal(raw, _load_key(self.key_path, create=False)), {})

    def set_secret(self, **values: Any) -> None:
        data = {**self.secret(), **values}
        data = {k: v for k, v in data.items() if k in SECRET_FIELDS and v not in ("", None)}
        self._write(secret=seal(json.dumps(data), lambda: _load_key(self.key_path, create=True)) if data else "")

    def api_key(self) -> str:
        return str(self.secret().get("api_key") or "")

    def webhook_secret(self) -> str:
        return str(self.secret().get("webhook_secret") or "")

    def state(self) -> dict:
        return _loads(self._row()["state"], {})

    def set_state(self, **values: Any) -> dict:
        st = {**self.state(), **values}
        st = {k: v for k, v in st.items() if v is not None}
        self._write(state=json.dumps(st, ensure_ascii=False))
        return st

    def hook_token(self) -> str:
        st = self.state()
        if not st.get("hook_token"):
            st = self.set_state(hook_token=secrets.token_urlsafe(18))
        return str(st["hook_token"])

    def secret_info(self) -> dict:
        sec = self.secret()
        info = {}
        for f in SECRET_FIELDS:
            v = str(sec.get(f) or "")
            info[f] = {"set": bool(v), "last4": v[-4:] if len(v) >= 12 else ""}
        return info

    def forget_key(self) -> None:
        """Kalit va unga bog'liq holat o'chadi (agent va raqam ElevenLabs hisobida qoladi)."""
        self._write(secret="", state=json.dumps({"hook_token": self.state().get("hook_token")} if
                                                self.state().get("hook_token") else {}))

    # ------------------------------------------------------------------ qo'ng'iroqlar
    def call(self, conversation_id: str) -> dict | None:
        rows = self.db._q("SELECT * FROM phone_calls WHERE conversation_id=?", (conversation_id,))
        return self._call_out(rows[0]) if rows else None

    def call_by_id(self, call_id: int) -> dict | None:
        rows = self.db._q("SELECT * FROM phone_calls WHERE id=?", (int(call_id),))
        return self._call_out(rows[0]) if rows else None

    @staticmethod
    def _call_out(r: Any) -> dict:
        d = dict(r)
        d["transcript"] = _loads(d.get("transcript"), [])
        return d

    def add_outbound(self, conversation_id: str, number: str, candidate_id: int | None, purpose: str,
                     started_by: str) -> dict:
        self.db._x("INSERT OR IGNORE INTO phone_calls (conversation_id, direction, number, candidate_id, status, "
                   "started_at, purpose, started_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                   (conversation_id, "outbound", number, candidate_id, "initiated", now_iso(), _text(purpose, 300),
                    _text(started_by, 60), now_iso()))
        return self.call(conversation_id) or {}

    def upsert_from_api(self, conv: dict) -> dict:
        """ElevenLabs suhbat ma'lumoti (GET /conversations/{id} yoki webhook `data`) → jurnal qatori."""
        cid = str(conv.get("conversation_id") or "")
        if not cid:
            raise PhoneError("failed", "conversation_id")
        meta = conv.get("metadata") or {}
        pc = meta.get("phone_call") or {}
        analysis = conv.get("analysis") or {}
        direction = str(pc.get("direction") or ("web" if not pc else ""))
        number = str(pc.get("external_number") or "")
        start = meta.get("start_time_unix_secs")
        started = (datetime.fromtimestamp(int(start), timezone.utc).isoformat(timespec="seconds")
                   if isinstance(start, (int, float)) and start > 0 else None)
        fields = {"direction": direction, "number": number, "status": _text(conv.get("status"), 20),
                  "result": _text(pc.get("call_result"), 20), "started_at": started,
                  "duration": int(meta.get("call_duration_secs") or 0),
                  "success": _text(analysis.get("call_successful"), 20),
                  "title": _text(analysis.get("call_summary_title"), 120),
                  "summary": str(analysis.get("transcript_summary") or "").strip()[:3000],
                  "transcript": json.dumps(clean_transcript(conv.get("transcript")), ensure_ascii=False)}
        old = self.call(cid)
        if old is None:
            self.db._x("INSERT INTO phone_calls (conversation_id, direction, number, status, result, started_at, "
                       "duration, success, title, summary, transcript, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (cid, fields["direction"], fields["number"], fields["status"], fields["result"],
                        fields["started_at"], fields["duration"], fields["success"], fields["title"],
                        fields["summary"], fields["transcript"], now_iso()))
        else:
            keep = {k: v for k, v in fields.items() if v not in ("", None, 0, "[]") or k == "status"}
            if old.get("direction") == "outbound":
                keep.pop("direction", None)
                if not keep.get("number"):
                    keep.pop("number", None)
            sets = ", ".join(f"{k}=?" for k in keep)
            self.db._x(f"UPDATE phone_calls SET {sets} WHERE conversation_id=?", (*keep.values(), cid))
        return self.call(cid) or {}

    def mark(self, conversation_id: str, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("candidate_id", "processed", "status", "result")}
        if allowed:
            sets = ", ".join(f"{k}=?" for k in allowed)
            self.db._x(f"UPDATE phone_calls SET {sets} WHERE conversation_id=?", (*allowed.values(), conversation_id))

    def calls(self, limit: int = 100, direction: str = "") -> list[dict]:
        if direction:
            rows = self.db._q("SELECT * FROM phone_calls WHERE direction=? ORDER BY id DESC LIMIT ?",
                              (direction, limit))
        else:
            rows = self.db._q("SELECT * FROM phone_calls WHERE direction!='web' ORDER BY id DESC LIMIT ?", (limit,))
        out = []
        for r in rows:
            d = dict(r)
            d.pop("transcript", None)
            out.append(d)
        return out

    def open_calls(self) -> list[str]:
        rows = self.db._q("SELECT conversation_id FROM phone_calls WHERE processed=0 AND status NOT IN ('done','failed') "
                          "AND conversation_id NOT LIKE 'local:%' AND created_at>=? ORDER BY id DESC LIMIT 20",
                          ((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds"),))
        return [r["conversation_id"] for r in rows]

    def unprocessed(self) -> list[dict]:
        """Yakunlangan, lekin hali qayta ishlanmagan qo'ng'iroqlar (masalan, pauza paytida webhook bilan kelgan)."""
        rows = self.db._q("SELECT * FROM phone_calls WHERE processed=0 AND status IN ('done','failed') "
                          "AND direction!='web' ORDER BY id LIMIT 20")
        return [self._call_out(r) for r in rows]

    def outbound_since(self, since: datetime) -> int:
        rows = self.db._q("SELECT COUNT(*) n FROM phone_calls WHERE direction='outbound' AND created_at>=?",
                          (since.astimezone(timezone.utc).isoformat(timespec="seconds"),))
        return int(rows[0]["n"])

    def had_inbound(self, number: str) -> bool:
        return bool(number) and bool(self.db._q(
            "SELECT 1 FROM phone_calls WHERE direction='inbound' AND number=? LIMIT 1", (number,)))

    def prune(self, keep_days: int) -> int:
        cut = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat(timespec="seconds")
        n = int(self.db._q("SELECT COUNT(*) n FROM phone_calls WHERE created_at<?", (cut,))[0]["n"])
        if n:
            self.db._x("DELETE FROM phone_calls WHERE created_at<?", (cut,))
        return n

    # ------------------------------------------------------------------ ruxsatlar
    def consent(self, phone: str) -> bool | None:
        rows = self.db._q("SELECT allowed FROM phone_consents WHERE phone=?", (phone,))
        return bool(rows[0]["allowed"]) if rows else None

    def set_consent(self, phone: str, allowed: bool, note: str = "") -> None:
        if not E164.match(phone):
            raise PhoneError("bad_number", phone[:20])
        self.db._x("INSERT INTO phone_consents (phone, allowed, note, at) VALUES (?,?,?,?) ON CONFLICT(phone) DO "
                   "UPDATE SET allowed=excluded.allowed, note=excluded.note, at=excluded.at",
                   (phone, int(bool(allowed)), _text(note, 200), now_iso()))

    def drop_consent(self, phone: str) -> None:
        self.db._x("DELETE FROM phone_consents WHERE phone=?", (phone,))

    def consents(self) -> list[dict]:
        return [dict(r) for r in self.db._q("SELECT * FROM phone_consents ORDER BY at DESC LIMIT 500")]
