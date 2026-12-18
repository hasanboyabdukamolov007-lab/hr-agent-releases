"""Kompaniya manzili ({address}), yangi kompaniya maydonlari va vakansiya tahriri (panel API).

Ishga tushirish:  python -m pytest tests/test_company_address.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from recruiter import address, prompts, reports  # noqa: E402
from recruiter.config import Link, load_config  # noqa: E402
from recruiter.db import DB  # noqa: E402

TPL = Path(__file__).resolve().parent.parent / "recruiter" / "templates" / "workspaces"
NEW = "Toshkent sh., Chilonzor tumani, Cho'pon-ota ko'chasi"
OLD = "Toshkent sh., Olmazor tumani, Oxunboboyev ko'chasi"


def fresh_client(template: str = "alcana") -> tuple[TestClient, object]:
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    r = client.post("/api/auth/register", json={"name": "Mahmudxon", "username": "admin", "password": "parol123",
                                                "company": "ALCANA", "template": template, "lang": "uz"})
    assert r.status_code == 200, r.text
    return client, app


def rec_of(client: TestClient, app):
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    return app.state.runtime.agents[ws].rec


def alcana(addr: str = NEW):
    cfg = load_config(TPL / "reklama-poligrafiya" / "config")
    cfg.company.address = addr
    return cfg


def stale_cfg():
    """Eski (bug paytidagi) holat: manzil yangilangan, lekin boshqa matnlarda Olmazor qolgan."""
    cfg = alcana()
    cfg.company.interview.place = OLD + " (ofis)"
    cfg.company.common_screening[1].ask = "Qaysi tumanda yashaysiz, ish joyimizga (Olmazor tumani) qatnash qulaymi?"
    cfg.vacancies["pechatnik"].location = "Toshkent sh., Olmazor tumani (sex)"
    return cfg


# ------------------------------------------------------------------ (a) render
def test_render_substitutes_and_falls_back():
    cfg = alcana()
    view = address.render(cfg)
    assert view.vacancies["pechatnik"].location == NEW + " (sex)"
    assert view.vacancies["nazoratchi"].location == NEW            # bo'sh -> manzil
    assert view.company.interview.place == NEW                     # bo'sh -> manzil
    assert NEW in view.company.common_screening[1].ask
    assert cfg.vacancies["pechatnik"].location == "{address} (sex)"  # asl sozlama o'zgarmaydi


def test_interviewer_prompt_uses_current_address():
    client, app = fresh_client()
    assert client.post("/api/settings/company", json={"address": NEW}).status_code == 200
    system = rec_of(client, app).interviewer.system
    assert NEW in system and "{address}" not in system and "Olmazor" not in system


# ------------------------------------------------------------------ (b) prompt faktlari
def test_prompt_contains_company_facts():
    cfg = alcana()
    cfg.company.links = [Link(title="IQ test", url="https://example.org/iq")]
    system = prompts.interviewer_system(address.render(cfg), {})
    assert "Tashqi va ichki reklama, poligrafiya" in system
    assert "Dushanba–Shanba, 09:00–18:00" in system
    assert "https://example.org/iq" in system
    assert f"Kompaniya manzili (JORIY): \"{NEW}\"" in system


# ------------------------------------------------------------------ (c) find/fix
def test_find_and_fix_stale():
    cfg = stale_cfg()
    items = address.find_stale(cfg)
    wheres = {i["where"] for i in items}
    assert {"company.interview.place", "company.common_screening[location].ask", "vacancy:pechatnik.location"} <= wheres
    fixed, n = address.fix_stale(cfg, [OLD])
    assert n >= 3 and address.find_stale(fixed, [OLD]) == []
    assert fixed.vacancies["pechatnik"].location == "{address} (sex)"


def test_templates_have_no_stale_addresses():
    for t in ("reklama-poligrafiya", "korporativ-sovgalar"):
        assert address.find_stale(load_config(TPL / t / "config")) == []


# ------------------------------------------------------------------ (d) panel: manzil o'zgarishi
def test_address_change_fixes_stale_mentions():
    client, app = fresh_client()
    rec = rec_of(client, app)
    stale = stale_cfg()
    stale.company.address = OLD
    from recruiter import configio
    configio.write_config(rec.settings.config_dir, rec.settings.history_dir, stale, {}, label="eski")
    rec.reload_config()
    r = client.post("/api/settings/company", json={"address": NEW})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and body["address_fixed"] > 0 and body["company"]["address"] == NEW
    chk = client.get("/api/settings/company/address-check").json()
    assert chk == {"items": [], "address": NEW}
    assert client.post("/api/settings/company/address-fix").json() == {"ok": True, "fixed": 0}


def test_address_fix_endpoint():
    client, app = fresh_client()
    rec = rec_of(client, app)
    from recruiter import configio
    configio.write_config(rec.settings.config_dir, rec.settings.history_dir, stale_cfg(), {}, label="x")
    rec.reload_config()
    assert len(client.get("/api/settings/company/address-check").json()["items"]) >= 3
    assert client.post("/api/settings/company/address-fix").json()["fixed"] >= 3
    assert client.get("/api/settings/company/address-check").json()["items"] == []


# ------------------------------------------------------------------ (e) kompaniya maydonlari
def test_company_fields_round_trip_and_validation():
    client, _ = fresh_client()
    full = {"name": "ALCANA", "industry": "Reklama", "about": "Haqida", "address": NEW, "contacts": "@hr",
            "office_hours": "Du–Ju, 09:00–18:00", "links": [{"title": "IQ", "url": "https://iq.example"},
                                                              {"title": "", "url": ""}],
            "agent_role": "HR yordamchisi", "greeting": "Salom", "tone": "Samimiy", "response_sla": "2 kun",
            "policies": ["Qoida 1", " ", "Qoida 2"], "notify_rejected": True,
            "working_hours": {"start": "08:30", "end": "19:00"}, "utc_offset_hours": 5,
            "interview": {"place": "", "slots": "Du 10:00", "what_to_bring": "Pasport", "contact_person": "Ali"},
            "common_must_have": [{"id": "", "text": "18 yoshdan katta", "ask": "Yoshingiz?"}, {"text": ""}],
            "common_screening": [{"id": "full_name", "ask": "Ismingiz"}, {"ask": "Qayerda yashaysiz?"}, {"ask": ""}]}
    r = client.post("/api/settings/company", json=full)
    assert r.status_code == 200, r.text
    c = client.get("/api/settings").json()["company"]
    for k in ("industry", "about", "address", "contacts", "office_hours", "agent_role", "greeting", "tone",
              "response_sla", "notify_rejected", "utc_offset_hours"):
        assert c[k] == full[k], k
    assert c["links"] == [{"title": "IQ", "url": "https://iq.example"}]
    assert c["policies"] == ["Qoida 1", "Qoida 2"]
    assert c["working_hours"] == {"start": "08:30", "end": "19:00"} and c["work_start"] == "08:30"
    assert c["interview"] == full["interview"]
    assert c["common_must_have"] == [{"id": "18_yoshdan_katta", "text": "18 yoshdan katta", "ask": "Yoshingiz?"}]
    assert [t["id"] for t in c["common_screening"]] == ["full_name", "qayerda_yashaysiz"]
    # yomon havola, takror id
    bad = client.post("/api/settings/company", json={"links": [{"title": "x", "url": "ftp://a"}]})
    assert bad.status_code == 400 and "https://" in bad.json()["detail"]
    dup = client.post("/api/settings/company", json={"common_screening": [{"id": "a", "ask": "1"}, {"id": "a", "ask": "2"}]})
    assert dup.status_code == 400
    # qisman: faqat ohang — qolganlari saqlanadi
    assert client.post("/api/settings/company", json={"tone": "Rasmiy"}).status_code == 200
    c2 = client.get("/api/settings").json()["company"]
    assert c2["tone"] == "Rasmiy" and c2["industry"] == "Reklama" and c2["links"] == c["links"]
    # eski panel kalitlari
    r = client.post("/api/settings/company", json={"name": "ALCANA", "work_start": "10:00", "work_end": "17:00",
                                                   "utc_offset": 3, "notify_rejected": False})
    assert r.status_code == 200
    c3 = client.get("/api/settings").json()["company"]
    assert c3["working_hours"] == {"start": "10:00", "end": "17:00"} and c3["utc_offset"] == 3
    assert c3["industry"] == "Reklama"
    assert client.post("/api/settings/company", json={"work_start": "9"}).status_code == 400


# ------------------------------------------------------------------ (f) vakansiya tahriri
def test_vacancy_update():
    client, _ = fresh_client()
    d = client.get("/api/vacancies/pechatnik").json()
    assert d["location"] == "{address} (sex)" and d["location_text"].endswith(" (sex)") and "{" not in d["location_text"]
    lst = {v["slug"]: v for v in client.get("/api/vacancies").json()["vacancies"]}
    assert lst["pechatnik"]["location_text"] == d["location_text"]
    r = client.post("/api/vacancies/pechatnik", json={"title": "Pechatnik (yangi)", "salary": {"min": 5000000},
                                                      "duties": ["a", "", "b"], "location": "{address} (ombor)",
                                                      "screening": [{"ask": "Qaysi printer?"}]})
    assert r.status_code == 200, r.text
    d2 = client.get("/api/vacancies/pechatnik").json()
    assert d2 == r.json()
    assert d2["title"] == "Pechatnik (yangi)" and d2["salary"]["min"] == 5000000
    assert d2["salary"]["currency"] == d["salary"]["currency"] and d2["duties"] == ["a", "b"]
    assert d2["criteria"] == d["criteria"] and d2["screening"] == [{"id": "qaysi_printer", "ask": "Qaysi printer?"}]
    assert d2["location_text"].endswith(" (ombor)")
    # bo'shatilgan maosh min tozalanadi (null eski qiymatni saqlab qolmasligi kerak)
    r = client.post("/api/vacancies/pechatnik", json={"salary": {"min": None}})
    assert r.status_code == 200 and r.json()["salary"]["min"] is None, r.text
    assert r.json()["salary"]["currency"] == d["salary"]["currency"]
    assert client.post("/api/vacancies/pechatnik", json={"criteria": []}).status_code == 400
    assert client.post("/api/vacancies/pechatnik", json={"thresholds": {"reserve": 90, "shortlist": 50}}).status_code == 400
    assert client.post("/api/vacancies/yoq", json={"title": "X"}).status_code == 404


# ------------------------------------------------------------------ (g) eski company.yaml
def test_old_company_yaml_without_new_fields_loads(tmp_path):
    import shutil
    dst = tmp_path / "config"
    shutil.copytree(TPL / "reklama-poligrafiya" / "config", dst)
    p = dst / "company.yaml"
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines()
             if not ln.startswith(("industry:", "office_hours:", "links:"))]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    c = load_config(dst).company
    assert c.industry == "" and c.office_hours == "" and c.links == []


# ------------------------------------------------------------------ (h) DOCX hisobot
def test_export_docx_has_no_placeholder(tmp_path):
    from docx import Document
    cfg = alcana()
    db = DB(tmp_path / "t.db")
    path = reports.export_docx(cfg, db, tmp_path, "pechatnik")
    doc = Document(str(path))
    text = "\n".join(p.text for p in doc.paragraphs)
    text += "\n".join(cell.text for t in doc.tables for row in t.rows for cell in row.cells)
    assert "{address}" not in text and NEW in text
