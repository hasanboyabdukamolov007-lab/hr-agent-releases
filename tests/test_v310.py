"""3.1.0: agent Claude uchun prompt yozadi → Claude Desktop MCP orqali bajaradi → javob rahbarga keladi.
Internetga chiqmaydi: MCP server alohida jarayonda (stdio) haqiqiy bazada sinaladi."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from recruiter import admin, claude_bridge, mcp_server
from recruiter.claude_bridge import BridgeError, Queue
from recruiter.db import DB


def _workspace_db(root: Path, slug: str) -> Path:
    d = root / "workspaces" / slug / "data"
    d.mkdir(parents=True)
    DB(d / "recruiter.db").conn.close()        # ilova bazasi (jadval DB ochilganda yaratiladi)
    return d / "recruiter.db"


def _queue(path: Path) -> Queue:
    return Queue(sqlite3.connect(path, isolation_level=None))


# ---------------------------------------------------------------------------------------------- navbat
def test_queue_lifecycle_and_limits(tmp_path):
    q = Queue.of(DB(tmp_path / "r.db"))
    row = q.add("  Pechatnik   e'loni ", "Pechatnik uchun e'lon yoz.", "panel:1")
    assert row["title"] == "Pechatnik e'loni" and row["status"] == "pending" and row["created_by"] == "panel:1"
    assert q.add("", "Birinchi qator\nikkinchi")["title"] == "Birinchi qator"
    assert [r["id"] for r in q.list()] == [2, 1]
    assert q.take(1)["status"] == "taken" and q.take(1)["taken_at"]
    r, replaced = q.answer(1, "  Tayyor e'lon  ")
    assert r["status"] == "answered" and r["answer"] == "Tayyor e'lon" and not replaced and r["notified_at"] is None
    q.mark_notified(1)
    r, replaced = q.answer(1, "Yangi variant")
    assert replaced and r["notified_at"] is None          # qayta javob — rahbarga qayta yetkaziladi
    assert q.cancel(2)["status"] == "cancelled"
    with pytest.raises(BridgeError):
        q.answer(2, "kech")
    for bad in (lambda: q.add("x", "   "), lambda: q.add("x", "a" * (claude_bridge.MAX_PROMPT + 1)),
                lambda: q.answer(1, ""), lambda: q.take(99)):
        with pytest.raises(BridgeError):
            bad()
    assert [r["id"] for r in q.list()] == []              # ochiqlar: pending/taken


def test_admin_tools_registered_and_queue_prompt(tmp_path):
    names = {t["name"]: t for t in admin.TOOLS}
    for n in ("ask_claude", "claude_answers"):
        sch = names[n]["input_schema"]
        assert names[n]["strict"] and set(sch["required"]) == set(sch["properties"])   # strict: hammasi majburiy
    db = DB(tmp_path / "r.db")

    class Rec:
        pass
    rec = Rec()
    rec.db, rec.cfg, rec.settings = db, None, None
    agent = admin.AdminAgent(rec)  # type: ignore[arg-type]
    agent._owner = "panel:7"
    text, files = asyncio.run(agent._run_tool("ask_claude", {"title": "Tahlil", "prompt": "Quyidagini tahlil qil"}))
    assert "#1" in text and "HR-Agent topshiriqlarini ol" in text and files == []
    row = claude_bridge.queue(db).get(1)
    assert row["created_by"] == "panel:7" and row["prompt"] == "Quyidagini tahlil qil"
    text, _ = asyncio.run(agent._run_tool("claude_answers", {"task_id": None, "limit": 5}))
    assert "#1 «Tahlil»" in text and "navbatda" in text
    claude_bridge.queue(db).answer(1, "Natija: hammasi yaxshi")
    text, _ = asyncio.run(agent._run_tool("claude_answers", {"task_id": 1, "limit": 5}))
    assert "javob berildi" in text and "Natija: hammasi yaxshi" in text
    assert "topilmadi" in asyncio.run(agent._run_tool("claude_answers", {"task_id": 9, "limit": 5}))[0]


def test_admin_prompt_mentions_claude():
    import inspect

    from recruiter import prompts
    src = inspect.getsource(prompts.admin_system)
    assert "ask_claude" in src and "claude_answers" in src


# ---------------------------------------------------------------------------------------------- MCP (stdio)
def _mcp(env_root: Path, messages: list, extra_env: dict | None = None) -> list[dict]:
    env = {**os.environ, "HR_AGENT_DATA": str(env_root), "PYTHONPATH": str(ROOT), **(extra_env or {})}
    env.pop("HR_AGENT_WORKSPACE", None)
    env.update(extra_env or {})
    data = "".join((m if isinstance(m, str) else json.dumps(m)) + "\n" for m in messages)
    p = subprocess.run([sys.executable, "-m", "recruiter", "mcp"], input=data.encode(), capture_output=True,
                       env=env, cwd=str(ROOT), timeout=60, check=False)
    assert p.returncode == 0, p.stderr.decode()
    lines = [ln for ln in p.stdout.decode("utf-8").splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines]                 # stdout'da faqat JSON-RPC bo'lishi shart


def _call(i: int, name: str, args: dict) -> dict:
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}


def test_mcp_server_end_to_end(tmp_path):
    dbp = _workspace_db(tmp_path, "nur-print")
    q = _queue(dbp)
    q.add("Pechatnik e'loni", "Pechatnik uchun Telegram e'lon yoz, o'zbekcha.", "panel:1")
    out = _mcp(tmp_path, [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        _call(3, "list_tasks", {}),
        _call(4, "get_task", {"id": 1}),
        _call(5, "submit_answer", {"id": 1, "answer": "📢 Pechatnik kerak! ..."}),
        _call(6, "list_tasks", {}),
        _call(7, "list_tasks", {"include_answered": True}),
        _call(8, "get_task", {"id": 42}),
        {"jsonrpc": "2.0", "id": 9, "method": "ping"},
        {"jsonrpc": "2.0", "id": 10, "method": "nope"},
        "{not json",
        _call(11, "rm_rf", {}),
    ])
    by_id = {m.get("id"): m for m in out}
    assert len(out) == 12                                     # bildirishnomaga javob yo'q
    init = by_id[1]["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "hr-agent"
    assert "submit_answer" in init["instructions"] and init["capabilities"]["tools"]
    assert {t["name"] for t in by_id[2]["result"]["tools"]} == {"list_tasks", "get_task", "submit_answer"}
    tasks = json.loads(by_id[3]["result"]["content"][0]["text"])["tasks"]
    assert tasks == [{"workspace": "nur-print", "id": 1, "title": "Pechatnik e'loni", "status": "pending",
                      "created_at": tasks[0]["created_at"], "preview": "Pechatnik uchun Telegram e'lon yoz, o'zbekcha."}]
    got = by_id[4]["result"]
    assert not got["isError"] and "Pechatnik uchun Telegram e'lon yoz" in got["content"][0]["text"]
    assert "submit_answer with id=1" in got["content"][0]["text"]
    assert not by_id[5]["result"]["isError"] and "saved" in by_id[5]["result"]["content"][0]["text"]
    assert "No HR-Agent tasks" in by_id[6]["result"]["content"][0]["text"]
    assert "answered" in by_id[7]["result"]["content"][0]["text"]
    assert by_id[8]["result"]["isError"] and "topilmadi" in by_id[8]["result"]["content"][0]["text"]
    assert by_id[9]["result"] == {} and by_id[10]["error"]["code"] == -32601
    assert by_id[None]["error"]["code"] == -32700 and by_id[11]["error"]["code"] == -32602
    row = q.get(1)
    assert row["status"] == "answered" and row["answer"] == "📢 Pechatnik kerak! ..." and row["taken_at"]


def test_mcp_unknown_protocol_and_no_data(tmp_path):
    out = _mcp(tmp_path, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999"}},
                          _call(2, "list_tasks", {})])
    assert out[0]["result"]["protocolVersion"] == mcp_server.PROTOCOLS[0]
    assert out[1]["result"]["isError"] and "HR-Agent" in out[1]["result"]["content"][0]["text"]
    assert not (tmp_path / "workspaces").exists()            # server hech narsa yaratmaydi


def test_mcp_several_workspaces(tmp_path):
    a, b = _workspace_db(tmp_path, "alfa"), _workspace_db(tmp_path, "beta")
    _queue(a).add("A ish", "A prompt")
    _queue(b).add("B ish", "B prompt")
    out = _mcp(tmp_path, [_call(1, "list_tasks", {}), _call(2, "get_task", {"id": 1}),
                          _call(3, "get_task", {"id": 1, "workspace": "beta"}),
                          _call(4, "submit_answer", {"id": 1, "answer": "B javob", "workspace": "beta"})])
    tasks = json.loads(out[0]["result"]["content"][0]["text"])["tasks"]
    assert {(t["workspace"], t["title"]) for t in tasks} == {("alfa", "A ish"), ("beta", "B ish")}
    assert out[1]["result"]["isError"] and "workspace" in out[1]["result"]["content"][0]["text"]
    assert "B prompt" in out[2]["result"]["content"][0]["text"] and 'workspace="beta"' in out[2]["result"]["content"][0]["text"]
    assert _queue(b).get(1)["answer"] == "B javob" and _queue(a).get(1)["status"] == "pending"
    out = _mcp(tmp_path, [_call(1, "get_task", {"id": 1})], {"HR_AGENT_WORKSPACE": "alfa"})
    assert "A prompt" in out[0]["result"]["content"][0]["text"]


def test_mcp_handles_batch_and_client_responses():
    s = mcp_server.Server()
    assert s.handle({"jsonrpc": "2.0", "id": 5, "result": {}}) is None           # mijoz javobi
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"}) is None
    assert s.handle({"jsonrpc": "2.0", "id": 1, "method": 5})["error"]["code"] == -32600
    assert s.handle({"jsonrpc": "1.0", "id": 2, "method": "ping"})["error"]["code"] == -32600
    import io
    out = io.BytesIO()
    mcp_server.serve(io.BytesIO(b'[{"jsonrpc":"2.0","id":1,"method":"ping"},'
                                b'{"jsonrpc":"2.0","method":"notifications/initialized"}]\n\n'), out)
    assert json.loads(out.getvalue()) == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


# ---------------------------------------------------------------------------------------------- Claude Desktop sozlamasi
def test_install_and_uninstall_claude_config(tmp_path):
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    ok, msg = mcp_server.install_claude(cfg)                 # fayl yo'q — yaratiladi
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert ok and data["mcpServers"]["hr-agent"]["command"] == sys.executable and "Quit" in msg
    cfg.write_text(json.dumps({"mcpServers": {"filesystem": {"command": "npx", "args": ["x"]}},
                               "preferences": {"a": 1}}), encoding="utf-8")
    ok, _ = mcp_server.install_claude(cfg)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert ok and data["preferences"] == {"a": 1} and data["mcpServers"]["filesystem"]["args"] == ["x"]
    assert data["mcpServers"]["hr-agent"] == mcp_server.server_entry()
    backups = list(cfg.parent.glob("claude_desktop_config.json.bak-*"))
    assert backups
    ok, msg = mcp_server.install_claude(cfg)
    assert ok and "already" in msg                           # takrorlansa — o'zgarmaydi
    ok, _ = mcp_server.uninstall_claude(cfg)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert ok and "hr-agent" not in data["mcpServers"] and "filesystem" in data["mcpServers"]
    assert mcp_server.uninstall_claude(cfg)[0]
    cfg.write_text("{broken", encoding="utf-8")
    ok, msg = mcp_server.install_claude(cfg)
    assert not ok and "not valid JSON" in msg and cfg.read_text(encoding="utf-8") == "{broken"
    cfg.write_text('\ufeff{"mcpServers": []}', encoding="utf-8")
    assert not mcp_server.install_claude(cfg)[0]


def test_cli_install_uses_appdata(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "claude_config_path", lambda: tmp_path / "c.json")
    assert mcp_server.main(["--install-claude", "--quiet"]) == 0
    assert "hr-agent" in json.loads((tmp_path / "c.json").read_text())["mcpServers"]
    assert mcp_server.main(["--uninstall-claude", "--quiet"]) == 0


# ---------------------------------------------------------------------------------------------- javobni yetkazish
def _app():
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from fastapi.testclient import TestClient

    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    me = client.get("/api/me").json()["user"]
    client.get("/api/overview")
    return client, app.state.runtime.agents[me["workspace"]].rec, me


def test_answer_delivered_to_panel_chat_once():
    client, rec, me = _app()
    owner = f"panel:{me['id']}"
    q = claude_bridge.queue(rec.db)
    q.add("Intervyu savollari", "Pechatnik uchun 10 ta savol", owner)
    assert asyncio.run(claude_bridge.tick(rec)) == 0         # hali javob yo'q
    q.answer(1, "1. Qaysi mashinalarda ishlagansiz?\n2. ...")
    assert asyncio.run(claude_bridge.tick(rec)) == 1
    assert asyncio.run(claude_bridge.tick(rec)) == 0         # ikkinchi marta yuborilmaydi
    msgs = client.get("/api/chat").json()["messages"]
    assert msgs[-1]["role"] == "agent" and "Claude topshiriq #1 «Intervyu savollari»" in msgs[-1]["text"]
    assert "Qaysi mashinalarda" in msgs[-1]["text"]
    hist = rec.db.kv_get(f"admin_history:{owner}", [])
    assert hist[-1]["role"] == "assistant" and "Qaysi mashinalarda" in hist[-1]["content"]
    assert q.get(1)["notified_at"]


def test_answer_from_telegram_owner_goes_to_notify_and_long_answer_cut():
    _client, rec, _me = _app()
    sent: list[str] = []

    async def notifier(text, files):
        sent.append(text)
    rec.notifiers.append(notifier)
    q = claude_bridge.queue(rec.db)
    q.add("Hisobot", "Oylik hisobot yoz", "123456")
    q.answer(1, "A" * (claude_bridge.NOTIFY_CHARS + 500))
    from recruiter.scheduler import Scheduler
    asyncio.run(Scheduler(rec).tick())                       # fon vazifasi orqali
    # Scheduler soatga qarab boshqa xabar (masalan, ertalabki hisobot) ham yuborishi mumkin
    sent = [t for t in sent if "Claude" in t]
    assert len(sent) == 1 and "Claude javobi #1" in sent[0] and len(sent[0]) < claude_bridge.NOTIFY_CHARS + 400
    assert rec.db.kv_get("admin_history:123456", [])[-1]["content"].startswith("Claude javobi (#1)")


def test_delivery_works_while_paused():
    _client, rec, _me = _app()
    sent: list[str] = []

    async def notifier(text, files):
        sent.append(text)
    rec.notifiers.append(notifier)
    rec.paused = True
    q = claude_bridge.queue(rec.db)
    q.add("X", "Y", "1")
    q.answer(1, "Z")
    from recruiter.scheduler import Scheduler
    asyncio.run(Scheduler(rec).tick())
    assert sent and "Z" in sent[0]
