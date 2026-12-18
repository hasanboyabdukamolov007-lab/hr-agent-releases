"""3.9.2: prompt tugmasi kompyuterdagi AI ilovasini ochadi (Claude Desktop, ChatGPT ilovasi), bo'lmasa — brauzer.

Hech narsa o'zi yuborilmaydi: havola faqat yozish maydonini to'ldiradi, Enter — foydalanuvchida.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from recruiter import __version__, claude_bridge
from recruiter.skillpacks import handoff as ho
from recruiter.web import channels_api
from tests.test_panel_chat import _setup
from tests.test_v290 import api  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "recruiter" / "web" / "static"


@pytest.fixture()
def pc(monkeypatch):
    """Soxta Windows: qaysi ilova «o'rnatilgan», nima ochildi."""
    state = SimpleNamespace(installed={"claude": True, "codex": True}, started=[], browsed=[], fail_start=False)

    def start(url):
        if state.fail_start:
            raise OSError("ilova ochilmadi")
        state.started.append(url)

    monkeypatch.setattr(ho, "DETECT", lambda proto: state.installed.get(proto, False))
    monkeypatch.setattr(ho, "START", start)
    monkeypatch.setattr(ho, "BROWSER", lambda url: state.browsed.append(url) or True)
    return state


# ================================================================== havolalar
def test_app_links_prefill_and_never_send():
    c = ho.handoff("claude", "Dizayner uchun e'lon yoz & qisqa bo'lsin?")
    assert c["app"] == {"name": "Claude", "copy": False, "hint": "",
                        "url": "claude://claude.ai/new?q=Dizayner%20uchun%20e%27lon%20yoz%20%26%20qisqa%20bo%27lsin%3F"}
    g = ho.handoff("chatgpt", "Salom & xayr?")
    assert g["app"]["url"] == "codex://threads/new?prompt=Salom%20%26%20xayr%3F" and not g["app"]["copy"]
    # brauzer havolalari avvalgidek (orqaga moslik)
    assert g["url"] == "https://chatgpt.com/?q=Salom%20%26%20xayr%3F" and c["url"].startswith("https://claude.ai/new?q=")
    for h in (c, g):    # faqat maydonni to'ldiruvchi parametr: yuborish/submit yo'q
        q = h["app"]["url"].split("?", 1)[1]
        assert set(re.findall(r"(?:^|&)([a-z_]+)=", q)) <= {"q", "prompt"}
        assert "send" not in h["app"]["url"].lower() and "submit" not in h["app"]["url"].lower()


def test_gemini_has_no_link_prefill():
    gm = ho.handoff("gemini", "x")
    assert gm["app"] == {"name": "Gemini", "url": "", "copy": True, "hint": "alt_space"}
    assert gm["url"] == "https://gemini.google.com/app" and gm["copy"]
    assert ho.installed("gemini") is None


def test_long_prompt_opens_empty_app_chat_and_copies():
    mid = ho.handoff("claude", "a" * (ho.MAX_URL_PROMPT + 10))       # brauzerga uzun, ilovaga sig'adi
    assert mid["copy"] and mid["url"] == "https://claude.ai/new"
    assert mid["app"]["url"].startswith("claude://claude.ai/new?q=aaa") and not mid["app"]["copy"]
    long = ho.handoff("claude", "a" * (ho.MAX_APP_PROMPT + 1))
    assert long["app"] == {"name": "Claude", "url": "claude://claude.ai/new", "copy": True, "hint": ""}
    cyr = ho.handoff("chatgpt", "ж" * 6000)                       # kodlangan havola Windows chegarasidan uzun
    assert cyr["app"]["url"] == "codex://threads/new" and cyr["app"]["copy"]
    assert ho.handoff("claude", "")["app"]["copy"] is False


def test_targets_say_which_apps_take_prompt():
    t = {x["id"]: x for x in ho.targets()}
    assert t["claude"]["app_prefill"] and t["chatgpt"]["app_prefill"] and not t["gemini"]["app_prefill"]
    assert t["claude"]["prefill"] and not t["gemini"]["prefill"]


# ================================================================== kompyuterda ochish
def test_open_on_pc_prefers_installed_app(pc):
    assert ho.open_on_pc("claude", "Salom") == "app"
    assert pc.started == ["claude://claude.ai/new?q=Salom"] and pc.browsed == []
    assert ho.open_on_pc("chatgpt", "Salom") == "app" and pc.started[-1] == "codex://threads/new?prompt=Salom"


def test_open_on_pc_falls_back_to_browser(pc):
    pc.installed = {}
    assert ho.open_on_pc("claude", "Salom") == "browser"
    assert pc.started == [] and pc.browsed == ["https://claude.ai/new?q=Salom"]
    assert ho.open_on_pc("claude", "Salom", "app") is None and pc.browsed == ["https://claude.ai/new?q=Salom"]


def test_open_on_pc_app_error_goes_to_browser(pc):
    pc.fail_start = True
    assert ho.open_on_pc("chatgpt", "x") == "browser" and pc.browsed == ["https://chatgpt.com/?q=x"]
    assert ho.open_on_pc("chatgpt", "x", "app") is None


def test_open_on_pc_browser_only_and_gemini(pc):
    assert ho.open_on_pc("claude", "x", "browser") == "browser" and pc.started == []
    assert ho.open_on_pc("gemini", "uzun matn") == "browser" and pc.browsed[-1] == "https://gemini.google.com/app"


def test_only_own_official_links_can_be_opened():
    assert ho._allowed("claude://claude.ai/new?q=x") and ho._allowed("codex://threads/new")
    assert ho._allowed("https://chatgpt.com/?q=x") and ho._allowed("https://gemini.google.com/app")
    for bad in ("file:///C:/Windows/system32/cmd.exe", "claude://code/new?folder=C:/", "codex://settings",
                "https://evil.example/?q=claude://", "ms-settings:", "claude://claude.ai/newx", ""):
        assert not ho._allowed(bad), bad


def test_detect_is_unknown_off_windows(monkeypatch):
    monkeypatch.setattr(ho.sys, "platform", "linux")
    assert ho._detect("claude") is None


# ================================================================== qaysi kompyuter
def _req(ip="127.0.0.1", **headers):
    return SimpleNamespace(client=SimpleNamespace(host=ip) if ip else None, headers=headers)


def test_same_pc_only_for_loopback_without_tunnel():
    assert channels_api.same_pc(_req())
    assert channels_api.same_pc(_req("::1"))
    assert not channels_api.same_pc(_req(**{"cf-connecting-ip": "1.2.3.4"}))           # tunnel orqali
    assert not channels_api.same_pc(_req("127.0.0.1", host="abc.trycloudflare.com"))
    assert not channels_api.same_pc(_req("192.168.1.20"))
    assert not channels_api.same_pc(_req(None))


# ================================================================== API
def _chat_prompt(monkeypatch):
    client, rec, _ = _setup(monkeypatch)
    me = client.get("/api/me").json()["user"]
    row = claude_bridge.queue(rec.db).add("E'lon", "Dizayner uchun e'lon yoz", f"panel:{me['id']}")
    return client, rec, row["id"]


def test_api_remote_never_opens_anything(monkeypatch, pc):
    client, _, pid = _chat_prompt(monkeypatch)
    r = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "claude"}).json()
    assert r["local"] is False and r["installed"] is None and r["opened"] is None
    assert r["app"]["url"].startswith("claude://claude.ai/new?q=Dizayner")
    o = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "claude", "open": True})
    assert o.status_code == 403 and o.json() == {"detail": "not_local"}
    assert pc.started == [] and pc.browsed == []


def test_api_local_opens_app_on_this_pc(monkeypatch, pc):
    client, _, pid = _chat_prompt(monkeypatch)
    monkeypatch.setattr(channels_api, "same_pc", lambda request: True)
    r = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "claude"}).json()
    assert r["local"] is True and r["installed"] is True and r["opened"] is None and pc.started == []   # so'rash ochmaydi
    o = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "claude", "open": True, "where": "app"}).json()
    assert o["opened"] == "app" and pc.started == ["claude://claude.ai/new?q=Dizayner%20uchun%20e%27lon%20yoz"]
    pc.installed = {}
    n = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "chatgpt"}).json()
    assert n["installed"] is False
    b = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "chatgpt", "open": True,
                                                                "where": "browser"}).json()
    assert b["opened"] == "browser" and pc.browsed == ["https://chatgpt.com/?q=Dizayner%20uchun%20e%27lon%20yoz"]
    bad = client.post(f"/api/claude-prompts/{pid}/handoff", json={"target": "claude", "open": True, "where": "x"})
    assert bad.status_code == 400


def test_api_other_users_prompt_still_hidden(monkeypatch, pc):
    client, rec, _ = _chat_prompt(monkeypatch)
    monkeypatch.setattr(channels_api, "same_pc", lambda request: True)
    other = claude_bridge.queue(rec.db).add("Boshqa", "maxfiy", "panel:999")
    r = client.post(f"/api/claude-prompts/{other['id']}/handoff", json={"target": "claude", "open": True})
    assert r.status_code == 404 and pc.started == [] and pc.browsed == []


def test_api_skill_run_handoff_opens_chatgpt_app(api, monkeypatch, pc):  # noqa: F811
    client, _, _, _ = api
    ok = client.post("/api/skill-runs", json={"skill": "maket-olchami", "answers": {"product": "1"}}).json()
    rid = ok["run"]["id"]
    r = client.post(f"/api/skill-runs/{rid}/handoff", json={"target": "chatgpt"}).json()
    assert r["app"]["url"].startswith("codex://threads/new?prompt=") and r["local"] is False
    assert client.post(f"/api/skill-runs/{rid}/handoff", json={"target": "chatgpt", "open": True}).status_code == 403
    monkeypatch.setattr(channels_api, "same_pc", lambda request: True)
    o = client.post(f"/api/skill-runs/{rid}/handoff", json={"target": "chatgpt", "open": True}).json()
    assert o["opened"] == "app" and pc.started[-1].startswith("codex://threads/new?prompt=")


# ================================================================== panel
def _handoff_js() -> str:
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    a = js.index("async function copyPrompt(text)")
    return js[a:js.index("function skPromptBox(prompt)")]


def test_panel_copies_before_opening_and_never_presses_enter():
    js = _handoff_js()
    assert 'window.open("about:blank"' not in js                       # bo'sh brauzer oynasi oldindan ochilmaydi
    body = js[js.index("async function handoffOpen"):js.index("function hoSteps")]
    assert body.index("copyPrompt(r.prompt)") < body.index("open: true")   # nusxa — ilova fokusni olishidan oldin
    assert "handoffRemote(path, r)" in body and 'where: viaApp ? "app" : "browser"' in body
    for bad in ("KeyboardEvent", "dispatchEvent", ".submit(", "sendKeys", "Enter\""):
        assert bad not in js, bad
    assert "ho.never_sends" in js and "data-ho-browser" in js and "data-ho-app" in js


def test_panel_texts_in_three_languages():
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    keys = ("ho.app_opened", "ho.browser_opened", "ho.lead_prefilled", "ho.lead_copied", "ho.lead_hint", "ho.no_app",
            "ho.unknown_app", "ho.app_failed", "ho.hint_title", "ho.step_check", "ho.step_paste", "ho.step_enter",
            "ho.step_alt_space", "ho.open_browser", "ho.open_app", "ho.got_it", "ho.never_sends", "ho.remote_title",
            "ho.remote_hint", "ho.remote_hint_noapp", "ho.open_failed", "err.not_local")
    for k in keys:
        assert src.count(json.dumps(k) + ":") == 3, k
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for k in keys[:-1]:
        assert f'"{k}"' in js, k
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".ho-steps" in css and ".ho-modal" in css


def test_version_and_changelog():
    assert tuple(map(int, __version__.split("."))) >= (3, 9, 2)
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## 3.9.2" in log and "claude://" in log and "codex://" in log
