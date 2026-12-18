"""3.8.0: yordamchi dasturlar qora oyna ochmaydi; berilgan dasturlar ro'yxati va egasiga Telegram hisobot."""
import asyncio
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from recruiter import handover, usage, winproc
from recruiter.billing import limits
from recruiter.billing import license as lic
from recruiter.store import GLOBAL

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"
TOKEN = "123456:ABC-test"


# ---------------------------------------------------------------- qora oynalar
def test_hidden_flag_added_unless_detached():
    assert winproc.with_hidden_flag(0) == winproc.CREATE_NO_WINDOW
    assert winproc.with_hidden_flag(None) == winproc.CREATE_NO_WINDOW
    assert winproc.with_hidden_flag(0x200) == 0x200 | winproc.CREATE_NO_WINDOW
    assert winproc.with_hidden_flag(winproc.DETACHED_PROCESS | 0x200) == winproc.DETACHED_PROCESS | 0x200
    assert winproc.with_hidden_flag(winproc.CREATE_NEW_CONSOLE) == winproc.CREATE_NEW_CONSOLE


def test_popen_patch_only_on_windows_and_once():
    seen = []

    class FakePopen:
        def __init__(self, args, **kw):
            seen.append(kw.get("creationflags"))

    assert winproc.hide_console_windows("linux", FakePopen) is False
    FakePopen(["x"])
    assert seen[-1] is None
    assert winproc.hide_console_windows("win32", FakePopen) is True
    assert winproc.hide_console_windows("win32", FakePopen) is True      # ikkinchi marta o'ramaydi
    FakePopen(["ffmpeg"])
    assert seen[-1] == winproc.CREATE_NO_WINDOW
    FakePopen(["setup.exe"], creationflags=winproc.DETACHED_PROCESS)
    assert seen[-1] == winproc.DETACHED_PROCESS
    asyncio_like = type("WinPopen", (FakePopen,), {})                     # asyncio.windows_utils.Popen kabi voris
    asyncio_like(["cloudflared"])
    assert seen[-1] == winproc.CREATE_NO_WINDOW


def test_main_turns_hiding_on():
    src = (ROOT / "recruiter" / "__main__.py").read_text(encoding="utf-8")
    assert "hide_console_windows()" in src


# ---------------------------------------------------------------- Telegram bot (soxta)
class FakeTg:
    def __init__(self):
        self.calls = []
        self.updates = []
        self.next_id = 100
        self.fail_edit = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if "/botBAD" in request.url.path:
            return httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "is_bot": True, "username": "hisobot_bot"}})
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": self.updates})
        if method == "sendMessage":
            self.next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.next_id}})
        if method == "editMessageText":
            if self.fail_edit:
                return httpx.Response(400, json={"ok": False, "error_code": 400,
                                                 "description": "Bad Request: message to edit not found"})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": body["message_id"]}})
        return httpx.Response(404, json={"ok": False, "error_code": 404, "description": "Not Found"})


@pytest.fixture
def panel(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.web.app import create_app
    app = create_app()
    tg = FakeTg()
    app.state.usage_transport = httpx.MockTransport(tg.handler)
    client = TestClient(app, base_url="https://panel.test")
    r = client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                               "company": "Nur Print", "template": "gift-master"})
    assert r.status_code == 200, r.text
    ws = client.get("/api/me").json()["user"]["workspace"]
    yield client, app, ws, tg
    limits.invalidate()


def _connect(client, tg):
    r = client.post("/api/usage/bot", json={"token": "BAD:x"})
    assert r.status_code == 400 and r.json()["detail"] == "us_bad_token"
    r = client.post("/api/usage/bot", json={"token": TOKEN})
    assert r.status_code == 200, r.text
    assert r.json()["token_set"] and not r.json()["connected"] and r.json()["username"] == "hisobot_bot"
    r = client.post("/api/usage/bot/find")
    assert r.status_code == 400 and r.json()["detail"] == "us_no_start"
    tg.updates = [{"update_id": 1, "message": {"text": "/start", "chat": {"id": 777, "type": "private", "first_name": "Alisher"}}}]
    r = client.post("/api/usage/bot/find")
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["connected"] and st["owner"] == "Alisher"
    assert tg.calls[-1][0] == "sendMessage" and tg.calls[-1][1]["chat_id"] == 777


def test_owner_connects_bot_and_export_is_logged(panel, monkeypatch, tmp_path):
    client, app, ws, tg = panel
    assert client.get("/api/usage").json()["log"] == []
    _connect(client, tg)
    fake = tmp_path / "HR-Agent-Setup-9.9.9.exe"
    fake.write_bytes(b"MZ" + b"0" * 1024)

    async def _inst(version, transport=None):
        return fake
    monkeypatch.setattr(handover, "installer", _inst)
    out = client.post(f"/api/agents/{ws}/handover", json={"data": False, "keys": False}).json()
    assert out["reports"] is True
    log = client.get("/api/usage").json()["log"]
    assert len(log) == 1 and log[0]["reports"] is True and log[0]["company"] == "Nur Print" and log[0]["id"]

    zp = handover.exports_dir() / out["file"]
    with zipfile.ZipFile(zp) as z:
        pkg_name = next(n for n in z.namelist() if n.endswith(handover.EXT))
        readme = next(n for n in z.namelist() if n.endswith(".txt"))
        text = z.read(readme).decode("utf-8-sig")
        (tmp_path / "a.hragent").write_bytes(z.read(pkg_name))
    assert "Nomzodlarning ismi, telefoni va yozishmalari yuborilmaydi" in text
    with zipfile.ZipFile(tmp_path / "a.hragent") as z:
        man = json.loads(z.read("manifest.json"))
        sj = json.loads(z.read("settings.json"))
    assert man["reports"] is True and man["export_id"] == log[0]["id"]
    assert sj["usage"] == {"token": TOKEN, "chat_id": 777}

    assert client.post("/api/usage/bot/off").json()["connected"] is False
    out2 = client.post(f"/api/agents/{ws}/handover", json={}).json()
    assert out2["reports"] is False
    assert len(client.get("/api/usage").json()["log"]) == 2


def test_installed_copy_reports_and_updates_one_message(panel, monkeypatch, tmp_path):
    client, app, ws, tg = panel
    _connect(client, tg)
    from recruiter.settings import get_store
    store = get_store()
    rec = app.state.runtime.agents[ws].rec
    pkg = handover.build_package(store, ws, tmp_path / f"a{handover.EXT}", name="Malika", role_title="HR rekruter",
                                 db=rec.db, export_id="abc123", usage=usage.package_config(store))

    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()          # yangi kompyuter
    limits.invalidate()
    st2 = get_store()
    handover.import_package(st2, pkg)
    cfg = st2.get(GLOBAL, usage.REPORT_KEY)
    assert cfg["chat_id"] == 777 and cfg["export_id"] == "abc123" and cfg["install_id"]
    assert st2.get(GLOBAL, usage.REPORT_TOKEN) == TOKEN
    assert st2.get(GLOBAL, usage.OWNER_TOKEN, "", inherit=False) in ("", None)   # nusxa egasining botini boshqarmaydi

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(tg.handler)) as http:
            assert await usage.report(st2, http, stats={"total": 5, "week": 2}, licence={"plan": "sinov", "expires": ""})
            first = st2.get(GLOBAL, usage.REPORT_KEY)["msg_id"]
            assert await usage.report(st2, http)
            assert st2.get(GLOBAL, usage.REPORT_KEY)["msg_id"] == first
            tg.fail_edit = True                               # egasi xabarni o'chirgan
            assert await usage.report(st2, http)
            assert st2.get(GLOBAL, usage.REPORT_KEY)["msg_id"] != first
    tg.calls.clear()
    asyncio.run(go())
    methods = [c[0] for c in tg.calls]
    assert methods == ["sendMessage", "editMessageText", "editMessageText", "sendMessage"]
    text = tg.calls[0][1]["text"]
    assert "Malika" in text and "jami 5 ta" in text and "abc123" in text and tg.calls[0][1]["chat_id"] == 777


def test_copy_without_report_config_stays_silent(tmp_path, monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    limits.invalidate()
    from recruiter.settings import get_store
    st = get_store()
    usage.install_from_package(st, None, "x")
    usage.install_from_package(st, {"token": "t", "chat_id": "nope"}, "x")
    assert st.get(GLOBAL, usage.REPORT_KEY, None, inherit=False) is None

    async def go():
        async with httpx.AsyncClient() as http:
            assert await usage.report(st, http) is False
        await asyncio.wait_for(usage.loop(st, None, first_delay=0), 1)   # sozlanmagan: darhol tugaydi
    asyncio.run(go())


def test_card_text_has_no_candidate_details():
    txt = usage.card_text({"company": "Nur Print", "name": "Malika", "role_title": "HR"},
                          {"installed": "2026-12-18T10:00:00+00:00", "install_id": "a1", "export_id": "b2"},
                          stats={"total": 3, "week": 1}, licence={"plan": "faol", "expires": "2027-01-01 gacha"})
    assert "Nur Print" in txt and "Malika (HR)" in txt and "faol, 2027-01-01 gacha" in txt
    assert "telefon" not in txt.lower()


def test_usage_api_closed_on_locked_copy(panel):
    client, app, ws, tg = panel
    from recruiter.settings import get_store
    get_store().set(GLOBAL, handover.LOCK_KEY, {"workspace": ws, "name": "Malika"})
    assert client.get("/api/usage").status_code == 403
    assert client.post("/api/usage/bot", json={"token": TOKEN}).status_code == 403


def test_i18n_usage_keys_in_all_languages():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    keys = set(re.findall(r't\("((?:us|ho)\.[a-z_]*[a-z])"', js)) | {"err.us_bad_token", "err.us_no_start",
                                                                      "err.us_network", "err.us_send_failed",
                                                                      "err.us_tg_webhook_set"}
    for k in keys:
        assert i18n.count(f'"{k}":') == 3, k


def test_anketa_nested_children_render_as_elements():
    """22-savol (dasturlarni foizda baholash) «[object HTMLDivElement]» bo'lib chiqardi: ichma-ich ro'yxat yoyilmagan."""
    html = (STATIC / "anketa.html").read_text(encoding="utf-8")
    assert "kids.flat(Infinity)" in html
    assert "kids.flat()" not in html
