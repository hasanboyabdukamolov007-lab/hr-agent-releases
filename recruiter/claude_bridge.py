"""3.1.0: Claude uchun topshiriqlar navbati (agent prompt yozadi → Claude Desktop MCP orqali bajaradi).

Oqim:
1. Rahbar agentga ish beradi; agent `ask_claude` vositasi bilan Claude uchun to'liq prompt yozadi — u shu
   jadvalga `pending` bo'lib tushadi.
2. Rahbar Claude Desktop'da «HR-Agent topshiriqlarini ol» deydi. Claude `HR-Agent-MCP.exe` (recruiter/mcp_server.py)
   orqali promptni oladi (`taken`), bajaradi va javobni qaytaradi (`answered`).
3. Ilovaning fon vazifasi (scheduler) javobni rahbarga yetkazadi: panel suhbatiga yoki Telegram'ga, hamda
   agentning shu rahbar bilan suhbat xotirasiga (keyingi ishda javobdan foydalansin). AI ishlatilmaydi.

Bu modul faqat standart kutubxonadan foydalanadi: MCP server alohida, yengil .exe bo'lib yig'iladi.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .core import Recruiter

SCHEMA = """
CREATE TABLE IF NOT EXISTS claude_prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | taken | answered | cancelled
    answer TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',      -- rahbar kaliti: panel:<uid> yoki Telegram id
    created_at TEXT NOT NULL,
    taken_at TEXT,
    answered_at TEXT,
    notified_at TEXT                          -- javob rahbarga yetkazilgan vaqt
);
CREATE INDEX IF NOT EXISTS ix_claude_status ON claude_prompts(status, id);
"""

MAX_TITLE = 200
MAX_PROMPT = 50_000
MAX_ANSWER = 200_000
NOTIFY_CHARS = 3500         # Telegram/panel xabarida javobning shuncha belgisi (qolgani — claude_answers orqali)
HISTORY_CHARS = 3000        # agent suhbat xotirasiga yoziladigan qism
OPEN = ("pending", "taken")


class BridgeError(ValueError):
    """Foydalanuvchiga (Claude'ga) ko'rsatiladigan xato."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Queue:
    """Navbat ustidagi amallar. Ilovada DB.conn + DB.lock bilan, MCP serverda oddiy ulanish bilan ishlatiladi."""

    def __init__(self, conn: sqlite3.Connection, lock: Any = None):
        self.conn = conn
        self.lock = lock if lock is not None else nullcontext()
        with self.lock:
            self.conn.executescript(SCHEMA)

    @classmethod
    def of(cls, db) -> Queue:
        """recruiter.db.DB dan (bir xil ulanish va qulf)."""
        return cls(db.conn, db.lock)

    def _rows(self, sql: str, params=()) -> list[dict]:
        with self.lock:
            cur = self.conn.execute(sql, tuple(params))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _exec(self, sql: str, params=()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, tuple(params))

    # ------------------------------------------------------------------ yozish
    def add(self, title: str, prompt: str, created_by: str = "") -> dict:
        title = " ".join((title or "").split())[:MAX_TITLE]
        prompt = (prompt or "").strip()
        if not prompt:
            raise BridgeError("Prompt bo'sh.")
        if len(prompt) > MAX_PROMPT:
            raise BridgeError(f"Prompt juda uzun ({len(prompt)} belgi, chegara {MAX_PROMPT}).")
        cur = self._exec("INSERT INTO claude_prompts (title, prompt, created_by, created_at) VALUES (?,?,?,?)",
                         (title or prompt.splitlines()[0][:80], prompt, created_by or "", now_iso()))
        return self.get(cur.lastrowid)  # type: ignore[return-value]

    def take(self, pid: int) -> dict:
        """Claude promptni oldi: pending → taken (qayta olish mumkin; javob berilganini ham ko'rsa bo'ladi)."""
        row = self.require(pid)
        if row["status"] == "pending":
            self._exec("UPDATE claude_prompts SET status='taken', taken_at=? WHERE id=? AND status='pending'",
                       (now_iso(), int(pid)))
            row = self.require(pid)
        return row

    def answer(self, pid: int, text: str) -> tuple[dict, bool]:
        """Javobni saqlaydi → (yozuv, yangilandimi). Avvalgi javob ustidan yozilsa rahbarga qayta yetkaziladi."""
        row = self.require(pid)
        if row["status"] == "cancelled":
            raise BridgeError(f"Topshiriq #{pid} bekor qilingan — javob qabul qilinmaydi.")
        text = (text or "").strip()
        if not text:
            raise BridgeError("Javob bo'sh.")
        if len(text) > MAX_ANSWER:
            raise BridgeError(f"Javob juda uzun ({len(text)} belgi, chegara {MAX_ANSWER}). Qisqartiring.")
        updated = row["status"] == "answered"
        self._exec("UPDATE claude_prompts SET status='answered', answer=?, answered_at=?, notified_at=NULL, "
                   "taken_at=COALESCE(taken_at, ?) WHERE id=?", (text, now_iso(), now_iso(), int(pid)))
        return self.require(pid), updated

    def cancel(self, pid: int) -> dict:
        self.require(pid)
        self._exec("UPDATE claude_prompts SET status='cancelled' WHERE id=? AND status IN ('pending','taken')",
                   (int(pid),))
        return self.require(pid)

    def mark_notified(self, pid: int) -> None:
        self._exec("UPDATE claude_prompts SET notified_at=? WHERE id=?", (now_iso(), int(pid)))

    # ------------------------------------------------------------------ o'qish
    def get(self, pid: int) -> dict | None:
        rows = self._rows("SELECT * FROM claude_prompts WHERE id=?", (int(pid),))
        return rows[0] if rows else None

    def require(self, pid: int) -> dict:
        row = self.get(pid)
        if row is None:
            raise BridgeError(f"Topshiriq #{pid} topilmadi.")
        return row

    def list(self, statuses=OPEN, limit: int = 50) -> list[dict]:
        sql, params = "SELECT * FROM claude_prompts", []
        if statuses:
            st = list(statuses)
            sql += f" WHERE status IN ({','.join('?' * len(st))})"
            params = st
        sql += " ORDER BY id DESC LIMIT ?"
        return self._rows(sql, [*params, max(1, min(200, int(limit)))])

    def max_id(self) -> int:
        return int(self._rows("SELECT COALESCE(MAX(id), 0) AS m FROM claude_prompts")[0]["m"])

    def created_since(self, after_id: int, created_by: str) -> list[dict]:
        """3.4.0: shu suhbatda (after_id dan keyin) shu egasi uchun yozilgan promptlar — panel tugmalari uchun."""
        return self._rows("SELECT id, title FROM claude_prompts WHERE id>? AND created_by=? ORDER BY id",
                          (int(after_id), created_by))

    def undelivered(self) -> list[dict]:
        return self._rows("SELECT * FROM claude_prompts WHERE status='answered' AND notified_at IS NULL ORDER BY id")


def queue(db) -> Queue:
    """Ilova bazasi uchun navbat (jadval DB ochilganda yaratiladi)."""
    return Queue.of(db)


# ---------------------------------------------------------------------------------------------- agent vositalari
def tool_ask(db, title: str, prompt: str, created_by: str) -> str:
    try:
        row = queue(db).add(title, prompt, created_by)
    except BridgeError as e:
        return str(e)
    return (f"Claude topshirig'i #{row['id']} tayyor: «{row['title']}». Rahbarga qisqa ayt: panel chatida shu "
            "javob ostida «ChatGPT'da ochish» va «Claude'da ochish» tugmalari bor — prompt maydonga yozilgan holda "
            "ochiladi, faqat Enter bosish qoladi. Claude Desktop ulangan bo'lsa, «HR-Agent topshiriqlarini ol» desa "
            "ham bo'ladi — javob shu yerga keladi. Promptni rahbarga qayta yozib berma.")


def tool_answers(db, task_id: int | None, limit: int = 5) -> str:
    q = queue(db)
    if task_id:
        row = q.get(int(task_id))
        if row is None:
            return f"Claude topshirig'i #{task_id} topilmadi."
        return _describe(row, full=True)
    rows = q.list(statuses=None, limit=max(1, min(20, int(limit or 5))))
    if not rows:
        return "Claude uchun hali topshiriq yo'q."
    return "\n\n".join(_describe(r, full=False) for r in rows)


STATUS_UZ = {"pending": "navbatda (Claude hali olmagan)", "taken": "Claude bajaryapti",
             "answered": "javob berildi", "cancelled": "bekor qilingan"}


def _describe(row: dict, *, full: bool) -> str:
    head = f"#{row['id']} «{row['title']}» — {STATUS_UZ.get(row['status'], row['status'])}"
    if row["status"] != "answered":
        return head
    ans = row["answer"] if full else row["answer"][:600] + ("…" if len(row["answer"]) > 600 else "")
    return f"{head}\nJavob:\n{ans}"


# ---------------------------------------------------------------------------------------------- yetkazish (fon)
def _message(row: dict) -> str:
    ans = row["answer"]
    if len(ans) > NOTIFY_CHARS:
        ans = (ans[:NOTIFY_CHARS]
               + f"…\n\n(Javob uzun — to'liq matnni agentdan so'rang: «Claude javobi #{row['id']}».)")
    return f"✅ Claude topshiriq #{row['id']} «{row['title']}» bo'yicha javob berdi:\n\n{ans}"


_busy: set[str] = set()     # yetkazish ketayotgan bazalar (bitta javob ikki marta yuborilmasin)
_busy_lock = threading.Lock()


async def tick(rec: Recruiter) -> int:
    """Claude javob bergan, lekin rahbarga hali yetkazilmagan topshiriqlar → panel suhbati / Telegram.
    AI ishlatilmaydi (pauzada ham ishlaydi). → nechta yetkazildi."""
    key = str(rec.db.path)
    with _busy_lock:
        if key in _busy:
            return 0
        _busy.add(key)
    try:
        q = queue(rec.db)
        n = 0
        for row in q.undelivered():
            q.mark_notified(row["id"])   # avval belgilanadi: yetkazishda xato bo'lsa ham takror-takror yuborilmaydi
            await deliver(rec, row)
            n += 1
        return n
    finally:
        with _busy_lock:
            _busy.discard(key)


async def deliver(rec: Recruiter, row: dict) -> None:
    from .admin import HISTORY_TURNS
    text = _message(row)
    owner = row.get("created_by") or ""
    if owner.startswith("panel:"):
        from . import panelchat
        uid = owner.split(":", 1)[1]
        if uid.isdigit():
            panelchat._append(rec, int(uid), {"role": "agent", "text": text, "files": [], "audio": None,
                                              "voice_error": False})
    else:
        await rec.notify(text)
    if owner:   # agent keyingi so'rovda javobni bilsin («shu javob bo'yicha e'lon tayyorla» va h.k.)
        hist_key = f"admin_history:{owner}"
        hist = [*rec.db.kv_get(hist_key, []),
                {"role": "user", "content": f"[Tizim: Claude topshiriq #{row['id']} «{row['title']}» javobi keldi]"},
                {"role": "assistant", "content": f"Claude javobi (#{row['id']}):\n{row['answer'][:HISTORY_CHARS]}"}]
        rec.db.kv_set(hist_key, hist[-2 * HISTORY_TURNS:])
    rec.db.log(None, "claude_answer", f"#{row['id']}")
