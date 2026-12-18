"""3.7.0: agentni alohida dastur qilib topshirish (paket + o'rnatuvchi) va «faqat shu agent» rejimi."""
import asyncio
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recruiter import handover
from recruiter.billing import limits
from recruiter.billing import license as lic
from recruiter.store import GLOBAL

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"


@pytest.fixture
def panel(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    r = client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                               "company": "Nur Print", "template": "gift-master"})
    assert r.status_code == 200, r.text
    ws = client.get("/api/me").json()["user"]["workspace"]
    yield client, app, ws
    limits.invalidate()


def _fresh(monkeypatch):
    """Yangi «kompyuter»: bo'sh ma'lumot papkasi, hali hech kim ro'yxatdan o'tmagan."""
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.settings import get_store
    return get_store()


def _package(app, ws, tmp: Path, *, data=False, keys=False) -> Path:
    from recruiter.settings import get_store
    store = get_store()
    rec = app.state.runtime.agents[ws].rec
    return handover.build_package(store, ws, tmp / f"agent{handover.EXT}", name="Malika", role_title="HR rekruter",
                                  db=rec.db, include_data=data, include_keys=keys)


# ---------------------------------------------------------------- paket: nima kiradi, nima kirmaydi
def test_package_never_carries_telegram_or_pause(panel, tmp_path):
    client, app, ws = panel
    from recruiter.settings import get_store
    st = get_store()
    st.set(ws, "tg_session", "SESSION-SECRET")
    st.set(ws, "tg_me", {"id": 1})
    st.set(ws, "ai_paused", True)
    st.set(ws, "openai_api_key", "sk-test-" + "a" * 30)
    st.set(ws, "tone", "rasmiy")
    pkg = _package(app, ws, tmp_path)
    with zipfile.ZipFile(pkg) as z:
        names = z.namelist()
        man = json.loads(z.read("manifest.json"))
        sett = json.loads(z.read("settings.json"))["ws"]
        raw = b"".join(z.read(n) for n in names if not n.endswith(".db"))
    assert man["kind"] == handover.KIND and man["format"] == handover.FORMAT
    assert "ws/config/company.yaml" in names
    assert not any(n.startswith("ws/data/") for n in names)                    # ma'lumot belgisiz kirmaydi
    assert "tg_session" not in sett and "tg_me" not in sett and "ai_paused" not in sett
    assert "openai_api_key" not in sett and b"SESSION-SECRET" not in raw       # kalitlar belgisiz kirmaydi
    assert sett.get("tone") == "rasmiy"

    (tmp_path / "k").mkdir()
    pkg2 = _package(app, ws, tmp_path / "k", keys=True, data=True)
    with zipfile.ZipFile(pkg2) as z:
        sett2 = json.loads(z.read("settings.json"))["ws"]
        names2 = z.namelist()
    assert sett2["openai_api_key"].startswith("sk-test-") and "tg_session" not in sett2
    assert "ws/data/recruiter.db" in names2


def test_global_ai_key_goes_with_keys_only(panel, tmp_path):
    client, app, ws = panel
    from recruiter.settings import get_store
    get_store().set(GLOBAL, "gemini_api_key", "AIza" + "b" * 35)
    assert "gemini_api_key" not in handover.settings_for(get_store(), ws, include_keys=False)
    assert handover.settings_for(get_store(), ws, include_keys=True)["gemini_api_key"].startswith("AIza")


# ---------------------------------------------------------------- yangi kompyuterda ochish
def test_roundtrip_locks_app_to_one_agent(panel, tmp_path, monkeypatch):
    client, app, ws = panel
    from recruiter.settings import get_store
    get_store().set(ws, "openai_api_key", "sk-test-" + "c" * 30)
    pkg = _package(app, ws, tmp_path, keys=True, data=True)

    st = _fresh(monkeypatch)
    lock = handover.import_package(st, pkg)
    assert lock["name"] == "Malika" and lock["data"] is True
    assert handover.locked(st)["workspace"] == lock["workspace"]
    assert st.get(lock["workspace"], "openai_api_key", inherit=False).startswith("sk-test-")   # qayta shifrlanadi
    with pytest.raises(handover.HandoverError):
        handover.import_package(st, pkg)                                       # ikkinchi marta — yo'q

    from recruiter.web.app import create_app
    app2 = create_app()
    c2 = TestClient(app2, base_url="https://panel.test")
    state = c2.get("/api/auth/state").json()
    assert state["locked"]["name"] == "Malika"
    # kompaniya nomi so'ralmaydi, hisob shu agentga bog'lanadi
    r = c2.post("/api/auth/register", json={"name": "Rahbar", "username": "boss", "password": "parol123"})
    assert r.status_code == 200, r.text
    assert c2.get("/api/me").json()["user"]["workspace"] == lock["workspace"]
    lst = c2.get("/api/agents").json()
    assert lst["max"] == 1 and lst["locked"] is True and len(lst["agents"]) == 1
    assert c2.post("/api/agents", json={"name": "Nova", "role": "dizayner-yordamchisi"}).status_code == 403
    assert c2.get(f"/api/agents/{lock['workspace']}/handover").status_code == 403   # qayta eksport yo'q
    limits.invalidate()


def test_apply_pending_from_installer_folder(panel, tmp_path, monkeypatch):
    client, app, ws = panel
    pkg = _package(app, ws, tmp_path)
    st = _fresh(monkeypatch)
    d = handover.import_dir()
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(pkg, d / "malika.hragent")
    (d / "buzuq.hragent").write_bytes(b"not a zip")
    os.utime(d / "buzuq.hragent", (1, 1))                                      # eskisi — keyin ko'riladi
    lock = handover.apply_pending(st)
    assert lock and lock["name"] == "Malika"
    assert not list(d.glob("*.hragent"))                                       # ishlanganlari chetga olinadi
    assert handover.apply_pending(st) is None                                  # ikkinchi marta hech narsa
    limits.invalidate()


def test_zip_slip_and_junk_rejected(tmp_path, monkeypatch):
    st = _fresh(monkeypatch)
    bad = tmp_path / "bad.hragent"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": handover.KIND, "format": 1, "name": "X", "workspace": "x"}))
        z.writestr("settings.json", json.dumps({"ws": {}}))
        z.writestr("ws/config/company.yaml", "company: {}\n")
        z.writestr("ws/../../evil.txt", "pwn")
    with pytest.raises(handover.HandoverError) as e:
        handover.import_package(st, bad)
    assert str(e.value) == "bad_package" or e.value.args[0] == "bad_package"
    assert not handover.locked(st)
    junk = tmp_path / "junk.hragent"
    junk.write_bytes(b"hello")
    with pytest.raises(handover.HandoverError):
        handover.import_package(st, junk)
    newer = tmp_path / "newer.hragent"
    with zipfile.ZipFile(newer, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": handover.KIND, "format": 99}))
    with pytest.raises(handover.HandoverError) as e:
        handover.import_package(st, newer)
    assert "newer_package" in str(e.value.args)
    limits.invalidate()


# ---------------------------------------------------------------- panel API
def test_handover_api_builds_bundle(panel, monkeypatch, tmp_path):
    client, app, ws = panel
    r = client.get(f"/api/agents/{ws}/handover")
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["name"] and isinstance(info["missing"], list) and isinstance(info["warn"], list)

    fake = tmp_path / "HR-Agent-Setup-9.9.9.exe"
    fake.write_bytes(b"MZ" + b"0" * 4096)

    async def _inst(version, transport=None):
        return fake
    monkeypatch.setattr(handover, "installer", _inst)
    r = client.post(f"/api/agents/{ws}/handover", json={"data": False, "keys": False})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["setup"] is True and re.fullmatch(r"[a-z0-9-]+-dastur\.zip", out["file"])
    g = client.get(f"/api/handover/file/{out['file']}")
    assert g.status_code == 200
    zp = tmp_path / "got.zip"
    zp.write_bytes(g.content)
    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
    assert any(n.endswith(".exe") for n in names) and any(n.endswith(handover.EXT) for n in names)
    assert any(n.endswith(".txt") for n in names)

    async def _none(version, transport=None):
        return None
    monkeypatch.setattr(handover, "installer", _none)
    out2 = client.post(f"/api/agents/{ws}/handover", json={}).json()
    assert out2["setup"] is False
    assert client.get("/api/handover/file/..%2Fapp.db").status_code in (400, 404)
    assert client.get("/api/handover/file/x.zip").status_code == 404
    assert client.get("/api/agents/yoq-agent/handover").status_code == 404


def test_import_upload_only_on_fresh_app(panel, tmp_path):
    client, app, ws = panel
    pkg = _package(app, ws, tmp_path)
    r = client.post("/api/auth/import", content=pkg.read_bytes(), headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 403 and r.json()["detail"] in ("already_setup", "has_users")


def test_import_upload_on_fresh_app(panel, tmp_path, monkeypatch):
    client, app, ws = panel
    pkg = _package(app, ws, tmp_path)
    _fresh(monkeypatch)
    from recruiter.web.app import create_app
    c2 = TestClient(create_app(), base_url="https://panel.test")
    assert c2.get("/api/auth/state").json()["locked"] is None
    bad = c2.post("/api/auth/import", content=b"nope", headers={"Content-Type": "application/octet-stream"})
    assert bad.status_code == 400 and bad.json()["detail"] == "bad_package"
    r = c2.post("/api/auth/import", content=pkg.read_bytes(), headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    assert r.json()["locked"]["name"] == "Malika"
    assert c2.get("/api/auth/state").json()["locked"]["name"] == "Malika"
    limits.invalidate()


def test_register_needs_company_when_not_locked(tmp_path, monkeypatch):
    _fresh(monkeypatch)
    from recruiter.web.app import create_app
    c = TestClient(create_app(), base_url="https://panel.test")
    r = c.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123"})
    assert r.status_code == 400 and r.json()["detail"] == "company_required"
    limits.invalidate()


# ---------------------------------------------------------------- desktop, o'rnatuvchi, panel matnlari
def test_desktop_title_follows_lock(tmp_path, monkeypatch):
    st = _fresh(monkeypatch)
    from recruiter import desktop
    assert desktop.title() == desktop.TITLE
    cfg = Path(os.environ["HR_AGENT_DATA"]) / "workspaces" / "malika" / "config"
    cfg.mkdir(parents=True)
    (cfg / "company.yaml").write_text("company: {}\n", encoding="utf-8")
    st.set(GLOBAL, handover.LOCK_KEY, {"workspace": "malika", "name": "Malika"})
    assert desktop.title() == "Malika — HR-Agent"
    limits.invalidate()


def test_installer_picks_up_package():
    iss = (ROOT / "packaging" / "hr_agent.iss").read_text(encoding="utf-8")
    assert re.search(r'Source: "\{src\}\\\*\.hragent".*DestDir: "\{localappdata\}\\HR-Agent\{code:InstSuffix\}\\import".*external', iss)


def test_new_keys_in_all_languages():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    keys = set(re.findall(r't\("((?:ho|auth)\.[a-z_]*[a-z])"', js))
    keys |= {"ho.w_" + w for w in ("telegram", "no_vacancies", "paused", "public_again")}
    keys |= {"err." + e for e in ("locked", "bad_package", "newer_package", "too_big", "has_users",
                                   "handover_busy", "company_required")}
    for k in sorted(keys):
        assert src.count(json.dumps(k) + ":") == 3, k
