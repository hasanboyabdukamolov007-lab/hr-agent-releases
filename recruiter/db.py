"""SQLite ombori: nomzodlar, yozishmalar, baholashlar, hodisalar jurnali."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .claude_bridge import SCHEMA as CLAUDE_SCHEMA

SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,                 -- telegram | simulator | import
    external_id TEXT NOT NULL,             -- Telegram user id yoki simulyator sessiyasi
    username TEXT,
    full_name TEXT,
    phone TEXT,
    source TEXT NOT NULL DEFAULT 'inbound',-- inbound | outreach:<kanal> | import
    source_text TEXT,                      -- topilgan e'lon matni (outreach uchun)
    vacancy TEXT,
    stage TEXT NOT NULL DEFAULT 'new',
    language TEXT,
    profile TEXT NOT NULL DEFAULT '{}',    -- {kalit: {value, evidence, at}}
    progress TEXT NOT NULL DEFAULT '{}',   -- {covered:[], test_asked:[], test_answers:{}, agent_turns:n}
    score REAL,
    verdict TEXT,
    ai_paused INTEGER NOT NULL DEFAULT 0,
    needs_human TEXT,
    opted_out INTEGER NOT NULL DEFAULT 0,
    outreach_approved INTEGER NOT NULL DEFAULT 0,
    interview_at TEXT,
    followups INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_candidate_at TEXT,
    last_agent_at TEXT,
    UNIQUE (channel, external_id)
);
CREATE INDEX IF NOT EXISTS ix_cand_stage ON candidates(stage);
CREATE INDEX IF NOT EXISTS ix_cand_vacancy ON candidates(vacancy);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    role TEXT NOT NULL,          -- candidate | agent | hr (inson HR qo'lda yozgan) | note
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'text',   -- text | voice | file | photo | outreach | followup
    ext_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_cand ON messages(candidate_id, id);

CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    vacancy TEXT NOT NULL,
    total REAL NOT NULL,
    criteria_score REAL,
    test_score REAL,
    verdict TEXT NOT NULL,
    data TEXT NOT NULL,
    model TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_eval_cand ON evaluations(candidate_id, id);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER,
    kind TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_posts (
    chat TEXT NOT NULL,
    msg_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat, msg_id)
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vacancy TEXT NOT NULL,
    headcount INTEGER NOT NULL DEFAULT 1,
    deadline TEXT NOT NULL,                -- YYYY-MM-DD (mahalliy sana)
    priority INTEGER NOT NULL DEFAULT 2,   -- 1 shoshilinch · 2 oddiy · 3 past
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active', -- active | ready | delivered | cancelled
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    delivered_at TEXT
);

CREATE TABLE IF NOT EXISTS scheduled_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,                  -- owner | candidate
    tg_user_id INTEGER,
    candidate_id INTEGER,
    due_at TEXT NOT NULL,                  -- UTC ISO
    purpose TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending', -- pending | calling | done | no_answer | failed | cancelled
    attempts INTEGER NOT NULL DEFAULT 0,
    last_result TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,
    vacancy TEXT NOT NULL,
    text TEXT NOT NULL,
    chats TEXT NOT NULL DEFAULT '[]',      -- qaysi kanal/guruhlarga
    status TEXT NOT NULL DEFAULT 'draft',  -- draft | sending | sent | failed | rejected
    result TEXT NOT NULL DEFAULT '{}',     -- {kanal: "ok" | xato}
    created_at TEXT NOT NULL,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instruction TEXT NOT NULL,             -- rahbar topshirig'i (uning so'zlari)
    understood TEXT NOT NULL DEFAULT '',   -- agent qanday tushundi
    success TEXT NOT NULL DEFAULT '',      -- natija qachon "bajarildi" hisoblanadi
    questions TEXT NOT NULL DEFAULT '[]',  -- aniqlik kiritish uchun savollar
    steps TEXT NOT NULL DEFAULT '[]',      -- [{n,title,detail,tools,kind,needs_approval,status,result,...}]
    status TEXT NOT NULL DEFAULT 'awaiting_approval', -- needs_info | awaiting_approval | running | paused | blocked | done | cancelled
    needs_approval INTEGER NOT NULL DEFAULT 0,
    approved_at TEXT,
    source TEXT NOT NULL DEFAULT 'telegram', -- telegram | panel | call
    created_by TEXT,
    result TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                    -- resume | photo | voice | document
    name TEXT NOT NULL,
    path TEXT NOT NULL,                    -- files_dir ga nisbatan
    size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_files_cand ON files(candidate_id);

CREATE TABLE IF NOT EXISTS ad_channels (    -- 2.6.0: e'lon joylash uchun topilgan kanal/guruhlar
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ref TEXT NOT NULL UNIQUE,              -- @username
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'channel',  -- channel | group
    members INTEGER NOT NULL DEFAULT 0,
    posts_per_day REAL NOT NULL DEFAULT 0,
    job_share REAL NOT NULL DEFAULT 0,     -- oxirgi postlarning necha foizi ish e'loni
    score REAL NOT NULL DEFAULT 0,
    admin TEXT NOT NULL DEFAULT '',        -- @admin (kanal tavsifidan)
    admin_id INTEGER,
    vacancy TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'found',  -- found | approved | contacted | offer | paid | posted | declined | skipped | no_admin
    price TEXT NOT NULL DEFAULT '',
    amount REAL NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT '',
    terms TEXT NOT NULL DEFAULT '',
    post_id INTEGER,
    meta TEXT NOT NULL DEFAULT '{}',       -- {history: [...], turns, paid_at, posted_at, link}
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage (
    day TEXT NOT NULL,
    model TEXT NOT NULL,
    purpose TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, model, purpose)
);
"""

# 2.5.0: tez-tez so'raladigan ustunlarga indekslar (panel va fon vazifasi minglab nomzodda ham tez ishlaydi)
INDEXES = """
CREATE INDEX IF NOT EXISTS ix_cand_updated ON candidates(updated_at);
CREATE INDEX IF NOT EXISTS ix_cand_phone ON candidates(phone);
CREATE INDEX IF NOT EXISTS ix_cand_channel_last ON candidates(channel, last_candidate_at);
CREATE INDEX IF NOT EXISTS ix_events_cand ON events(candidate_id, id);
CREATE INDEX IF NOT EXISTS ix_events_kind ON events(kind, created_at);
CREATE INDEX IF NOT EXISTS ix_sched_status ON scheduled_calls(status, due_at);
"""

JSON_FIELDS = ("profile", "progress")
CANDIDATE_FIELDS = {
    "username", "full_name", "phone", "source", "source_text", "vacancy", "stage", "language",
    "profile", "progress", "score", "verdict", "ai_paused", "needs_human", "opted_out",
    "outreach_approved", "interview_at", "followups", "last_candidate_at", "last_agent_at",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            # 2.5.0: WAL bilan NORMAL xavfsiz va har yozuvda diskni kutmaydi (tezroq); band bo'lsa 5 s kutadi
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self.conn.executescript(SCHEMA)
            self.conn.executescript(CLAUDE_SCHEMA)   # 3.1.0: Claude topshiriqlari navbati (claude_bridge.py)
            self._add_columns()
            self.conn.executescript(INDEXES)

    # 2.4.1: eski bazalarga yangi ustunlar (CREATE TABLE IF NOT EXISTS mavjud jadvalni o'zgartirmaydi)
    NEW_COLUMNS = {
        "usage": {"audio_in_tokens": "INTEGER NOT NULL DEFAULT 0", "audio_out_tokens": "INTEGER NOT NULL DEFAULT 0",
                  "seconds": "INTEGER NOT NULL DEFAULT 0"},
        "plans": {"meta": "TEXT NOT NULL DEFAULT '{}'"},
    }

    def _add_columns(self) -> None:
        for table, cols in self.NEW_COLUMNS.items():
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for name, decl in cols.items():
                if name not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    # ------------------------------------------------------------------ helpers
    def _q(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    def _x(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, tuple(params))
            return cur.lastrowid or cur.rowcount

    @staticmethod
    def _cand(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for f in JSON_FIELDS:
            try:
                d[f] = json.loads(d.get(f) or "{}")
            except json.JSONDecodeError:
                d[f] = {}
        d["ai_paused"] = bool(d["ai_paused"])
        d["opted_out"] = bool(d["opted_out"])
        d["outreach_approved"] = bool(d["outreach_approved"])
        return d

    # --------------------------------------------------------------- candidates
    def get_candidate(self, cid: int) -> dict | None:
        rows = self._q("SELECT * FROM candidates WHERE id=?", (cid,))
        return self._cand(rows[0] if rows else None)

    def find_candidate(self, channel: str, external_id: str | int) -> dict | None:
        rows = self._q("SELECT * FROM candidates WHERE channel=? AND external_id=?",
                       (channel, str(external_id)))
        return self._cand(rows[0] if rows else None)

    def find_candidate_by_contact(self, *, username: str | None = None, phone: str | None = None) -> dict | None:
        """Telegram nomzodini @username yoki telefon bo'yicha topadi (rahbar bergan kontakt)."""
        if username:
            u = username.lstrip("@").lower()
            rows = self._q("SELECT * FROM candidates WHERE channel='telegram' AND (lower(username)=? OR "
                           "lower(external_id)=?) ORDER BY id LIMIT 1", (u, f"@{u}"))
        elif phone:
            digits = "".join(ch for ch in phone if ch.isdigit())
            rows = self._q("SELECT * FROM candidates WHERE channel='telegram' AND (replace(replace(replace("
                           "phone,'+',''),' ',''),'-','')=? OR external_id=?) ORDER BY id LIMIT 1",
                           (digits, f"tel:+{digits}"))
        else:
            return None
        return self._cand(rows[0] if rows else None)

    def create_candidate(self, channel: str, external_id: str | int, **fields: Any) -> dict:
        ts = now_iso()
        fields = {k: v for k, v in fields.items() if k in CANDIDATE_FIELDS}
        for f in JSON_FIELDS:
            fields[f] = json.dumps(fields.get(f) or {}, ensure_ascii=False)
        cols = ["channel", "external_id", "created_at", "updated_at", *fields.keys()]
        vals = [channel, str(external_id), ts, ts, *fields.values()]
        cid = self._x(f"INSERT INTO candidates ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        self.log(cid, "created", f"{channel}:{external_id}")
        return self.get_candidate(cid)  # type: ignore[return-value]

    def update_candidate(self, cid: int, **fields: Any) -> dict:
        fields = {k: v for k, v in fields.items() if k in CANDIDATE_FIELDS}
        if fields:
            for f in JSON_FIELDS:
                if f in fields:
                    fields[f] = json.dumps(fields[f], ensure_ascii=False)
            for b in ("ai_paused", "opted_out", "outreach_approved"):
                if b in fields:
                    fields[b] = int(bool(fields[b]))
            fields["updated_at"] = now_iso()
            sets = ", ".join(f"{k}=?" for k in fields)
            self._x(f"UPDATE candidates SET {sets} WHERE id=?", [*fields.values(), cid])
        return self.get_candidate(cid)  # type: ignore[return-value]

    def update_external_id(self, cid: int, external_id: str | int) -> None:
        """Masalan, @username bo'yicha topilgan nomzodning Telegram ID si aniqlanganda."""
        self._x("UPDATE candidates SET external_id=?, updated_at=? WHERE id=?", (str(external_id), now_iso(), cid))

    def set_stage(self, cid: int, stage: str, note: str = "") -> dict:
        old = self.get_candidate(cid)
        cand = self.update_candidate(cid, stage=stage)
        if old and old["stage"] != stage:
            self.log(cid, "stage", f"{old['stage']} → {stage}" + (f" ({note})" if note else ""))
        return cand

    def list_candidates(self, vacancy: str | None = None, stages: Iterable[str] | None = None,
                        min_score: float | None = None, channel: str | None = None,
                        limit: int = 500, order: str = "score") -> list[dict]:
        where, params = [], []
        if vacancy:
            where.append("vacancy=?")
            params.append(vacancy)
        if stages:
            st = list(stages)
            where.append(f"stage IN ({','.join('?' * len(st))})")
            params += st
        if min_score is not None:
            where.append("score>=?")
            params.append(min_score)
        if channel:
            where.append("channel=?")
            params.append(channel)
        sql = "SELECT * FROM candidates"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += (" ORDER BY score IS NULL, score DESC, updated_at DESC" if order == "score"
                else " ORDER BY updated_at DESC")
        sql += " LIMIT ?"
        params.append(limit)
        return [self._cand(r) for r in self._q(sql, params)]  # type: ignore[misc]

    def count_created_since(self, since: datetime) -> int:
        rows = self._q("SELECT COUNT(*) n FROM candidates WHERE created_at>=?",
                       (since.astimezone(timezone.utc).isoformat(timespec="seconds"),))
        return int(rows[0]["n"])

    def _cands_where(self, where: str, params: Iterable[Any] = (), limit: int = 2000) -> list[dict]:
        rows = self._q(f"SELECT * FROM candidates WHERE {where} ORDER BY updated_at DESC LIMIT ?",
                       [*params, int(limit)])
        return [self._cand(r) for r in rows]  # type: ignore[misc]

    def candidates_maybe_unanswered(self, channel: str = "telegram", limit: int = 2000) -> list[dict]:
        """2.5.0: oxirgi xabari nomzodniki bo'lishi MUMKIN bo'lganlar (fon vazifasi uchun oldindan saralash).
        Aniq tekshiruv — Recruiter.has_unanswered; bu yerda faqat butun bazani har daqiqada aylanib chiqmaslik."""
        return self._cands_where("channel=? AND last_candidate_at IS NOT NULL AND ai_paused=0 AND "
                                 "(last_agent_at IS NULL OR last_candidate_at>=last_agent_at)", (channel,), limit)

    def candidates_eval_pending(self, limit: int = 500) -> list[dict]:
        """Chala qolgan (xato/limit sababli) baholashlar."""
        return self._cands_where("json_extract(progress, '$.eval_pending')=1 AND vacancy IS NOT NULL", (), limit)

    def candidates_json_due(self, path: str, now: datetime, limit: int = 500) -> list[dict]:
        """2.6.0: progress ichidagi ISO vaqt (masalan '$.dl_next' — muddat, '$.interview.remind_at' — suhbat
        eslatmasi) `now` dan oldin bo'lganlar. Fon vazifasi butun bazani har daqiqada o'qimaydi."""
        if not re.fullmatch(r"\$(\.[a-z_]+)+", path):
            raise ValueError(path)
        return self._cands_where(f"json_extract(progress, '{path}') IS NOT NULL AND json_extract(progress, '{path}')<=?",
                                 (now.astimezone(timezone.utc).isoformat(timespec="seconds"),), limit)

    def candidates_idle(self, stages: Iterable[str], before: datetime, channel: str = "telegram",
                        limit: int = 2000) -> list[dict]:
        """Agent oxirgi marta `before` dan oldin yozgan, berilgan bosqichdagi nomzodlar (eslatmalar uchun)."""
        st = list(stages)
        return self._cands_where(f"channel=? AND stage IN ({','.join('?' * len(st))}) AND last_agent_at IS NOT NULL "
                                 "AND last_agent_at<=?",
                                 (channel, *st, before.astimezone(timezone.utc).isoformat(timespec="seconds")), limit)

    def find_by_phone(self, phone: str, exclude: int | None = None) -> list[dict]:
        """Shu telefon raqamli boshqa nomzodlar (takroriy nomzodni aniqlash)."""
        if not phone:
            return []
        return self._cands_where("phone=? AND id!=?", (phone, int(exclude or 0)), 20)

    def metrics_raw(self, since: datetime) -> dict:
        """2.5.0: samaradorlik ko'rsatkichlari uchun xom ma'lumot (since dan keyin kelgan nomzodlar)."""
        iso = since.astimezone(timezone.utc).isoformat(timespec="seconds")
        stages = {r["stage"]: int(r["n"]) for r in self._q(
            "SELECT stage, COUNT(*) n FROM candidates WHERE created_at>=? GROUP BY stage", (iso,))}
        sources = [dict(r) for r in self._q(
            "SELECT COALESCE(NULLIF(source,''),'inbound') source, COUNT(*) n, "
            "SUM(stage IN ('shortlisted','interview','hired')) good FROM candidates "
            "WHERE created_at>=? AND stage NOT IN ('lead','not_candidate') GROUP BY 1 ORDER BY good DESC, n DESC",
            (iso,))]
        replies = [float(r["sec"]) for r in self._q(
            "SELECT (julianday(created_at) - julianday(prev_at)) * 86400 sec FROM ("
            " SELECT role, created_at, LAG(role) OVER w prev_role, LAG(created_at) OVER w prev_at"
            " FROM messages WHERE created_at>=? AND role IN ('candidate','agent')"
            " WINDOW w AS (PARTITION BY candidate_id ORDER BY id))"
            " WHERE role='agent' AND prev_role='candidate'", (iso,)) if r["sec"] is not None]
        to_eval = [float(r["h"]) for r in self._q(
            "SELECT (julianday(e.first_at) - julianday(c.created_at)) * 24 h FROM candidates c JOIN "
            "(SELECT candidate_id, MIN(created_at) first_at FROM evaluations GROUP BY candidate_id) e "
            "ON e.candidate_id=c.id WHERE c.created_at>=?", (iso,)) if r["h"] is not None]
        return {"stages": stages, "sources": sources, "reply_seconds": replies, "eval_hours": to_eval}

    def backup_to(self, dest: Path | str) -> None:
        """Bazaning izchil nusxasi (ishlab turgan bazadan ham to'g'ri nusxa oladi — SQLite backup API)."""
        out = sqlite3.connect(str(dest))
        try:
            with self.lock:
                self.conn.backup(out)
        finally:
            out.close()

    def awaiting_reply_count(self) -> int:
        """Oxirgi xabari nomzodniki bo'lgan (javob kutayotgan) nomzodlar soni."""
        rows = self._q("""SELECT COUNT(*) n FROM candidates c WHERE c.ai_paused=0 AND c.stage NOT IN ('not_candidate','hired')
                          AND (SELECT role FROM messages m WHERE m.candidate_id=c.id AND m.role!='note'
                               ORDER BY m.id DESC LIMIT 1)='candidate'""")
        return int(rows[0]["n"])

    def recent_events(self, limit: int = 30) -> list[dict]:
        rows = self._q("""SELECT e.*, c.full_name, c.username FROM events e LEFT JOIN candidates c ON c.id=e.candidate_id
                          ORDER BY e.id DESC LIMIT ?""", (limit,))
        return [dict(r) for r in rows]

    def stage_counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for r in self._q("SELECT COALESCE(vacancy,'') v, stage, COUNT(*) n FROM candidates GROUP BY v, stage"):
            out.setdefault(r["v"], {})[r["stage"]] = r["n"]
        return out

    def activity_fingerprint(self) -> str:
        """Nomzodlar/topshiriqlar/e'lonlar/qo'ng'iroqlar holatining qisqa izi. O'zgarmasa — reja kutish qadamini
        AI bilan qayta tekshirish shart emas (API tejash)."""
        import hashlib
        parts = [
            self._q("SELECT COALESCE(vacancy,'') v, stage, COUNT(*) n, COALESCE(SUM(ai_paused),0) p FROM candidates "
                    "GROUP BY v, stage ORDER BY v, stage"),
            self._q("SELECT COALESCE(MAX(id),0) FROM messages WHERE role IN ('candidate','hr')"),
            self._q("SELECT COUNT(*), COALESCE(MAX(id),0) FROM evaluations"),
            self._q("SELECT id, status, headcount, deadline FROM tasks ORDER BY id"),
            self._q("SELECT id, status FROM posts ORDER BY id DESC LIMIT 30"),
            self._q("SELECT id, status FROM scheduled_calls ORDER BY id DESC LIMIT 30"),
        ]
        raw = repr([[tuple(r) for r in rows] for rows in parts])
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    # ----------------------------------------------------------------- messages
    def add_message(self, cid: int, role: str, text: str, kind: str = "text",
                    ext_id: str | int | None = None) -> int:
        ts = now_iso()
        mid = self._x("INSERT INTO messages (candidate_id, role, text, kind, ext_id, created_at) "
                      "VALUES (?,?,?,?,?,?)", (cid, role, text, kind,
                                               None if ext_id is None else str(ext_id), ts))
        if role == "candidate":
            self._x("UPDATE candidates SET last_candidate_at=?, updated_at=? WHERE id=?", (ts, ts, cid))
        elif role in ("agent", "hr"):
            self._x("UPDATE candidates SET last_agent_at=?, updated_at=? WHERE id=?", (ts, ts, cid))
        return mid

    def get_messages(self, cid: int, limit: int | None = None) -> list[dict]:
        if limit:
            rows = self._q("SELECT * FROM (SELECT * FROM messages WHERE candidate_id=? ORDER BY id DESC LIMIT ?) "
                           "ORDER BY id", (cid, limit))
        else:
            rows = self._q("SELECT * FROM messages WHERE candidate_id=? ORDER BY id", (cid,))
        return [dict(r) for r in rows]

    def delete_chat_messages(self, cid: int) -> int:
        """Nomzod bilan yozishma tarixini o'chiradi (HR ichki eslatmalari — role 'note' — qoladi)."""
        n = int(self._q("SELECT COUNT(*) n FROM messages WHERE candidate_id=? AND role!='note'", (cid,))[0]["n"])
        self._x("DELETE FROM messages WHERE candidate_id=? AND role!='note'", (cid,))
        return n

    def last_message(self, cid: int) -> dict | None:
        rows = self._q("SELECT * FROM messages WHERE candidate_id=? AND role!='note' ORDER BY id DESC LIMIT 1", (cid,))
        return dict(rows[0]) if rows else None

    # -------------------------------------------------------------- evaluations
    def add_evaluation(self, cid: int, vacancy: str, total: float, criteria_score: float | None,
                       test_score: float | None, verdict: str, data: dict, model: str) -> int:
        return self._x("INSERT INTO evaluations (candidate_id, vacancy, total, criteria_score, test_score, "
                       "verdict, data, model, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                       (cid, vacancy, total, criteria_score, test_score, verdict,
                        json.dumps(data, ensure_ascii=False), model, now_iso()))

    def latest_evaluation(self, cid: int) -> dict | None:
        rows = self._q("SELECT * FROM evaluations WHERE candidate_id=? ORDER BY id DESC LIMIT 1", (cid,))
        if not rows:
            return None
        d = dict(rows[0])
        d["data"] = json.loads(d["data"])
        return d

    # ------------------------------------------------------------------- events
    def log(self, cid: int | None, kind: str, detail: str = "") -> None:
        self._x("INSERT INTO events (candidate_id, kind, detail, created_at) VALUES (?,?,?,?)",
                (cid, kind, detail, now_iso()))

    def events(self, cid: int | None = None, limit: int = 100) -> list[dict]:
        if cid is None:
            rows = self._q("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self._q("SELECT * FROM events WHERE candidate_id=? ORDER BY id DESC LIMIT ?", (cid, limit))
        return [dict(r) for r in rows]

    def count_events_since(self, kind: str, since: datetime) -> int:
        rows = self._q("SELECT COUNT(*) n FROM events WHERE kind=? AND created_at>=?",
                       (kind, since.astimezone(timezone.utc).isoformat(timespec="seconds")))
        return int(rows[0]["n"])

    # ----------------------------------------------------------------------- kv
    def kv_get(self, key: str, default: Any = None) -> Any:
        rows = self._q("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def kv_set(self, key: str, value: Any) -> None:
        self._x("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)))

    # --------------------------------------------------------------- seen posts
    def mark_post_seen(self, chat: str | int, msg_id: int) -> bool:
        """True — post yangi (avval ko'rilmagan)."""
        with self.lock:
            cur = self.conn.execute("INSERT OR IGNORE INTO seen_posts (chat, msg_id, created_at) VALUES (?,?,?)",
                                    (str(chat), int(msg_id), now_iso()))
            return cur.rowcount == 1

    # -------------------------------------------------------------------- usage
    def add_usage(self, model: str, purpose: str, input_tokens: int, output_tokens: int,
                  cache_read: int, cache_write: int, *, audio_in: int = 0, audio_out: int = 0,
                  seconds: int = 0) -> None:
        """audio_in/audio_out — shu tokenlarning audio qismi (narxi matndan qimmat); seconds — qo'ng'iroq/ovoz davomiyligi."""
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._x("INSERT INTO usage (day, model, purpose, calls, input_tokens, output_tokens, cache_read_tokens, "
                "cache_write_tokens, audio_in_tokens, audio_out_tokens, seconds) VALUES (?,?,?,1,?,?,?,?,?,?,?) "
                "ON CONFLICT(day, model, purpose) DO UPDATE SET "
                "calls=calls+1, input_tokens=input_tokens+excluded.input_tokens, "
                "output_tokens=output_tokens+excluded.output_tokens, "
                "cache_read_tokens=cache_read_tokens+excluded.cache_read_tokens, "
                "cache_write_tokens=cache_write_tokens+excluded.cache_write_tokens, "
                "audio_in_tokens=audio_in_tokens+excluded.audio_in_tokens, "
                "audio_out_tokens=audio_out_tokens+excluded.audio_out_tokens, seconds=seconds+excluded.seconds",
                (day, model, purpose, input_tokens, output_tokens, cache_read, cache_write,
                 int(audio_in), int(audio_out), int(seconds)))

    def usage_since(self, days: int = 30) -> list[dict]:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        return [dict(r) for r in self._q("SELECT * FROM usage WHERE day>=? ORDER BY day DESC", (since,))]

    # -------------------------------------------------------------------- tasks
    TASK_FIELDS = {"vacancy", "headcount", "deadline", "priority", "note", "status", "delivered_at"}

    def add_task(self, vacancy: str, headcount: int, deadline: str, priority: int = 2, note: str = "",
                 created_by: str | None = None) -> dict:
        ts = now_iso()
        tid = self._x("INSERT INTO tasks (vacancy, headcount, deadline, priority, note, status, created_by, "
                      "created_at, updated_at) VALUES (?,?,?,?,?,'active',?,?,?)",
                      (vacancy, max(1, int(headcount)), deadline, int(priority), note, created_by, ts, ts))
        self.log(None, "task", f"#{tid} {vacancy} ×{headcount} → {deadline}")
        return self.get_task(tid)  # type: ignore[return-value]

    # ------------------------------------------------------------ rejalashtirilgan qo'ng'iroqlar
    def add_scheduled_call(self, target: str, tg_user_id: int | None, due_at: str, purpose: str = "",
                           candidate_id: int | None = None, created_by: str | None = None) -> dict:
        sid = self._x("INSERT INTO scheduled_calls (target, tg_user_id, candidate_id, due_at, purpose, status, "
                      "attempts, created_by, created_at) VALUES (?,?,?,?,?,'pending',0,?,?)",
                      (target, tg_user_id, candidate_id, due_at, purpose, created_by, now_iso()))
        self.log(candidate_id, "call_scheduled", f"#{sid} {target} → {due_at}")
        return self.get_scheduled_call(sid)  # type: ignore[return-value]

    def get_scheduled_call(self, sid: int) -> dict | None:
        rows = self._q("SELECT * FROM scheduled_calls WHERE id=?", (sid,))
        return dict(rows[0]) if rows else None

    def list_scheduled_calls(self, *, upcoming_only: bool = False, include_past: int = 20) -> list[dict]:
        """Kutilayotgan/jarayondagilar (vaqt bo'yicha) + oxirgi include_past ta yakunlangan (yangisi birinchi)."""
        live = [dict(r) for r in self._q("SELECT * FROM scheduled_calls WHERE status IN ('pending','calling') "
                                         "ORDER BY due_at")]
        if upcoming_only or include_past <= 0:
            return live
        past = [dict(r) for r in self._q("SELECT * FROM scheduled_calls WHERE status NOT IN ('pending','calling') "
                                         "ORDER BY id DESC LIMIT ?", (int(include_past),))]
        return live + past

    def due_scheduled_calls(self, now_utc: str) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM scheduled_calls WHERE status='pending' AND due_at<=? "
                                         "ORDER BY due_at", (now_utc,))]

    def update_scheduled_call(self, sid: int, **fields) -> None:
        if fields:
            cols = ", ".join(f"{k}=?" for k in fields)
            self._x(f"UPDATE scheduled_calls SET {cols} WHERE id=?", (*fields.values(), sid))

    def cancel_scheduled_call(self, sid: int, reason: str = "") -> bool:
        c = self.get_scheduled_call(sid)
        if not c or c["status"] not in ("pending",):
            return False
        self.update_scheduled_call(sid, status="cancelled", last_result=reason or "cancelled")
        return True

    def reset_stuck_scheduled_calls(self) -> int:
        """Dastur qo'ng'iroq paytida yopilgan bo'lsa 'calling' qatorlar qolib ketadi — ularni qayta navbatga qo'yadi."""
        rows = self._q("SELECT id FROM scheduled_calls WHERE status='calling'")
        for r in rows:
            self.update_scheduled_call(r["id"], status="pending", last_result="restart")
        return len(rows)

    def pending_calls_for_candidate(self, candidate_id: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM scheduled_calls WHERE status='pending' AND candidate_id=? "
                                         "ORDER BY due_at", (candidate_id,))]

    def get_task(self, tid: int) -> dict | None:
        rows = self._q("SELECT * FROM tasks WHERE id=?", (tid,))
        return dict(rows[0]) if rows else None

    def list_tasks(self, statuses: Iterable[str] | None = None) -> list[dict]:
        sql, params = "SELECT * FROM tasks", []
        if statuses:
            st = list(statuses)
            sql += f" WHERE status IN ({','.join('?' * len(st))})"
            params = st
        sql += " ORDER BY CASE status WHEN 'ready' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, priority, deadline, id"
        return [dict(r) for r in self._q(sql, params)]

    def update_task(self, tid: int, **fields: Any) -> dict | None:
        fields = {k: v for k, v in fields.items() if k in self.TASK_FIELDS}
        if fields:
            fields["updated_at"] = now_iso()
            sets = ", ".join(f"{k}=?" for k in fields)
            self._x(f"UPDATE tasks SET {sets} WHERE id=?", [*fields.values(), tid])
        return self.get_task(tid)

    def delete_task(self, tid: int) -> None:
        self._x("DELETE FROM tasks WHERE id=?", (tid,))

    # -------------------------------------------------------------------- rejalar (rahbar topshiriqlari)
    PLAN_FIELDS = {"instruction", "understood", "success", "questions", "steps", "status", "needs_approval",
                   "approved_at", "result", "meta"}

    @staticmethod
    def _plan(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        d["questions"] = json.loads(d.get("questions") or "[]")
        d["steps"] = json.loads(d.get("steps") or "[]")
        d["needs_approval"] = bool(d.get("needs_approval"))
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except json.JSONDecodeError:
            d["meta"] = {}
        return d

    def add_plan(self, instruction: str, *, understood: str = "", success: str = "", questions: list | None = None,
                 steps: list | None = None, status: str = "awaiting_approval", needs_approval: bool = False,
                 source: str = "telegram", created_by: str | None = None, meta: dict | None = None) -> dict:
        ts = now_iso()
        pid = self._x("INSERT INTO plans (instruction, understood, success, questions, steps, status, needs_approval, "
                      "source, created_by, created_at, updated_at, meta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (instruction, understood, success, json.dumps(questions or [], ensure_ascii=False),
                       json.dumps(steps or [], ensure_ascii=False), status, int(needs_approval), source,
                       created_by, ts, ts, json.dumps(meta or {}, ensure_ascii=False)))
        self.log(None, "plan", f"#{pid} {status}")
        return self.get_plan(pid)  # type: ignore[return-value]

    def get_plan(self, pid: int) -> dict | None:
        rows = self._q("SELECT * FROM plans WHERE id=?", (int(pid),))
        return self._plan(rows[0]) if rows else None

    def list_plans(self, statuses: Iterable[str] | None = None, limit: int = 50) -> list[dict]:
        sql, params = "SELECT * FROM plans", []
        if statuses:
            st = list(statuses)
            sql += f" WHERE status IN ({','.join('?' * len(st))})"
            params = st
        sql += " ORDER BY id DESC LIMIT ?"
        return [self._plan(r) for r in self._q(sql, [*params, int(limit)])]  # type: ignore[misc]

    def update_plan(self, pid: int, **fields: Any) -> dict | None:
        fields = {k: v for k, v in fields.items() if k in self.PLAN_FIELDS}
        for k in ("questions", "steps", "meta"):
            if k in fields:
                fields[k] = json.dumps(fields[k], ensure_ascii=False)
        if "needs_approval" in fields:
            fields["needs_approval"] = int(bool(fields["needs_approval"]))
        if fields:
            fields["updated_at"] = now_iso()
            sets = ", ".join(f"{k}=?" for k in fields)
            self._x(f"UPDATE plans SET {sets} WHERE id=?", [*fields.values(), int(pid)])
        return self.get_plan(pid)

    # -------------------------------------------------------------------- posts
    @staticmethod
    def _post(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        d["chats"] = json.loads(d.get("chats") or "[]")
        d["result"] = json.loads(d.get("result") or "{}")
        return d

    def add_post(self, vacancy: str, text: str, chats: list, task_id: int | None = None) -> dict:
        pid = self._x("INSERT INTO posts (task_id, vacancy, text, chats, status, created_at) VALUES (?,?,?,?,'draft',?)",
                      (task_id, vacancy, text, json.dumps([str(c) for c in chats], ensure_ascii=False), now_iso()))
        self.log(None, "post_draft", f"#{pid} {vacancy}")
        return self.get_post(pid)  # type: ignore[return-value]

    def get_post(self, pid: int) -> dict | None:
        rows = self._q("SELECT * FROM posts WHERE id=?", (pid,))
        return self._post(rows[0] if rows else None)

    def list_posts(self, statuses: Iterable[str] | None = None, vacancy: str | None = None,
                   limit: int = 200) -> list[dict]:
        where, params = [], []
        if statuses:
            st = list(statuses)
            where.append(f"status IN ({','.join('?' * len(st))})")
            params += st
        if vacancy:
            where.append("vacancy=?")
            params.append(vacancy)
        sql = "SELECT * FROM posts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return [self._post(r) for r in self._q(sql, params)]  # type: ignore[misc]

    def update_post(self, pid: int, **fields: Any) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in ("text", "chats", "status", "result", "sent_at")}
        for k in ("chats", "result"):
            if k in allowed:
                allowed[k] = json.dumps(allowed[k], ensure_ascii=False)
        if allowed:
            sets = ", ".join(f"{k}=?" for k in allowed)
            self._x(f"UPDATE posts SET {sets} WHERE id=?", [*allowed.values(), pid])
        return self.get_post(pid)

    # ------------------------------------------------------- 2.6.0: e'lon kanallari
    AD_FIELDS = {"title", "kind", "members", "posts_per_day", "job_share", "score", "admin", "admin_id", "vacancy",
                 "status", "price", "amount", "currency", "terms", "post_id", "meta"}

    def _ad(self, row) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        d["meta"] = json.loads(d.get("meta") or "{}")
        return d

    def add_ad_channel(self, ref: str, **fields: Any) -> dict:
        now = now_iso()
        self._x("INSERT OR IGNORE INTO ad_channels (ref, created_at, updated_at) VALUES (?,?,?)", (ref, now, now))
        row = self._q("SELECT id FROM ad_channels WHERE ref=?", (ref,))[0]
        return self.update_ad_channel(int(row["id"]), **fields)  # type: ignore[return-value]

    def get_ad_channel(self, aid: int) -> dict | None:
        rows = self._q("SELECT * FROM ad_channels WHERE id=?", (aid,))
        return self._ad(rows[0] if rows else None)

    def find_ad_channel(self, ref: str) -> dict | None:
        rows = self._q("SELECT * FROM ad_channels WHERE ref=? COLLATE NOCASE", (ref,))
        return self._ad(rows[0] if rows else None)

    def find_ad_admin(self, user_id: int | None, username: str | None, statuses: Iterable[str]) -> dict | None:
        """Shu odam muzokaradagi kanal adminimi (eng oxirgi faol kanal)."""
        st = list(statuses)
        uname = f"@{username.lower()}" if username else "\x00"
        rows = self._q(f"SELECT * FROM ad_channels WHERE status IN ({','.join('?' * len(st))}) AND "
                       "(admin_id=? OR lower(admin)=?) ORDER BY updated_at DESC LIMIT 1", (*st, user_id or -1, uname))
        return self._ad(rows[0] if rows else None)

    def list_ad_channels(self, statuses: Iterable[str] | None = None, limit: int = 200) -> list[dict]:
        where, params = "", []
        if statuses:
            st = list(statuses)
            where = f" WHERE status IN ({','.join('?' * len(st))})"
            params = st
        return [self._ad(r) for r in self._q(f"SELECT * FROM ad_channels{where} ORDER BY score DESC, id LIMIT ?",
                                            (*params, limit))]  # type: ignore[misc]

    def update_ad_channel(self, aid: int, **fields: Any) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in self.AD_FIELDS}
        if "meta" in allowed:
            allowed["meta"] = json.dumps(allowed["meta"], ensure_ascii=False)
        allowed["updated_at"] = now_iso()
        sets = ", ".join(f"{k}=?" for k in allowed)
        self._x(f"UPDATE ad_channels SET {sets} WHERE id=?", [*allowed.values(), aid])
        return self.get_ad_channel(aid)

    # -------------------------------------------------------------------- files
    def add_file(self, cid: int, kind: str, name: str, rel_path: str, size: int) -> int:
        return self._x("INSERT INTO files (candidate_id, kind, name, path, size, created_at) VALUES (?,?,?,?,?,?)",
                       (cid, kind, name, rel_path, int(size), now_iso()))

    def list_files(self, cid: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM files WHERE candidate_id=? ORDER BY id", (cid,))]

    def get_file(self, fid: int) -> dict | None:
        rows = self._q("SELECT * FROM files WHERE id=?", (fid,))
        return dict(rows[0]) if rows else None

    def file_counts(self) -> dict[int, int]:
        return {int(r["candidate_id"]): int(r["n"]) for r in
                self._q("SELECT candidate_id, COUNT(*) n FROM files GROUP BY candidate_id")}

    # ------------------------------------------------------------ manba samarasi
    def source_stats(self) -> dict[str, dict[str, int]]:
        """Kanal bo'yicha: nechta nomzod kelgan, nechtasi saralangan (manba samaradorligi)."""
        out: dict[str, dict[str, int]] = {}
        for r in self._q("SELECT source, stage, COUNT(*) n FROM candidates GROUP BY source, stage"):
            src = r["source"] or "inbound"
            if not src.startswith(("post:", "kanal:")):
                continue
            chat = src.split(":", 1)[-1]
            d = out.setdefault(chat, {"candidates": 0, "shortlisted": 0})
            d["candidates"] += r["n"]
            if r["stage"] in ("shortlisted", "interview", "hired"):
                d["shortlisted"] += r["n"]
        return out
