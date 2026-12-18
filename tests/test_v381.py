"""3.8.1: panel nomi va kompaniya logosi."""
import base64
import os
import re
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recruiter import branding
from recruiter.billing import limits
from recruiter.billing import license as lic

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 64).decode()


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
    yield client, app
    limits.invalidate()


def test_logo_validation():
    assert branding.check_logo("") == ""
    assert branding.check_logo(PNG) == PNG
    for bad in ("data:image/svg+xml;base64,PHN2Zz4=", "https://x/y.png", "data:image/png;base64,QUJD",
                "data:image/webp;base64," + base64.b64encode(b"RIFF0000JUNK").decode()):
        with pytest.raises(branding.BrandError):
            branding.check_logo(bad)
    big = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * (branding.MAX_LOGO + 1)).decode()
    with pytest.raises(branding.BrandError, match="brand_logo_big"):
        branding.check_logo(big)
    assert branding.clean_name("  <b>Nur\nPrint</b>  ") == "bNur Print/b"


def test_brand_saved_and_shown(panel):
    client, app = panel
    assert client.get("/api/me").json()["brand"] == {"name": "", "logo": ""}
    r = client.post("/api/brand", json={"name": "Nur Print HR", "logo": PNG, "keep_logo": False})
    assert r.status_code == 200, r.text
    assert client.get("/api/me").json()["brand"] == {"name": "Nur Print HR", "logo": PNG}
    r = client.post("/api/brand", json={"name": "Nur HR", "keep_logo": True})        # logo o'zgarmaydi
    assert r.json() == {"name": "Nur HR", "logo": PNG}
    assert client.post("/api/brand", json={"name": "x", "logo": "data:image/svg+xml;base64,PHN2Zz4=",
                                           "keep_logo": False}).json()["detail"] == "brand_bad_logo"
    client.post("/api/auth/logout", json={})
    st = client.get("/api/auth/state").json()                                        # kirish oynasi ham
    assert st["user"] is None and st["brand"]["name"] == "Nur HR"
    from recruiter import desktop
    assert desktop.title() == "Nur HR"
    assert client.post("/api/brand", json={"name": "y"}).status_code == 401


def test_i18n_brand_keys():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    keys = set(re.findall(r't\("(br\.[a-z_]*[a-z])"', js)) | {"err.brand_bad_logo", "err.brand_logo_big"}
    assert len(keys) >= 9
    for k in keys:
        assert i18n.count(f'"{k}":') == 3, k
