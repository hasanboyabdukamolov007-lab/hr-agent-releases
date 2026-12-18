"""3.7.1: dastur oynasida yuklab olish ishlaydi (pywebview sukut bo'yicha bekor qilardi), arxivni papkada ko'rsatish."""
import json
import re
import sys
from pathlib import Path

from recruiter import desktop, handover
from tests.test_v370 import panel  # noqa: F401  (fixture)

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"


class _FakeWebview:
    def __init__(self):
        from webview.util import ImmutableDict  # pywebview bor bo'lsa — haqiqiy turi bilan
        self.settings = ImmutableDict({"ALLOW_DOWNLOADS": False})


class _OldWebview:
    settings = None


def test_downloads_enabled_before_window(monkeypatch):
    try:
        wv = _FakeWebview()
    except Exception:  # noqa: BLE001  pywebview o'rnatilmagan — oddiy lug'at
        wv = type("W", (), {"settings": {"ALLOW_DOWNLOADS": False}})()
    desktop._allow_downloads(wv)
    assert wv.settings["ALLOW_DOWNLOADS"] is True
    desktop._allow_downloads(_OldWebview())          # eski pywebview'da yiqilmaydi
    src = Path(desktop.__file__).read_text(encoding="utf-8")
    assert src.index("_allow_downloads(webview)") < src.index("webview.create_window(")


def test_open_folder_endpoint(panel, monkeypatch):  # noqa: F811
    client, app, ws = panel
    d = handover.exports_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "malika-dastur.zip").write_bytes(b"PK")
    assert client.post("/api/handover/open/..%2Fapp.db").status_code in (404, 405)
    assert client.post("/api/handover/open/yoq-dastur.zip").status_code == 404
    calls = []
    import recruiter.web.handover_api as ha
    monkeypatch.setattr(ha.subprocess, "Popen", lambda args, **kw: calls.append(args))
    monkeypatch.setattr(ha.sys, "platform", "win32")
    r = client.post("/api/handover/open/malika-dastur.zip")
    assert r.status_code == 200 and r.json()["path"].endswith("malika-dastur.zip")
    assert calls and calls[0][0] == "explorer" and calls[0][1].startswith("/select,")
    monkeypatch.setattr(ha.sys, "platform", "linux")
    assert client.post("/api/handover/open/malika-dastur.zip").json()["detail"] == "not_windows"


def test_new_keys_in_all_languages():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    for k in ("ho.open", "ho.opened", "err.not_windows"):
        assert src.count(json.dumps(k) + ":") == 3, k
    assert "/api/handover/open/" in (STATIC / "app.js").read_text(encoding="utf-8")


def test_anketa_preview_opens_inside_app(panel):  # noqa: F811
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'href="/api/screening/anketa/preview" target="_blank"' not in js       # tashqi brauzerda «auth» xatosi
    assert 'class="pv-frame" src="/api/screening/anketa/preview"' in js
    client, app, ws = panel
    r = client.get("/api/screening/anketa/preview")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "x-frame-options" not in {k.lower() for k in r.headers}
    assert client.get("/api/screening/anketa/preview/data").status_code == 200
