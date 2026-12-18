"""3.8.3: berilgan (qulflangan) dasturda agentning roli paketdagidek qoladi — rol tanlash ham, rollar sahifasi ham yo'q."""
import os
import re
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recruiter import handover
from recruiter.billing import license as lic
from recruiter.billing import limits
from recruiter.store import GLOBAL

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"


@pytest.fixture()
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
    yield client, ws
    limits.invalidate()


def _lock(ws):
    from recruiter.settings import get_store
    get_store().set(GLOBAL, handover.LOCK_KEY, {"workspace": ws, "name": "Malika"})


def _current_role(client, ws):
    d = client.get("/api/agents").json()
    return next(a for a in d["agents"] if a["workspace"] == ws)["role"]


def test_agent_role_change_rejected_when_locked(panel):
    client, ws = panel
    _lock(ws)
    role = _current_role(client, ws)
    other = next(r["slug"] for r in client.get("/api/agents").json()["roles"] if r["slug"] != role)
    r = client.put(f"/api/agents/{ws}", json={"role": other})
    assert r.status_code == 403 and r.json()["detail"] == "locked"
    assert _current_role(client, ws) == role
    # o'sha rolni yuborish yoki rolsiz o'zgarish (ism, kayfiyat) ishlayveradi
    assert client.put(f"/api/agents/{ws}", json={"role": role, "name": "Malika"}).status_code == 200
    assert client.put(f"/api/agents/{ws}", json={"name": "Malika 2"}).status_code == 200
    assert _current_role(client, ws) == role


def test_agent_role_change_still_works_when_not_locked(panel):
    client, ws = panel
    role = _current_role(client, ws)
    other = next(r["slug"] for r in client.get("/api/agents").json()["roles"] if r["slug"] != role)
    assert client.put(f"/api/agents/{ws}", json={"role": other}).status_code == 200
    assert _current_role(client, ws) == other


def test_role_book_closed_when_locked(panel):
    client, ws = panel
    roles = client.get("/api/roles").json()
    slug = roles["roles"][0]["slug"] if isinstance(roles, dict) else roles[0]["slug"]
    _lock(ws)
    assert client.get("/api/roles").status_code == 200          # ko'rish mumkin
    calls = [
        ("post", "/api/roles", {"yaml": "slug: x"}),
        ("put", f"/api/roles/{slug}", {"yaml": "slug: x"}),
        ("delete", f"/api/roles/{slug}", None),
        ("post", f"/api/roles/{slug}/enabled", {"enabled": True}),
        ("post", f"/api/roles/{slug}/copy", None),
        ("post", "/api/roles-generate", {"text": "dizayner"}),
        ("post", "/api/roles-yaml", {"yaml": "slug: x"}),
        ("post", "/api/roles-routing", {"default": slug}),
        ("post", "/api/roles-test", {"text": "salom"}),
    ]
    for method, url, body in calls:
        r = client.request(method.upper(), url, json=body) if body is not None else client.request(method.upper(), url)
        assert r.status_code == 403 and r.json()["detail"] == "locked", (method, url, r.status_code, r.text)


def test_ui_hides_role_choice_when_locked():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '(id !== "roles" || !S.locked)' in js
    start = js.index("async function pageRoles()")
    assert "if (S.locked) return go(" in js[start:start + 200]
    assert "d.locked && !isNew" in js and 'id="ag-role-fixed"' in js
    assert '$("#ag-role", m)?.value' in js


def test_i18n_role_locked_in_all_languages():
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert i18n.count('"ag.role_locked":') == 3
    assert len(re.findall(r'"err\.locked":', i18n)) == 3
