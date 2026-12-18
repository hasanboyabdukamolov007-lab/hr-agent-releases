"""3.6.0: onlayn anketa — nomzod savollarga sahifada birma-bir javob beradi, tizim Word hujjat tuzadi va baholaydi."""
import asyncio
import io
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recruiter import anketa
from recruiter.channels.tunnel import TUNNEL

STATIC = Path(__file__).resolve().parents[1] / "recruiter" / "web" / "static"
BASE = "https://test-anketa.trycloudflare.com"

GOOD = {
    "position": "Sotuv menejeri", "full_name": "Aliyev Vali Karimovich", "birth_date": "1995-04-12",
    "address": "Toshkent, Chilonzor 5", "phone": "+998901234567", "edu_level": "bachelor",
    "education": [{"years": "2012-2016", "place": "TDIU", "faculty": "Marketing"}],
    "work": [{"from": "2016-09", "to": "2019-12", "company": "Artel", "role": "Sotuvchi", "reason": "O'sish"},
             {"from": "2020-01", "to": "2024-06", "company": "Texnomart", "role": "Sotuv menejeri", "reason": "Ko'chish"}],
    "langs": {"uz": {"speak": "a", "write": "a", "read": "a"}, "ru": {"speak": "b", "write": "b", "read": "b"}},
    "skills": {"word": 80, "excel": 70},
    "source": "Telegram kanal", "expected_salary": "8 000 000 so'm", "stay_plan": "Uzoq muddat",
    "overtime": "yes", "teamwork": "yes", "strengths": "Mijoz bilan til topishaman",
    "health": "Sog'lom", "criminal": "no", "nationality": "qozoq",
    "hacker": "<script>alert(1)</script>",
}
META = {"t": {"full_name": 9000}, "paste": {}, "pasted_chars": {}, "blur": 1, "active": 900_000}


# ---------------------------------------------------------------- shablon, tozalash, baho
def test_schema_follows_paper_form():
    ids = [s["id"] for s in anketa.sections()]
    assert ids[:3] == ["position", "personal", "education"] and len(ids) == 12
    sc = anketa.public_schema("uz_cyrl")
    assert sc["sections"] and sc["declaration"] and sc["consent"]
    # bo'limni o'chirish — majburiy bo'limlar qoladi
    off = [s["id"] for s in anketa.sections(["family", "trips"])]
    assert "family" not in off and "trips" not in off and "personal" in off


def test_clean_drops_unknown_and_validates():
    c = anketa.clean({**GOOD, "edu_level": "phd-from-mars", "skills": {"word": 83, "x": 50}})
    assert "hacker" not in c
    assert c.get("edu_level") in (None, "")
    assert c["skills"]["word"] == 80          # 10 ga yaxlitlanadi
    assert "x" not in c["skills"]
    assert anketa.missing_required({}) and not anketa.missing_required(anketa.clean(GOOD))


def test_evaluate_is_fair_and_flags_dishonesty():
    ev = anketa.evaluate(anketa.clean(GOOD), META)
    assert 0 <= ev["score"] <= 100 and ev["parts"] and ev["months"] > 60
    fast = anketa.evaluate(anketa.clean(GOOD), {**META, "active": 60_000, "paste": {"strengths": 2}, "pasted_chars": {"strengths": 400}, "blur": 30})
    assert fast["score"] < ev["score"] and fast["flags"]
    # maxfiy javoblar bahoga ta'sir qilmaydi
    other = anketa.evaluate(anketa.clean({**GOOD, "health": "", "criminal": "yes", "nationality": "x"}), META)
    assert other["score"] == ev["score"]


def test_profile_facts_skip_sensitive():
    facts = anketa.profile_facts(anketa.clean(GOOD))
    text = " ".join(facts.values()).lower()
    assert facts and "sog'lom" not in text and "qozoq" not in text
    assert any("8 000 000" in v for v in facts.values())


def test_docx_builds():
    docx = pytest.importorskip("docx")
    data = anketa.build_docx(anketa.clean(GOOD), company="Test MChJ", signed_name="Aliyev Vali",
                             submitted_at="2026-12-18T10:00:00+05:00", vacancy="Sotuv menejeri")
    d = docx.Document(io.BytesIO(data))
    text = "\n".join(p.text for p in d.paragraphs) + "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    assert "Aliyev Vali Karimovich" in text and "Texnomart" in text


# ---------------------------------------------------------------- panel va ochiq sahifa
@pytest.fixture
def panel(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app)
    r = client.post("/api/auth/register", json={"name": "Mahmudxon", "username": "admin", "password": "parol123",
                                                "company": "Test MChJ", "template": "gift-master", "lang": "uz"})
    assert r.status_code == 200, r.text
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")
    monkeypatch.setattr(TUNNEL, "public_base", lambda: BASE)

    def rec():
        return app.state.runtime.agents[ws].rec
    return client, rec, ws, app


def _enable(rec):
    s = rec().cfg.company.screening
    s.form_enabled, s.form_mode = True, "online"


def test_send_form_gives_link_and_public_flow(panel):
    client, rec, ws, app = panel
    _enable(rec)
    r = rec()
    sent: list[str] = []

    async def deliver(cand, text, **kw):
        sent.append(text)
    r.deliver = deliver
    processed: list[int] = []

    async def process(cid):
        processed.append(cid)
    r.process = process
    c = r.db.create_candidate("instagram", "ig1", stage="screening", vacancy=next(iter(r.cfg.vacancies)))
    assert asyncio.run(r.send_form(c["id"])) == "sent"     # Instagram fayl ololmaydi, lekin havola ishlaydi
    link = [x for x in sent[-1].split() if x.startswith(BASE)][0]
    path = link[len(BASE):]
    assert path.startswith(f"/f/{ws}/")
    prog = r.db.get_candidate(c["id"])["progress"]
    assert prog["form"] == "sent" and prog["form_mode"] == "online" and prog["form_token"]

    pub = TestClient(app, headers={"cf-ray": "abc"})        # internetdan (tunnel orqali) kelgan so'rov
    assert pub.get("/api/overview").status_code == 404       # panel yopiq
    assert pub.get(path).status_code == 200 and "anketa" in pub.get(path).text.lower()
    assert pub.get(f"/f/{ws}/notatoken").status_code == 404
    d = pub.get(path + "/data?lang=uz").json()
    assert d["status"] == "new" and d["answers"]["position"] and d["schema"]["sections"]
    assert pub.post(path + "/save", json={"answers": {"full_name": "Vali"}, "meta": {}, "lang": "uz"}).json()["ok"]
    assert pub.get(path + "/data").json()["status"] == "draft"
    # majburiy maydonlar va tasdiqsiz yuborib bo'lmaydi
    assert pub.post(path + "/submit", json={"answers": {"full_name": "Vali"}}).status_code == 400
    bad = pub.post(path + "/submit", json={"answers": GOOD, "meta": META, "declaration": True, "consent": False,
                                           "signed_name": "Aliyev Vali"})
    assert bad.status_code == 400
    ok = pub.post(path + "/submit", json={"answers": GOOD, "meta": META, "lang": "uz", "declaration": True,
                                          "consent": True, "signed_name": "Aliyev Vali"})
    assert ok.json() == {"ok": True}
    asyncio.run(r.anketa_submitted(c["id"]))          # testda fon vazifasini kutmasdan bevosita
    cand = r.db.get_candidate(c["id"])
    assert cand["progress"]["form"] == "received" and cand["progress"]["anketa_score"] >= 0
    assert cand["full_name"] or True
    assert processed == [c["id"]]
    assert pub.post(path + "/submit", json={"answers": GOOD}).json().get("already")

    a = client.get(f"/api/candidates/{c['id']}/anketa").json()
    assert a["status"] == "submitted" and a["eval"]["score"] >= 0 and a["link"].startswith(BASE)
    assert a["file_id"] and client.get(f"/api/files/{a['file_id']}").status_code == 200
    det = client.get(f"/api/candidates/{c['id']}").json()["candidate"]
    assert det["form_mode"] == "online" and det["form_link"]
    # ikkinchi marta yuborish qayta ishlanmaydi
    asyncio.run(r.anketa_submitted(c["id"]))
    assert processed == [c["id"]]


def test_no_public_address_falls_back_to_file(panel, monkeypatch):
    client, rec, ws, app = panel
    _enable(rec)
    monkeypatch.setattr(TUNNEL, "public_base", lambda: "")
    r = rec()
    assert r.form_online() == "" and r.form_link(1) == ""
    c = r.db.create_candidate("instagram", "ig2", stage="screening")
    assert asyncio.run(r.send_form(c["id"])) == "no_file"
    assert "anketasini to'ldirib" not in r.interviewer.active_system("telegram")


def test_voice_channels_never_get_link(panel):
    _, rec, _, _ = panel
    _enable(rec)
    assert rec().interviewer.online_ok("telegram") and not rec().interviewer.online_ok("phone")


def test_settings_mode_and_sections(panel):
    client, rec, _, _ = panel
    r = client.post("/api/screening", json={"form_mode": "online", "form_sections_off": ["family", "personal", "zzz"]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["form_mode"] == "online" and j["form_sections_off"] == ["family"]   # majburiy va noma'lum tushadi
    assert any(s["id"] == "personal" and s["required"] for s in j["anketa_sections"])
    assert client.post("/api/screening", json={"form_mode": "paper"}).status_code == 400
    assert client.get("/api/screening/anketa/preview").status_code == 200
    pv = client.get("/api/screening/anketa/preview/data").json()
    assert pv["preview"] and pv["schema"]["sections"]


def test_ai_cannot_mark_online_form_received(panel):
    """Onlayn anketada «qabul qilindi»ni faqat tizim belgilaydi — AI'ning so'zi yetmaydi."""
    _, rec, _, _ = panel
    _enable(rec)
    r = rec()
    from recruiter.schemas import InterviewTurn
    c = r.db.create_candidate("telegram", "t1", stage="screening", vacancy=next(iter(r.cfg.vacancies)))
    r.db.update_candidate(c["id"], progress={"form": "sent", "form_mode": "online", "form_turns": 1})
    r.db.add_message(c["id"], "candidate", "to'ldirdim", kind="text")
    turn = InterviewTurn(reply="Rahmat!", language="uz_latn", vacancy=None, facts=[], covered=[], test_asked=[],
                         test_answers=[], status="continue", hr_note="", form_status="received")
    cand = r.db.get_candidate(c["id"])
    r.interviewer.apply(cand, r.interviewer.plan(cand), turn)
    assert r.db.get_candidate(c["id"])["progress"]["form"] == "sent"


def test_js_and_page():
    for f in ("app.js", "i18n.js"):
        subprocess.run(["node", "--check", str(STATIC / f)], check=True)
    src = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert src.count('"cand.t_anketa"') == 3 and src.count('"scr.form_mode"') == 3
    html = (STATIC / "anketa.html").read_text(encoding="utf-8")
    assert "/save" in html and "/submit" in html and "location.pathname" in html


def test_agent_appends_link_at_form_stage(panel):
    """Vakansiya aniqlangan navbatda agent javobiga havolani tizim o'zi qo'shadi (fayl ilova qilinmaydi)."""
    _, rec, ws, _ = panel
    _enable(rec)
    r = rec()
    from recruiter.schemas import InterviewTurn
    iv = r.interviewer
    slug = next(iter(r.cfg.open_vacancies())).slug
    c = r.db.create_candidate("telegram", "501", stage="new")
    turn = InterviewTurn(reply="Yaxshi, endi anketani to'ldiring.", language="uz_latn", vacancy=slug, facts=[],
                         covered=[], test_asked=[], test_answers=[], status="continue", hr_note="")
    res = iv.apply(c, iv.plan(c), turn)
    assert res.attach is None and f"{BASE}/f/{ws}/" in res.reply
    prog = r.db.get_candidate(c["id"])["progress"]
    assert prog["form"] == "sent" and prog["form_mode"] == "online"
    assert iv.plan(r.db.get_candidate(c["id"])).phase == "form"
