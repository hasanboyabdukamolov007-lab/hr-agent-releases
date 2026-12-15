"""Panel API (AI va Telegramga chiqmaydi): o'rnatish, kirish, topshiriq, nomzod, tasdiqlash, sozlamalar, tarjimalar.

Ishga tushirish:  python -m pytest tests/test_panel.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HR_AGENT_AUTOSTART"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

STATIC = Path(__file__).resolve().parent.parent / "recruiter" / "web" / "static"


def fresh_client(template: str = "alcana") -> tuple[TestClient, object]:
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    r = client.post("/api/auth/register", json={"name": "Mahmudxon", "username": "admin", "password": "parol123",
                                                "company": "ALCANA", "template": template, "lang": "uz"})
    assert r.status_code == 200, r.text
    return client, app


def agent_of(client: TestClient, app) -> object:
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")                      # agentni yaratadi
    return app.state.runtime.agents[ws]


def test_setup_login_logout():
    client, _ = fresh_client()
    st = client.get("/api/auth/state").json()
    assert st["setup"] is False and st["user"]["username"] == "admin" and st["user"]["role"] == "admin"
    # ikkinchi marta o'rnatib bo'lmaydi
    assert client.post("/api/auth/register", json={"name": "X", "username": "xx", "password": "parol123",
                                                   "company": "Y"}).status_code == 403
    client.post("/api/auth/logout")
    assert client.get("/api/overview").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "xato-parol"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "parol123"}).status_code == 200
    assert client.get("/api/overview").status_code == 200


def test_alcana_template_vacancies():
    client, _ = fresh_client()
    vacs = {v["slug"]: v for v in client.get("/api/vacancies").json()["vacancies"]}
    assert set(vacs) == {"harf_yasovchi", "harf_ornatuvchi", "pechatnik", "dizayner", "sotuv_menejeri",
                         "nazoratchi", "buxgalter", "rekruter"}
    for v in vacs.values():
        assert v["criteria"] >= 5 and v["tests"] == 3 and v["must_have"]
    d = client.get("/api/vacancies/pechatnik").json()
    assert d["title"].startswith("Pechatnik")


def test_task_with_deadline_and_progress():
    client, app = fresh_client()
    soon = (date.today() + timedelta(days=10)).isoformat()
    assert client.post("/api/tasks", json={"vacancy": "yoq", "headcount": 1, "deadline": soon}).status_code == 400
    assert client.post("/api/tasks", json={"vacancy": "pechatnik", "headcount": 1, "deadline": "2020-01-01"}).json()["detail"] == "deadline_past"
    t = client.post("/api/tasks", json={"vacancy": "pechatnik", "headcount": 2, "deadline": soon, "priority": 1}).json()
    assert t["headcount"] == 2 and t["progress"]["shortlisted"] == 0
    rec = agent_of(client, app).rec
    c = rec.db.create_candidate("telegram", 501, full_name="Ali Valiyev", vacancy="pechatnik", stage="testing")
    rec.db.set_stage(c["id"], "shortlisted", "test")
    tasks = client.get("/api/tasks").json()
    assert tasks[0]["progress"]["shortlisted"] == 1
    r = client.patch(f"/api/tasks/{t['id']}", json={"status": "cancelled"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.get("/api/tasks").json() == []


def test_candidate_actions_and_files():
    client, app = fresh_client()
    rec = agent_of(client, app).rec
    c = rec.db.create_candidate("telegram", 777, full_name="Vali Aliyev", vacancy="dizayner", stage="screening")
    rec.db.add_message(c["id"], "candidate", "Assalomu alaykum, dizayner ishi bo'yicha")
    fdir = rec.settings.files_dir / str(c["id"])
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "cv.pdf").write_bytes(b"%PDF-1.4 test")
    fid = rec.db.add_file(c["id"], "resume", "cv.pdf", f"{c['id']}/cv.pdf", 13)
    assert client.get(f"/api/files/{fid + 1}").status_code == 404
    lst = client.get("/api/candidates").json()
    row = next(x for x in lst if x["id"] == c["id"])
    assert row["files"] == 1 and row["stage"] == "screening"
    d = client.get(f"/api/candidates/{c['id']}").json()
    assert d["messages"][0]["text"].startswith("Assalomu") and d["files"][0]["name"] == "cv.pdf"
    f = client.get(f"/api/files/{fid}")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")
    assert client.post(f"/api/candidates/{c['id']}/stage", json={"stage": "bogus"}).status_code == 400
    assert client.post(f"/api/candidates/{c['id']}/stage", json={"stage": "shortlisted"}).status_code == 200
    assert rec.db.get_candidate(c["id"])["stage"] == "shortlisted"
    assert client.post(f"/api/candidates/{c['id']}/pause", json={"value": True}).status_code == 200
    assert rec.db.get_candidate(c["id"])["ai_paused"]
    # Telegram ulanmagan: HR xabari yuborilmaydi va bu aniq aytiladi
    r = client.post(f"/api/candidates/{c['id']}/message", json={"text": "Salom"})
    assert r.status_code in (409, 502) and r.json()["detail"] in ("telegram_off", "send_failed")


def test_approval_queue_leads_and_posts():
    client, app = fresh_client()
    rec = agent_of(client, app).rec
    lead = rec.db.create_candidate("telegram", 901, full_name="Topilgan Nomzod", vacancy="pechatnik", stage="lead",
                                   source="kanal:@ish_toshkent", source_text="Pechatnik ish qidiryapman, 3 yil tajriba")
    p = rec.db.add_post("pechatnik", "Pechatnik kerak!", ["@ish_toshkent"])
    ap = client.get("/api/approvals").json()
    assert [x["id"] for x in ap["leads"]] == [lead["id"]] and ap["posts"][0]["id"] == p["id"]
    assert ap["can_post"] is False
    # e'lon faqat Telegram ulangan va tasdiqlangandan keyin chiqadi
    assert client.post(f"/api/posts/{p['id']}/publish").json()["detail"] == "telegram_off"
    assert client.post(f"/api/posts/{p['id']}", json={"text": "Tahrirlangan matn", "chats": ["@a", "@a", " @b "]}).json()["chats"] == ["@a", "@b"]
    assert client.post(f"/api/leads/{lead['id']}/approve").status_code == 200
    assert rec.db.get_candidate(lead["id"])["outreach_approved"]
    assert client.get("/api/approvals").json()["leads"] == []


def test_settings_validation_and_secrets_hidden():
    client, app = fresh_client()
    s = client.get("/api/settings").json()
    assert s["ai"]["has_key"] is False and s["is_admin"] and len(s["voice"]["voices"]) == 30
    assert client.post("/api/settings/ai", json={"api_key": "short"}).status_code == 400
    assert client.post("/api/settings/ai", json={"model": "gpt-4"}).status_code == 400
    key = "AIza" + "x" * 35
    assert client.post("/api/settings/ai", json={"api_key": key, "chat_model": "gemini-3.5-flash-lite"}).status_code == 200
    s = client.get("/api/settings").json()
    assert s["ai"]["has_key"] is True and key not in client.get("/api/settings").text     # kalit qaytarilmaydi
    assert client.post("/api/settings/voice", json={"replies": "always", "voice": "Bogus"}).status_code == 400
    assert client.post("/api/settings/voice", json={"replies": "always", "voice": "Sulafat"}).status_code == 200
    assert client.get("/api/settings").json()["voice"]["voice"] == "Sulafat"
    r = client.post("/api/settings/company", json={"name": "ALCANA", "work_start": "9", "work_end": "18:00"})
    assert r.status_code == 400
    assert client.post("/api/settings/company", json={"name": "ALCANA", "address": "Toshkent",
                                                      "work_start": "09:00", "work_end": "18:00"}).status_code == 200


def test_users_and_separate_agents():
    client, _ = fresh_client()
    r = client.post("/api/users", json={"name": "Boshqa HR", "username": "hr2", "password": "parol123", "workspace": ""})
    assert r.status_code == 200, r.text
    users = client.get("/api/users").json()
    ws = {u["username"]: u["workspace"] for u in users["users"]}
    assert ws["hr2"] and ws["hr2"] != ws["admin"]           # alohida agent: o'z Telegrami va bazasi
    other = TestClient(client.app)
    other.post("/api/auth/login", json={"username": "hr2", "password": "parol123"})
    assert other.get("/api/users").status_code == 403       # oddiy HR administrator emas
    assert other.get("/api/vacancies").json()["vacancies"] == []           # boshqa kompaniya vakansiyalarini ko'rmaydi
    me = client.get("/api/me").json()["user"]["id"]
    assert client.delete(f"/api/users/{me}").json()["detail"] == "self_delete"
    uid = next(u["id"] for u in users["users"] if u["username"] == "hr2")
    assert client.delete(f"/api/users/{uid}").status_code == 200
    assert other.get("/api/overview").status_code == 401


def test_static_panel_served():
    client, _ = fresh_client()
    page = client.get("/")
    assert page.status_code == 200 and "/static/app.js" in page.text and "/static/i18n.js" in page.text
    assert "cdn" not in page.text.lower()                    # oflayn ishlaydi
    for f in ("app.js", "app.css", "i18n.js", "icon.svg"):
        assert client.get(f"/static/{f}").status_code == 200



def test_translations_complete():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    used = set(re.findall(r'\bt\(\s*"([a-z_]+\.[a-z0-9_]+)"(?!\s*\+)', js))
    keys = {n: set(re.findall(r'"([a-z_]+\.[a-z0-9_]+)":', re.search(r"const " + n + r" = \{(.*?)\n\};", i18n, re.S).group(1)))
            for n in ("UZ", "RU", "EN")}
    assert used and used <= keys["UZ"], sorted(used - keys["UZ"])
    assert keys["UZ"] == keys["RU"] == keys["EN"]
    stages = {"lead", "new", "screening", "testing", "shortlisted", "reserve", "interview", "hired", "rejected",
              "declined", "unresponsive", "not_candidate"}
    assert {f"st.{s}" for s in stages} <= keys["UZ"]
    from recruiter.media import VOICES
    assert {f"vs.{style}" for _g, style in VOICES.values()} <= keys["UZ"]
    for code in set(re.findall(r'HTTPException\(\d+, "([a-z_]+)"\)', (STATIC.parent / "app.py").read_text(encoding="utf-8"))):
        assert f"err.{code}" in keys["UZ"], code


def test_candidate_list_tolerates_plain_profile_values():
    """Profil maydoni oddiy matn bo'lsa ham ro'yxat yiqilmasligi kerak (eski bazalar)."""
    client, app = fresh_client()
    rec = agent_of(client, app).rec
    rec.db.create_candidate("telegram", 901, full_name="Ali Valiyev", vacancy="dizayner", stage="new",
                            profile={"location": "Toshkent", "age": {"value": 27}})
    rows = client.get("/api/candidates").json()
    row = next(r for r in rows if r["name"] == "Ali Valiyev")
    assert row["location"] == "Toshkent" and row["age"] == 27
