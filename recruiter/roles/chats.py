"""2.8.0: HR'dan boshqa rollarning suhbatlari va yozuvlari (lid, buyurtma, bron, vazifa, shikoyat, so'rov).

Nomzodlar jadvali (candidates) HR'ga xos — u o'zgarmaydi. Boshqa rollar uchun alohida, oddiy jadvallar.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..db import DB

CHAT_SCHEMA = """
CREATE TABLE IF NOT EXISTS role_chats (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    channel      TEXT NOT NULL,
    external_id  TEXT NOT NULL,
    role         TEXT NOT NULL,
    name         TEXT NOT NULL DEFAULT '',
    username     TEXT,
    phone        TEXT,
    status       TEXT NOT NULL DEFAULT 'open',      -- open | handoff | closed
    ai_paused    INTEGER NOT NULL DEFAULT 0,
    turns        INTEGER NOT NULL DEFAULT 0,        -- AI javoblari soni
    note         TEXT NOT NULL DEFAULT '',          -- rahbarga uzatish sababi / qisqa xulosa
    fails        INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    last_in_at   TEXT,
    UNIQUE(channel, external_id)
);
CREATE TABLE IF NOT EXISTS role_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL REFERENCES role_chats(id) ON DELETE CASCADE,
    direction   TEXT NOT NULL,                       -- in | out | manager
    text        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'text',
    at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_role_messages_chat ON role_messages(chat_id, id);
CREATE TABLE IF NOT EXISTS role_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER REFERENCES role_chats(id) ON DELETE SET NULL,
    role        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    details     TEXT NOT NULL DEFAULT '',
    contact     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'new',         -- new | done | cancelled
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_role_items_status ON role_items(status, id);
"""
CHAT_STATUSES = ("open", "handoff", "closed")
ITEM_STATUSES = ("new", "done", "cancelled")
HISTORY = 40     # AI'ga boradigan oxirgi xabarlar


class RoleChats:
    def __init__(self, db: "DB"):
        self.db = db
        with db.lock:
            db.conn.executescript(CHAT_SCHEMA)

    @staticmethod
    def _chat(r) -> dict:
        d = dict(r)
        d["ai_paused"] = bool(d["ai_paused"])
        return d

    # ----------------------------------------------------------------- suhbat
    def find(self, channel: str, external_id: str | int) -> dict | None:
        rows = self.db._q("SELECT * FROM role_chats WHERE channel=? AND external_id=?", (channel, str(external_id)))
        return self._chat(rows[0]) if rows else None

    def get(self, chat_id: int) -> dict | None:
        rows = self.db._q("SELECT * FROM role_chats WHERE id=?", (chat_id,))
        return self._chat(rows[0]) if rows else None

    def open(self, channel: str, external_id: str | int, role: str, *, name: str = "",
             username: str | None = None) -> dict:
        from ..db import now_iso
        cur = self.find(channel, external_id)
        if cur:
            return cur
        now = now_iso()
        cid = self.db._x("INSERT INTO role_chats (channel, external_id, role, name, username, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)", (channel, str(external_id), role, name[:120], username,
                                                          now, now))
        return self.get(cid)  # type: ignore[return-value]

    def update(self, chat_id: int, **fields: Any) -> dict | None:
        from ..db import now_iso
        allowed = {"role", "name", "username", "phone", "status", "ai_paused", "turns", "note", "fails", "last_in_at"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if "status" in fields and fields["status"] not in CHAT_STATUSES:
            raise ValueError("status")
        if "ai_paused" in fields:
            fields["ai_paused"] = int(bool(fields["ai_paused"]))
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            self.db._x(f"UPDATE role_chats SET {sets}, updated_at=? WHERE id=?",
                       (*fields.values(), now_iso(), chat_id))
        return self.get(chat_id)

    def add_message(self, chat_id: int, direction: str, text: str, kind: str = "text") -> int:
        from ..db import now_iso
        now = now_iso()
        mid = self.db._x("INSERT INTO role_messages (chat_id, direction, text, kind, at) VALUES (?, ?, ?, ?, ?)",
                         (chat_id, direction, text, kind, now))
        if direction == "in":
            self.db._x("UPDATE role_chats SET last_in_at=?, updated_at=? WHERE id=?", (now, now, chat_id))
        else:
            self.db._x("UPDATE role_chats SET updated_at=? WHERE id=?", (now, chat_id))
        return mid

    def messages(self, chat_id: int, limit: int = HISTORY) -> list[dict]:
        rows = self.db._q("SELECT * FROM (SELECT * FROM role_messages WHERE chat_id=? ORDER BY id DESC LIMIT ?) "
                          "ORDER BY id", (chat_id, limit))
        return [dict(r) for r in rows]

    def unanswered(self, chat_id: int) -> bool:
        rows = self.db._q("SELECT direction FROM role_messages WHERE chat_id=? ORDER BY id DESC LIMIT 1", (chat_id,))
        return bool(rows) and rows[0]["direction"] == "in"

    def maybe_unanswered(self, channel: str) -> list[dict]:
        rows = self.db._q(
            "SELECT c.* FROM role_chats c WHERE c.channel=? AND c.status='open' AND c.ai_paused=0 AND c.fails<3 "
            "AND (SELECT direction FROM role_messages m WHERE m.chat_id=c.id ORDER BY m.id DESC LIMIT 1)='in'",
            (channel,))
        return [self._chat(r) for r in rows]

    def list(self, *, role: str | None = None, status: str | None = None, limit: int = 200) -> list[dict]:
        where, params = [], []
        if role:
            where.append("c.role=?")
            params.append(role)
        if status:
            where.append("c.status=?")
            params.append(status)
        sql = ("SELECT c.*, (SELECT text FROM role_messages m WHERE m.chat_id=c.id ORDER BY m.id DESC LIMIT 1) "
               "AS last_text FROM role_chats c")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY c.updated_at DESC LIMIT ?"
        return [self._chat(r) for r in self.db._q(sql, (*params, limit))]

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for r in self.db._q("SELECT role, status, COUNT(*) AS n FROM role_chats GROUP BY role, status"):
            out.setdefault(r["role"], {})[r["status"]] = r["n"]
        for r in self.db._q("SELECT role, COUNT(*) AS n FROM role_items WHERE status='new' GROUP BY role"):
            out.setdefault(r["role"], {})["items_new"] = r["n"]
        return out

    # ----------------------------------------------------------------- yozuvlar
    def add_item(self, *, chat_id: int | None, role: str, kind: str, title: str, details: str = "",
                 contact: str = "") -> int:
        from ..db import now_iso
        now = now_iso()
        return self.db._x("INSERT INTO role_items (chat_id, role, kind, title, details, contact, created_at, "
                          "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (chat_id, role, kind, title[:200], details[:2000], contact[:200], now, now))

    def items(self, *, status: str | None = None, role: str | None = None, chat_id: int | None = None,
              limit: int = 300) -> list[dict]:
        where, params = [], []
        if chat_id is not None:
            where.append("chat_id=?")
            params.append(chat_id)
        if status:
            where.append("status=?")
            params.append(status)
        if role:
            where.append("role=?")
            params.append(role)
        sql = "SELECT * FROM role_items" + (" WHERE " + " AND ".join(where) if where else "")
        sql += " ORDER BY id DESC LIMIT ?"
        return [dict(r) for r in self.db._q(sql, (*params, limit))]

    def set_item_status(self, item_id: int, status: str) -> bool:
        from ..db import now_iso
        if status not in ITEM_STATUSES:
            raise ValueError("status")
        return bool(self.db._x("UPDATE role_items SET status=?, updated_at=? WHERE id=?",
                               (status, now_iso(), item_id)))

    def export_chat(self, chat_id: int) -> dict:
        """Shaxsiy ma'lumotlarni ko'rish/eksport qilish so'rovi uchun (maxfiylik)."""
        return {"chat": self.get(chat_id), "messages": self.messages(chat_id, limit=10_000),
                "items": [dict(r) for r in self.db._q("SELECT * FROM role_items WHERE chat_id=?", (chat_id,))]}

    def delete_chat(self, chat_id: int) -> bool:
        """Suhbatni butunlay o'chirish: xabarlar va undan olingan yozuvlar ham (shaxsiy ma'lumotni o'chirish so'rovi)."""
        with self.db.lock:
            self.db.conn.execute("DELETE FROM role_items WHERE chat_id=?", (chat_id,))
            self.db.conn.execute("DELETE FROM role_messages WHERE chat_id=?", (chat_id,))
            cur = self.db.conn.execute("DELETE FROM role_chats WHERE id=?", (chat_id,))
        return cur.rowcount > 0

