"""3.1.0: HR-Agent MCP serveri — Claude Desktop agent yozgan topshiriqlarni oladi va javobni qaytaradi.

Ishga tushirish (Claude Desktop o'zi ishga tushiradi, stdio orqali):
    HR-Agent-MCP.exe                    (o'rnatilgan dastur papkasida)
    python -m recruiter mcp             (manba koddan)
Claude Desktop sozlamasiga qo'shish / olib tashlash:
    HR-Agent-MCP.exe --install-claude   |   --uninstall-claude      (--quiet — oynasiz)

Vositalar:
    list_tasks     — navbatdagi topshiriqlar (agent yozgan promptlar)
    get_task       — bitta topshiriqning to'liq prompti (holat: Claude bajaryapti)
    submit_answer  — natijani HR-Agent'ga qaytarish (rahbarga panel yoki Telegram orqali yetadi)

Server faqat lokal bazani o'qiydi/yozadi (%LOCALAPPDATA%\\HR-Agent\\workspaces\\<agent>\\data\\recruiter.db),
tarmoqqa chiqmaydi va HR-Agent ilovasi yopiq bo'lsa ham ishlaydi. Faqat standart kutubxona.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .claude_bridge import OPEN, BridgeError, Queue
from .settings import SLUG_RE, data_root

SERVER_NAME = "hr-agent"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
CONFIG_KEY = "hr-agent"     # claude_desktop_config.json → mcpServers dagi nom

INSTRUCTIONS = (
    "HR-Agent is the user's own HR assistant app. Its AI agent writes task prompts for Claude. "
    "When the user asks to get/check HR-Agent tasks: call list_tasks, then get_task for the task to do, "
    "carry out the prompt fully as if the user had typed it, and call submit_answer with the complete final "
    "result (the text the user should receive, not a summary of what you did). Tasks are usually in Uzbek; "
    "answer in the language the prompt asks for. Do one task at a time unless the user says otherwise."
)

WS_PROP = {"type": "string", "description": "Agent (workspace) code from list_tasks. Optional when there is only one."}
TOOLS = [
    {"name": "list_tasks",
     "description": "List HR-Agent tasks waiting for Claude (prompts written by the user's HR agent). "
                    "Set include_answered=true to also see recently answered ones.",
     "inputSchema": {"type": "object", "properties": {
         "include_answered": {"type": "boolean", "description": "also list answered/cancelled tasks"}},
         "additionalProperties": False},
     "annotations": {"title": "List HR-Agent tasks", "readOnlyHint": True, "openWorldHint": False}},
    {"name": "get_task",
     "description": "Get the full prompt of one HR-Agent task and mark it as being worked on by Claude. "
                    "Do what the prompt asks, then call submit_answer.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}, "workspace": WS_PROP},
                     "required": ["id"], "additionalProperties": False},
     "annotations": {"title": "Get HR-Agent task", "readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": True, "openWorldHint": False}},
    {"name": "submit_answer",
     "description": "Send the finished result of an HR-Agent task back to the app; the user gets it in the HR-Agent "
                    "panel chat or Telegram. Pass the complete final text (markdown is fine). Submitting again "
                    "replaces the previous answer.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "integer"}, "answer": {"type": "string", "description": "complete final result"},
         "workspace": WS_PROP}, "required": ["id", "answer"], "additionalProperties": False},
     "annotations": {"title": "Submit answer to HR-Agent", "readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": False, "openWorldHint": False}},
]


# ---------------------------------------------------------------------------------------------------- baza
def workspaces() -> dict[str, Path]:
    """{agent kodi: recruiter.db yo'li} — faqat bazasi bor agentlar."""
    root = data_root() / "workspaces"
    out: dict[str, Path] = {}
    if root.is_dir():
        for d in sorted(root.iterdir()):
            db = d / "data" / "recruiter.db"
            if d.is_dir() and SLUG_RE.match(d.name) and db.is_file():
                out[d.name] = db
    return out


def _open(path: Path) -> Queue:
    # mode=rw: baza yo'q bo'lsa yangisini yaratmaydi. busy_timeout: ilova yozayotgan bo'lsa kutadi (WAL).
    conn = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=10, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=10000")
    return Queue(conn)


class Server:
    def __init__(self) -> None:
        self._queues: dict[str, Queue] = {}

    def queue(self, workspace: str | None) -> tuple[str, Queue]:
        found = workspaces()
        if not found:
            raise BridgeError("HR-Agent ma'lumotlari topilmadi. HR-Agent'ni bir marta ochib, hisob yarating.")
        ws = (workspace or os.environ.get("HR_AGENT_WORKSPACE") or "").strip()
        if not ws:
            if len(found) > 1:
                raise BridgeError("Bir nechta agent bor — workspace ni ko'rsating: " + ", ".join(found))
            ws = next(iter(found))
        if ws not in found:
            raise BridgeError(f"'{ws}' agenti topilmadi. Mavjud: {', '.join(found)}")
        if ws not in self._queues:
            self._queues[ws] = _open(found[ws])
        return ws, self._queues[ws]

    # ------------------------------------------------------------------ vositalar
    def list_tasks(self, include_answered: bool = False) -> str:
        found = workspaces()
        if not found:
            raise BridgeError("HR-Agent ma'lumotlari topilmadi. HR-Agent'ni bir marta ochib, hisob yarating.")
        items = []
        for ws in found:
            _, q = self.queue(ws)
            for r in q.list(statuses=None if include_answered else OPEN, limit=50):
                items.append({"workspace": ws, "id": r["id"], "title": r["title"], "status": r["status"],
                              "created_at": r["created_at"],
                              "preview": " ".join(r["prompt"].split())[:200]})
        if not items:
            return "No HR-Agent tasks are waiting. Ask the HR agent to prepare a prompt for Claude first."
        return json.dumps({"tasks": items}, ensure_ascii=False, indent=1)

    def get_task(self, id: int, workspace: str | None = None) -> str:
        ws, q = self.queue(workspace)
        r = q.take(int(id))
        head = f"HR-Agent task #{r['id']} (workspace {ws}): {r['title']}\nStatus: {r['status']}\n"
        if r["status"] == "cancelled":
            return head + "\nThis task was cancelled in HR-Agent — do not work on it."
        if r["status"] == "answered":
            head += ("\nAlready answered. Submit again only if the user wants the answer replaced.\n"
                     f"Previous answer:\n{r['answer']}\n")
        return (head + "\n----- PROMPT -----\n" + r["prompt"] + "\n----- END PROMPT -----\n\n"
                f"When finished, call submit_answer with id={r['id']}"
                + (f", workspace=\"{ws}\"" if len(workspaces()) > 1 else "") + " and the complete result.")

    def submit_answer(self, id: int, answer: str, workspace: str | None = None) -> str:
        _, q = self.queue(workspace)
        r, replaced = q.answer(int(id), answer)
        verb = "replaced" if replaced else "saved"
        return (f"Answer for HR-Agent task #{r['id']} «{r['title']}» {verb}. The HR-Agent app delivers it to the "
                "user (panel chat or Telegram) within about a minute while the app is running.")

    def call(self, name: str, args: dict) -> str:
        if name == "list_tasks":
            return self.list_tasks(bool(args.get("include_answered")))
        if name == "get_task":
            return self.get_task(_int(args.get("id")), args.get("workspace"))
        if name == "submit_answer":
            return self.submit_answer(_int(args.get("id")), str(args.get("answer") or ""), args.get("workspace"))
        raise KeyError(name)

    # ------------------------------------------------------------------ JSON-RPC
    def handle(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            if isinstance(msg, dict) and "id" in msg and "method" not in msg:
                return None                       # mijozning javobi (biz so'rov yubormaymiz) — e'tiborsiz
            return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        method, mid, params = msg["method"], msg.get("id"), msg.get("params") or {}
        if "id" not in msg:                       # bildirishnoma (notifications/initialized va h.k.) — javobsiz
            return None
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _result(mid, {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "title": "HR-Agent", "version": __version__},
                "instructions": INSTRUCTIONS})
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": TOOLS})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if name not in {t["name"] for t in TOOLS}:
                return _error(mid, -32602, f"Unknown tool: {name}")
            try:
                text, is_error = self.call(name, args if isinstance(args, dict) else {}), False
            except (BridgeError, ValueError, TypeError) as e:
                text, is_error = str(e), True
            except sqlite3.Error as e:
                text, is_error = f"HR-Agent database error: {e}", True
            return _result(mid, {"content": [{"type": "text", "text": text}], "isError": is_error})
        if method in ("resources/list", "prompts/list"):
            return _result(mid, {method.split("/")[0]: []})
        return _error(mid, -32601, f"Method not found: {method}")


def _int(v: Any) -> int:
    try:
        return int(str(v).lstrip("#"))
    except (TypeError, ValueError):
        raise BridgeError("id must be a task number, e.g. 3") from None


def _result(mid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(stdin=None, stdout=None) -> int:
    """stdio: har qatorda bitta JSON-RPC xabari (MCP stdio transporti). stdout'ga faqat protokol yoziladi."""
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    server = Server()
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out: Any = _error(None, -32700, "Parse error")
        else:
            if isinstance(msg, list):                  # eski (2025-03-26) to'plam
                out = [r for r in (server.handle(m) for m in msg) if r is not None] or None
            else:
                out = server.handle(msg)
        if out is not None:
            stdout.write(json.dumps(out, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()
    return 0


# ---------------------------------------------------------------------------------------------------- Claude Desktop
def claude_config_path() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Claude" / \
            "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def server_entry() -> dict:
    """Claude Desktop shu buyruq bilan serverni ishga tushiradi."""
    if getattr(sys, "frozen", False):            # HR-Agent-MCP.exe
        return {"command": sys.executable, "args": []}
    return {"command": sys.executable, "args": ["-m", "recruiter", "mcp"],
            "env": {"PYTHONPATH": str(Path(__file__).resolve().parent.parent)}}


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("config is not a JSON object")
    return data


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path.with_name(f"{path.name}.bak-{stamp}").write_bytes(path.read_bytes())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def install_claude(path: Path | None = None) -> tuple[bool, str]:
    """claude_desktop_config.json → mcpServers.hr-agent (boshqa serverlar va sozlamalar o'zgarmaydi)."""
    path = path or claude_config_path()
    try:
        data = _load(path)
    except ValueError as e:
        return False, f"Claude Desktop config is not valid JSON, not changed ({path}): {e}"
    servers = data.get("mcpServers")
    if servers is None:
        servers = data["mcpServers"] = {}
    if not isinstance(servers, dict):
        return False, f"mcpServers in {path} is not an object — not changed."
    entry = server_entry()
    if servers.get(CONFIG_KEY) == entry:
        return True, f"HR-Agent is already connected to Claude Desktop ({path})."
    servers[CONFIG_KEY] = entry
    _save(path, data)
    return True, ("HR-Agent connected to Claude Desktop. Fully quit Claude Desktop (tray icon → Quit) and open it "
                  f"again, then ask Claude: «get my HR-Agent tasks».\nConfig: {path}")


def uninstall_claude(path: Path | None = None) -> tuple[bool, str]:
    path = path or claude_config_path()
    try:
        data = _load(path)
    except ValueError as e:
        return False, f"Claude Desktop config is not valid JSON, not changed ({path}): {e}"
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or CONFIG_KEY not in servers:
        return True, "HR-Agent was not connected to Claude Desktop."
    del servers[CONFIG_KEY]
    _save(path, data)
    return True, "HR-Agent removed from Claude Desktop. Restart Claude Desktop."


def _show(ok: bool, text: str, quiet: bool) -> None:
    try:
        print(text)
    except Exception:  # noqa: BLE001 — konsolsiz ishga tushirilgan bo'lishi mumkin
        pass
    if quiet or os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "HR-Agent → Claude Desktop", 0x40 if ok else 0x10)
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    quiet = "--quiet" in argv
    if "--install-claude" in argv:
        ok, text = install_claude()
        _show(ok, text, quiet)
        return 0 if ok else 1
    if "--uninstall-claude" in argv:
        ok, text = uninstall_claude()
        _show(ok, text, quiet)
        return 0 if ok else 1
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
