"""3.10.0: universal agent paneli — agentlar bitta kompaniyaga bog'lanmaydi, har agentning paneli o'z roliga mos,
Tabrikchi kompaniya/reklama haqida gapirmaydi, bir kompyuterda bir nechta alohida o'rnatilgan dastur."""
import os
import re
import tempfile
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from recruiter import instance
from recruiter.billing import license as lic
from recruiter.billing import limits

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"
TPL = ROOT / "recruiter" / "templates" / "workspaces"


# --------------------------------------------------------------------------------------- nusxa (instance)
def test_instance_clean_matches_installer_rule():
    assert instance.clean("Malika HR") == "malika-hr"
    assert instance.clean("  --Tabrikchi_2!! ") == "tabrikchi-2"
    assert instance.clean("") == "" and instance.clean(None) == ""
    assert instance.clean("a" * 50) == "a" * 30
    assert instance.clean("x" * 29 + "-yz") == "x" * 29       # kesilgandan keyin oxiridagi '-' olib tashlanadi


def test_instance_read_id(tmp_path):
    assert instance.read_id(tmp_path, env={}) == ""
    (tmp_path / instance.FILE_NAME).write_text("\ufeffMalika HR\r\n", encoding="utf-8")
    assert instance.read_id(tmp_path, env={}) == "malika-hr"
    assert instance.read_id(tmp_path, env={instance.ENV: "Boshqa"}) == "boshqa"   # muhit o'zgaruvchisi ustun


def test_instance_names_and_port():
    assert instance.app_name("") == "HR-Agent" and instance.suffix("") == ""
    assert instance.app_name("malika") == "HR-Agent-malika"
    assert instance.default_port(8765, "") == 8765
    a, b = instance.default_port(8765, "malika"), instance.default_port(8765, "tabrik")
    assert a != 8765 and b != 8765 and a != b
    assert a == instance.default_port(8765, "malika")          # barqaror
    assert 8766 <= a <= 8765 + 400


@pytest.fixture()
def inst(monkeypatch):
    def use(iid):
        monkeypatch.setenv(instance.ENV, iid)
        instance.instance_id.cache_clear()
    yield use
    monkeypatch.delenv(instance.ENV, raising=False)
    instance.instance_id.cache_clear()


def test_default_install_names_unchanged(inst):
    from recruiter import always_on, settings
    from recruiter.__main__ import mutex_name
    inst("")
    assert mutex_name() == "HR-Agent-App-Running"
    assert settings._default_data_root().name.lower() == "hr-agent"
    assert always_on.RUN_VALUE == "HR-Agent"


def test_instance_gets_own_mutex_and_data_dir(inst):
    from recruiter import settings
    from recruiter.__main__ import mutex_name
    inst("malika")
    assert mutex_name() == "HR-Agent-App-Running-malika"
    assert settings._default_data_root().name.lower() == "hr-agent-malika"


def test_updater_keeps_instance(tmp_path, monkeypatch, inst):
    from recruiter import updater
    monkeypatch.setenv("HR_AGENT_DATA", str(tmp_path))
    monkeypatch.setattr(updater, "can_apply", lambda: True)
    exe = tmp_path / "updates" / "HR-Agent-Setup-9.9.9.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    calls = []
    inst("")
    updater.apply(exe, None, popen=lambda a, **kw: calls.append(a), exit_after=None)
    assert not any(a.startswith("/INSTANCE") for a in calls[0])
    inst("malika")
    updater.apply(exe, None, popen=lambda a, **kw: calls.append(a), exit_after=None)
    assert "/INSTANCE=malika" in calls[1]


def test_desktop_does_not_take_other_instance_port(monkeypatch, inst):
    import io
    import json

    from recruiter import desktop

    class _R(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    body = {"setup": False, "instance": ""}
    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda *a, **kw: _R(json.dumps(body).encode()))
    inst("")
    assert desktop._is_ours(8765) is True
    inst("malika")
    assert desktop._is_ours(8765) is False                   # shu portda oddiy o'rnatish ishlayapti
    body["instance"] = "malika"
    assert desktop._is_ours(8765) is True


def test_installer_is_per_instance():
    iss = (ROOT / "packaging" / "hr_agent.iss").read_text(encoding="utf-8-sig")
    assert re.search(r"AppId=\{\{6B1F3C2E-5A7D-4C1B-9E2A-3D8F0A9C7B41\}\{code:InstSuffix\}", iss)
    assert "UsePreviousLanguage=no" in iss                     # AppId kodli bo'lsa Inno majburiy talab qiladi
    assert "DefaultDirName={localappdata}\\Programs\\{#AppName}{code:InstSuffix}" in iss
    assert 'ValueName: "HR-Agent{code:InstSuffix}"' in iss
    assert "{param:INSTANCE|}" in iss and "{src}\\*.hragent" in iss
    assert "instance.txt" in iss
    assert "CheckForMutexes(AppMutex())" in iss and "CheckForMutexes('{#AppRunningMutex}')" not in iss
    assert "$_.Path -eq" in iss                                # faqat o'z papkasidagi jarayon yopiladi


# --------------------------------------------------------------------------------------- panel
@pytest.fixture()
def panel(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: [])
    limits.invalidate()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    r = client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                               "company": "Nur Print", "template": "reklama-poligrafiya"})
    assert r.status_code == 200, r.text
    ws = client.get("/api/me").json()["user"]["workspace"]
    yield client, ws
    limits.invalidate()


def test_auth_state_reports_instance(panel):
    client, _ = panel
    assert client.get("/api/auth/state").json()["instance"] == instance.instance_id()


def test_new_agent_starts_with_own_profile(panel):
    client, ws = panel
    from recruiter.settings import get_store, workspaces_dir
    get_store().set(ws, "brand", {"name": "Nur Print panel"})
    r = client.post("/api/agents", json={"name": "Tabrikchi", "role": "tabrikchi", "company": "Shaxsiy"})
    assert r.status_code == 200, r.text
    new = r.json()["active"]
    cfg = workspaces_dir() / new / "config"
    company = yaml.safe_load((cfg / "company.yaml").read_text(encoding="utf-8"))
    home = yaml.safe_load((workspaces_dir() / ws / "config" / "company.yaml").read_text(encoding="utf-8"))
    assert company["name"] == "Shaxsiy" and not (company.get("about") or "").strip()
    assert company["utc_offset_hours"] == home["utc_offset_hours"]          # vaqt mintaqasi olinadi
    assert not list((cfg / "vacancies").glob("*.yaml"))                     # HR vakansiyalari ko'chmaydi
    assert not [p for p in (cfg / "knowledge").glob("*.md") if not p.name.startswith("_")]
    assert get_store().get(new, "brand", None, inherit=False) in (None, {})  # panel nomi/logosi ko'chmaydi


def test_new_agent_can_copy_profile(panel):
    client, ws = panel
    from recruiter.settings import workspaces_dir
    r = client.post("/api/agents", json={"name": "Sotuvchi", "role": "tabrikchi", "copy_profile": True})
    assert r.status_code == 200, r.text
    new = r.json()["active"]
    company = yaml.safe_load((workspaces_dir() / new / "config" / "company.yaml").read_text(encoding="utf-8"))
    home = yaml.safe_load((workspaces_dir() / ws / "config" / "company.yaml").read_text(encoding="utf-8"))
    assert company["name"] == home["name"]
    assert list((workspaces_dir() / new / "config" / "vacancies").glob("*.yaml"))


def test_features_follow_agent_roles(panel):
    client, ws = panel
    f = client.get("/api/me").json()["features"]
    assert f["hr"] is True and f["greet"] is False
    r = client.post("/api/agents", json={"name": "Tabrikchi", "role": "tabrikchi"})
    assert r.status_code == 200, r.text
    f = client.get("/api/me").json()["features"]                            # yangi agent faol
    assert f["hr"] is False and f["greet"] is True and f["roles"] == ["tabrikchi"]


# --------------------------------------------------------------------------------------- Tabrikchi matni
class _Rec:
    def __init__(self, cfg):
        self.view = self.cfg = cfg
        self.skillpacks = None


def _cfg():
    from recruiter.config import load_config
    cfg = load_config(TPL / "reklama-poligrafiya" / "config")
    cfg.company.about = "Hamkorimiz Turon bank, bosma xizmatlari."
    return cfg


def test_greeter_prompt_has_no_company_knowledge(monkeypatch):
    from recruiter import agent, prompts
    from recruiter.roles import builtin
    cfg = _cfg()
    monkeypatch.setattr(prompts, "knowledge_block", lambda c: "\n# Bilimlar\nTuron bank kartasi bo'yicha aksiya")
    roles = builtin()
    greet = roles["tabrikchi"]
    hr_like = next(r for r in roles.values() if r.slug != "tabrikchi")
    txt = agent.role_system(_Rec(cfg), greet)
    assert "Turon" not in txt and cfg.company.name not in txt
    assert agent.PERSONAL_RULE in txt and "banklar" in txt
    other = agent.role_system(_Rec(cfg), hr_like)
    assert "Turon" in other                                                  # boshqa rollar bilimlardan foydalanadi


def test_owner_chat_greeting_rule():
    from recruiter import core
    assert "reklama" in core.GREET_OWNER_RULE and "bank" in core.GREET_OWNER_RULE


# --------------------------------------------------------------------------------------- universal
def test_templates_are_neutral():
    from recruiter.settings import list_templates, resolve_template
    names = list_templates()
    assert "reklama-poligrafiya" in names and "korporativ-sovgalar" in names
    assert "alcana" not in names and "gift-master" not in names
    assert resolve_template("alcana") == "reklama-poligrafiya"               # eski havolalar ishlayveradi
    assert resolve_template("gift-master") == "korporativ-sovgalar"
    assert resolve_template("yoq") is None
    for name in names:
        for p in (TPL / name).rglob("*"):
            if p.is_file() and p.suffix in (".yaml", ".md", ".txt"):
                text = p.read_text(encoding="utf-8").lower()
                for word in ("alcana", "gift master", "oxunboboyev", "olmazor"):
                    assert word not in text, (p, word)


def test_code_has_no_hardcoded_company():
    for p in (ROOT / "recruiter").rglob("*"):
        if p.is_file() and p.suffix in (".py", ".js", ".html", ".css"):
            assert "alcana" not in p.read_text(encoding="utf-8", errors="ignore").lower().replace(
                '"alcana": "reklama-poligrafiya"', ""), p


def test_panel_hides_other_roles_pages():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "const pageOn = " in js and "async function refreshNav(" in js
    assert re.search(r"candidates:\s*hrOn", js) and re.search(r"greet:\s*greetOn", js)
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    for key in ("ag.f_company", "ag.f_company_ph", "ag.f_company_hint", "ag.f_copy"):
        assert src.count(f'"{key}"') >= 3, key                                 # uz, ru, en
