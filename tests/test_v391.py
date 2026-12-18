"""3.9.1: dizayner maketini rahbar panelda ko'rib, «Mijozga yuborish» ni bosganda agentning o'z kanalidan
mijozga yuborish. Agentning o'zi fayl yubora olmaydi; tasdiqsiz hech narsa ketmaydi.

Ishga tushirish:  python -m pytest tests/test_v384.py -q
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recruiter import computer
from recruiter.channels.base import Hold
from recruiter.channels.hub import ChannelHub
from recruiter.computer.deliver import MAX_CAPTION, DeliveryError, can_deliver, folder_from_result
from tests.test_panel_chat import _setup
from tests.test_v260 import rec, run  # noqa: F401  (rec — fixture)
from tests.test_v340 import SPEC, _pc

STATIC = Path(__file__).resolve().parent.parent / "recruiter" / "web" / "static"
NODE = shutil.which("node")
SLUG = "dizayner-yordamchisi"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _design(rec, *, chat=True, approve=True, files=("vizitka.png", "vizitka.pdf")):  # noqa: F811
    """Kompyuter konnektori, rol suhbati va design_create chaqiruvi (ixtiyoriy tasdiq bilan)."""
    book = rec.connectors
    pc, seen = _pc(book.workspace_dir)
    book.computer_factory = lambda: pc
    c = run(book.sync(book.create(name="", url="local://computer", auth="none", template="computer")["id"]))
    book.set_rules(c["id"], {"design_create": {"on": True, "roles": [SLUG]}}, set(rec.roles.all()))
    rc = rec.role_chats.open("telegram", 5551234, SLUG, name="Aziz", username="aziz_m") if chat else None
    key = {t["name"]: t for t in book.tools_for_role(SLUG)}["design_create"]["key"]
    res = run(book.request(key, SPEC, role=SLUG, chat_id=rc["id"] if rc else None))
    assert res["status"] == "pending"
    if not approve:
        return res["call_id"], rc, None
    done = run(book.approve(res["call_id"], "hr"))
    assert done["status"] == "done", done
    folder = Path(folder_from_result(done["text"]))
    for name in files:
        (folder / name).write_bytes(PNG if name.endswith(".png") else b"%PDF-1.4 maket")
    return res["call_id"], rc, folder


def _sender(rec, ok=True):  # noqa: F811
    sent = []

    async def send(external_id, path, caption=""):
        sent.append((external_id, Path(path).name, caption))
        if isinstance(ok, Exception):
            raise ok
        return ok
    rec.role_file_senders["telegram"] = send
    return sent


# ================================================================== 1. fayllar va xavfsizlik
def test_folder_and_files_listed_only_from_design_folder(rec, tmp_path):  # noqa: F811
    cid, rc, folder = _design(rec, files=("vizitka.png", "vizitka.pdf", "notes.txt", ".hidden.png", "b.JPG"))
    _sender(rec)
    d = rec.design_delivery.files(cid, "ru")
    names = [f["name"] for f in d["files"]]
    assert names == ["b.JPG", "vizitka.pdf", "vizitka.png"]           # txt, yashirin va .cdr ro'yxatda yo'q
    assert {f["kind"] for f in d["files"]} == {"image", "pdf"} and not any(f["sent_at"] for f in d["files"])
    assert d["to"] == {"chat_id": rc["id"], "name": "Aziz", "username": "aziz_m", "channel": "telegram",
                       "can_send": True}                                # tashqi ID panelga chiqmaydi
    assert d["caption"].startswith("Черновик")
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG)
    (folder / "link.png").symlink_to(outside)
    assert "link.png" not in [f["name"] for f in rec.design_delivery.files(cid)["files"]]
    for bad in ("../secret.png", "/etc/passwd", str(outside), "link.png", "notes.txt", ".hidden.png", "", "yoq.png",
                "sub/vizitka.png"):
        with pytest.raises(DeliveryError) as e:
            rec.design_delivery.path(cid, bad)
        assert e.value.code == "bad_file", bad
    assert rec.design_delivery.path(cid, "vizitka.png") == folder / "vizitka.png"


def test_folder_must_stay_inside_workspace(rec):  # noqa: F811
    cid, _rc, folder = _design(rec)
    for fake in ("/tmp", str(Path(rec.connectors.workspace_dir) / "dizayn"), ""):
        rec.db._x("UPDATE connector_calls SET result=? WHERE id=?", (f"Tayyor.\nPapka: {fake}\n", cid))
        with pytest.raises(DeliveryError) as e:
            rec.design_delivery.files(cid)
        assert e.value.code == "no_folder", fake
    rec.db._x("UPDATE connector_calls SET result=? WHERE id=?", (f"Papka: {folder}\n", cid))
    shutil.rmtree(folder)
    with pytest.raises(DeliveryError) as e:
        rec.design_delivery.files(cid)
    assert e.value.code == "gone"


def test_nothing_before_approval(rec):  # noqa: F811
    cid, _rc, _ = _design(rec, approve=False)
    sent = _sender(rec)
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid, "vizitka.png", "", by="hr"))
    assert e.value.code == "not_done" and sent == []
    rec.connectors.deny(cid, "hr")
    with pytest.raises(DeliveryError) as e:
        rec.design_delivery.files(cid)
    assert e.value.code == "not_done"
    assert not can_deliver({"tool": "design_create", "status": "denied", "chat_id": 1})
    assert not can_deliver({"tool": "design_create", "status": "done", "chat_id": None})
    assert not can_deliver({"tool": "run_script", "status": "done", "chat_id": 1})
    assert can_deliver({"tool": "design_create", "status": "done", "chat_id": 1})


def test_agent_has_no_send_tool():
    """Fayl yuborish AI asbobi emas — faqat rahbar paneldagi tugma."""
    names = {t["name"] for t in computer.TOOLS}
    assert names == {"list_apps", "design_create", "run_script", "open_file"}
    desc = next(t for t in computer.TOOLS if t["name"] == "design_create")["description"]
    assert "Mijozga yuborish" in desc


# ================================================================== 2. yuborish
def test_send_goes_to_the_chat_that_asked(rec):  # noqa: F811
    cid, rc, _ = _design(rec)
    sent = _sender(rec)
    r = run(rec.design_delivery.send(cid, "vizitka.png", "  Ko'rib chiqing\r\n ", by="hr"))
    assert sent == [("5551234", "vizitka.png", "Ko'rib chiqing")]
    assert r["ok"] and r["file"] == "vizitka.png" and "external_id" not in r["to"] and r["to"]["chat_id"] == rc["id"]
    msgs = rec.role_chats.messages(rc["id"])
    assert any(m["direction"] == "out" and "[Maket: vizitka.png] Ko'rib chiqing" in m["text"] for m in msgs)
    assert any(m["direction"] == "manager" and "mijoz fikrini kut" in m["text"] for m in msgs)   # agent biladi
    files = {f["name"]: f for f in rec.design_delivery.files(cid)["files"]}
    assert files["vizitka.png"]["sent_at"] and not files["vizitka.pdf"]["sent_at"]


def test_no_double_send_unless_again(rec):  # noqa: F811
    cid, _rc, _ = _design(rec)
    sent = _sender(rec)
    run(rec.design_delivery.send(cid, "vizitka.pdf", "", by="hr"))
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid, "vizitka.pdf", "", by="hr"))
    assert e.value.code == "already_sent" and len(sent) == 1
    run(rec.design_delivery.send(cid, "vizitka.pdf", "", by="hr", again=True))
    assert len(sent) == 2
    rec.db._x("INSERT INTO design_sends (call_id, file, chat_id, status, by, at) VALUES (?,?,?,?,?,?)",
              (cid, "vizitka.png", 1, "sending", "hr", "2026-12-18T00:00:00+00:00"))
    with pytest.raises(DeliveryError) as e:          # hozir yuborilayotgan fayl — «qayta» ham kutadi
        run(rec.design_delivery.send(cid, "vizitka.png", "", by="hr", again=True))
    assert e.value.code == "already_sent"


@pytest.mark.parametrize("outcome", [False, ConnectionError("uzildi")])
def test_failed_send_is_marked_and_can_retry(rec, outcome):  # noqa: F811
    cid, rc, _ = _design(rec)
    _sender(rec, ok=outcome)
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid, "vizitka.png", "", by="hr"))
    assert e.value.code == "send_failed"
    assert [h["status"] for h in rec.design_delivery.history()] == ["failed"]
    assert not any("[Maket:" in m["text"] for m in rec.role_chats.messages(rc["id"]))
    sent = _sender(rec)
    run(rec.design_delivery.send(cid, "vizitka.png", "", by="hr"))           # xatodan keyin oddiy qayta urinish
    assert len(sent) == 1


def test_send_limits_and_missing_channel(rec):  # noqa: F811
    cid, _rc, folder = _design(rec)
    _sender(rec)
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid, "vizitka.png", "x" * (MAX_CAPTION + 1), by="hr"))
    assert e.value.code == "caption_long"
    with open(folder / "katta.png", "wb") as f:
        f.truncate(20 * 1024 * 1024 + 1)
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid, "katta.png", "", by="hr"))
    assert e.value.code == "too_big"
    rec.role_file_senders.pop("telegram")
    assert not rec.design_delivery.files(cid)["to"]["can_send"]
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid, "vizitka.png", "", by="hr"))
    assert e.value.code == "no_file_channel"
    cid2, _, _ = _design(rec, chat=False)
    _sender(rec)
    assert rec.design_delivery.files(cid2)["to"] is None
    with pytest.raises(DeliveryError) as e:
        run(rec.design_delivery.send(cid2, "vizitka.png", "", by="hr"))
    assert e.value.code == "no_chat"


def test_other_connector_calls_are_not_designs(rec):  # noqa: F811
    _design(rec)
    other = rec.connectors.create(name="CRM", url="https://example.com/mcp", auth="none", template="custom")
    rid = rec.db._x("INSERT INTO connector_calls (connector_id, tool, args, role, chat_id, status, result, "
                    "requested_at) VALUES (?, 'design_create', '{}', ?, 1, 'done', 'Papka: /tmp', "
                    "'2026-12-18T00:00:00+00:00')", (other["id"], SLUG))
    with pytest.raises(DeliveryError) as e:          # kompyuter konnektoriga tegishli emas
        rec.design_delivery.files(rid)
    assert e.value.code == "not_design"
    with pytest.raises(DeliveryError) as e:
        rec.design_delivery.files(999999)
    assert e.value.code == "not_found"


# ================================================================== 3. kanallar
def test_hub_registers_role_file_sender(rec, monkeypatch):  # noqa: F811
    import httpx
    hub = ChannelHub(rec, transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    hub._register("whatsapp")
    hub._register("instagram")
    assert "whatsapp" in rec.role_file_senders and "instagram" not in rec.role_file_senders
    calls, held = [], []

    async def send_file(kind, ext, path, caption=""):
        calls.append((kind, ext, Path(path).name, caption))
        if ext == "blocked":
            raise Hold("window_closed")
        return "wamid.1"

    async def hold(kind, ext, err):
        held.append((kind, ext, err.code))
    monkeypatch.setattr(hub, "send_file", send_file)
    monkeypatch.setattr(hub, "_hold_role", hold)
    f = rec.role_file_senders["whatsapp"]
    assert run(f("998901", Path("a.png"), "Maket")) is True
    assert run(f("blocked", Path("a.png"), "")) is False and held == [("whatsapp", "blocked", "window_closed")]
    assert calls[0] == ("whatsapp", "998901", "a.png", "Maket")


def test_telegram_sends_image_as_photo_and_pdf_as_document(rec, tmp_path):  # noqa: F811
    from recruiter.telegram_agent import TelegramAgent
    seen = []

    class Ent:
        id = 5551234

    class Msg:
        chat_id, id = 5551234, 77

    class Act:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Client:
        async def get_entity(self, x):
            seen.append(("entity", x))
            return Ent()

        def action(self, ent, kind):
            seen.append(("action", kind))
            return Act()

        async def send_file(self, ent, path, caption=None, force_document=False):
            seen.append(("file", Path(path).name, caption, force_document))
            return Msg()

    ta = TelegramAgent.__new__(TelegramAgent)
    ta.client, ta._sending_until, ta._sent = Client(), {}, set()
    png, pdf = tmp_path / "m.png", tmp_path / "m.pdf"
    png.write_bytes(PNG)
    pdf.write_bytes(b"%PDF")
    assert run(ta.send_role_file("5551234", png, "Ko'ring")) is True
    assert run(ta.send_role_file("5551234", pdf, "")) is True
    assert seen == [("entity", 5551234), ("action", "photo"), ("file", "m.png", "Ko'ring", False),
                    ("entity", 5551234), ("action", "document"), ("file", "m.pdf", None, True)]
    assert (5551234, 77) in ta._sent and ta._sending_until[5551234] > 0     # o'z xabari AI'ni to'xtatmaydi


# ================================================================== 4. panel API
def _api(monkeypatch):
    client, rec, _seen = _setup(monkeypatch)  # noqa: F811
    cid, rc, folder = _design(rec)
    return client, rec, cid, rc, folder


def test_api_flow_admin(monkeypatch):
    client, rec, cid, rc, _folder = _api(monkeypatch)  # noqa: F811
    sent = _sender(rec)
    calls = client.get("/api/connector-calls").json()["calls"]
    assert next(c for c in calls if c["id"] == cid)["deliver"] is True
    d = client.get(f"/api/connector-calls/{cid}/design?lang=en").json()
    assert [f["name"] for f in d["files"]] == ["vizitka.pdf", "vizitka.png"] and d["to"]["name"] == "Aziz"
    img = client.get(f"/api/connector-calls/{cid}/design/file", params={"name": "vizitka.png"})
    assert img.status_code == 200 and img.content == PNG and img.headers["content-type"] == "image/png"
    assert img.headers["x-content-type-options"] == "nosniff" and img.headers["cache-control"] == "no-store"
    assert client.get(f"/api/connector-calls/{cid}/design/file", params={"name": "../x.png"}).status_code == 404
    r = client.post(f"/api/connector-calls/{cid}/design/send", json={"name": "vizitka.png", "caption": "Salom"})
    assert r.status_code == 200, r.text
    assert sent == [("5551234", "vizitka.png", "Salom")]
    r = client.post(f"/api/connector-calls/{cid}/design/send", json={"name": "vizitka.png"})
    assert r.status_code == 400 and r.json()["detail"] == "ds_already_sent"
    assert client.get("/api/connector-calls/99999/design").json()["detail"] == "ds_not_found"


def test_approve_response_opens_send_window(monkeypatch):
    client, rec, _seen = _setup(monkeypatch)  # noqa: F811
    cid, _rc, _ = _design(rec, approve=False)
    r = client.post(f"/api/connector-calls/{cid}/approve", json={}).json()
    assert r["status"] == "done" and r["deliver"] is True
    cid2, _, _ = _design(rec, approve=False, chat=False)
    assert client.post(f"/api/connector-calls/{cid2}/approve", json={}).json()["deliver"] is False


def test_api_admin_only(monkeypatch):
    client, rec, cid, _rc, _folder = _api(monkeypatch)  # noqa: F811
    sent = _sender(rec)
    ws = client.get("/api/me").json()["user"]["workspace"]
    assert client.post("/api/users", json={"name": "Xodim", "username": "xodim", "password": "parol123",
                                           "workspace": ws, "role": "hr"}).status_code == 200
    staff = TestClient(client.app)
    staff.post("/api/auth/login", json={"username": "xodim", "password": "parol123"})
    anon = TestClient(client.app)
    for cl, code in ((staff, 403), (anon, 401)):
        assert cl.get(f"/api/connector-calls/{cid}/design").status_code == code
        assert cl.get(f"/api/connector-calls/{cid}/design/file", params={"name": "vizitka.png"}).status_code == code
        assert cl.post(f"/api/connector-calls/{cid}/design/send", json={"name": "vizitka.png"}).status_code == code
    assert sent == []


# ================================================================== 5. panel (JS va tarjimalar)
CODES = ("not_found", "not_design", "not_done", "no_folder", "gone", "bad_file", "too_big", "caption_long",
         "no_chat", "no_file_channel", "already_sent", "send_failed")
KEYS = ("ds.title", "ds.open", "ds.open_full", "ds.to", "ds.send", "ds.again", "ds.again_q", "ds.sent_at",
        "ds.sent_ok", "ds.no_files", "ds.caption", "ds.hint")


def test_i18n_keys_in_every_language():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    for k in KEYS + tuple("err.ds_" + c for c in CODES):
        assert src.count(f'"{k}":') == 3, k


def test_panel_wiring():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "async function designSendModal(" in js
    assert "if (how === \"approve\" && r.deliver)" in js and "data-ds=" in js
    assert "/design/send" in js and "/design/file?name=${encodeURIComponent(" in js
    body = js.split("async function designSendModal(", 1)[1].split("\nfunction connRow(", 1)[0]
    assert "esc(f.name)" in body and "esc(who)" in body and "esc(resultText)" in body      # matnlar xavfsiz
    assert ".ds-prev" in (STATIC / "app.css").read_text(encoding="utf-8")


@pytest.mark.skipif(NODE is None, reason="node yo'q")
def test_i18n_loads_and_cyrillic_is_generated():
    out = subprocess.run([NODE, "-e", "const {I18N}=require(process.argv[1]);"
                          "console.log(I18N.uz_cyrl['ds.hint']);console.log(I18N.ru['err.ds_no_chat'])",
                          str(STATIC / "i18n.js")], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert re.search(r"[А-Яа-яЎўҚқҒғҲҳ]", out.splitlines()[0])
    assert "чата" in out.splitlines()[1]


def test_version_and_changelog():
    from recruiter import __version__
    assert tuple(map(int, __version__.split("."))) >= (3, 9, 1)
    log = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    assert log.index("## 3.9.1") < log.index("## 3.9.0")
