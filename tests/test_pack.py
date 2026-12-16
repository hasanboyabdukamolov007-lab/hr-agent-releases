"""2.4.6: saralash tartibi (avval birlamchi savollar) va sozlama paketini (YAML) panel orqali yuklash."""
from __future__ import annotations

import base64

import pytest

from recruiter import configio, pack
from recruiter.config import ExtFilter
from recruiter.schemas import ExtResult
from tests.test_screening import rec, slug_of, turn, with_form  # noqa: F401 — fixture


# ================================================================== tartib: birlamchi savollar → testlar → anketa
def test_filters_first_order(rec):  # noqa: F811
    iv = rec.interviewer
    rec.cfg.company.screening.order = iv.cfg.company.screening.order = "filters_first"
    form = with_form(rec)
    c = rec.db.create_candidate("telegram", "601", stage="new")
    r = iv.apply(c, iv.plan(c), turn(vacancy=slug_of(rec)))
    assert r.attach is None                       # vakansiya aniqlanganda anketa hali yuborilmaydi
    c = rec.db.get_candidate(c["id"])
    p = iv.plan(c)
    assert p.phase == "screening" and (p.remaining_musts or p.remaining_topics)
    ids = [m.id for m in p.remaining_musts] + [t.id for t in p.remaining_topics]
    # Hamma birlamchi savolga javob → shu xabarda testlar so'raladi
    r = iv.apply(c, p, turn(covered=ids))
    assert r.attach is None
    c = rec.db.get_candidate(c["id"])
    p = iv.plan(c)
    assert p.phase == "ext_tests" and c["progress"].get("ext_asked")
    # Test natijalari keldi → shu xabarga anketa ilova qilinadi
    r = iv.apply(c, p, turn(ext_results=[ExtResult(test_id="mensa_iq", result="IQ 112"),
                                         ExtResult(test_id="personality_16p", result="ISFJ-T")]))
    assert r.attach == form
    c = rec.db.get_candidate(c["id"])
    assert c["progress"]["form"] == "sent" and iv.plan(c).phase == "form"
    iv.apply(c, iv.plan(c), turn(form_status="received"))
    c = rec.db.get_candidate(c["id"])
    assert iv.plan(c).phase in ("testing", "closing")


def test_default_order_unchanged(rec):  # noqa: F811
    assert rec.cfg.company.screening.order == "form_first"
    form = with_form(rec)
    c = rec.db.create_candidate("telegram", "602", stage="new")
    assert rec.interviewer.apply(c, rec.interviewer.plan(c), turn(vacancy=slug_of(rec))).attach == form


def test_prompt_lists_filters_first(rec):  # noqa: F811
    from recruiter import prompts
    rec.cfg.company.screening.order = "filters_first"
    txt = prompts.screening_block(rec.cfg) if hasattr(prompts, "screening_block") else ""
    assert "birlamchi savollar" in txt


# ================================================================== paket
PACK = """
hr_agent_pack: 1
summary: Rahbar ko'rsatmasi bo'yicha sozlama
company:
  policies_add:
    - Saralashdan o'tganlar ofisda suhbatga taklif qilinadi
  screening:
    order: filters_first
    form_file: boshqa.docx
vacancies:
  - slug: {slug}
    description: Yangilangan tavsif
    salary: {{note: kelishiladi}}
  - slug: mobilograf
    title: Mobilograf
    duties: [Telefonda video suratga olish]
    criteria:
      - {{id: video, title: Video tajriba, weight: 100, rubric: "0 — yo'q; 5 — portfolio bor"}}
all_vacancies:
  ext_filter: {{min_iq: 100}}
knowledge:
  saralash: Saralash tartibi haqida
open_questions: ["Maosh qancha?"]
"""


def test_pack_builds_proposal_without_saving(rec):  # noqa: F811
    slug = slug_of(rec)
    old = rec.cfg.vacancies[slug]
    rec.cfg.vacancies[slug] = old.model_copy(update={"ext_filter": old.ext_filter.model_copy(
        update={"personality": ["E"], "note": "Sotuv"})})
    prop = rec.load_pack("web:x", PACK.format(slug=slug))
    new = prop.config
    assert new.company.screening.order == "filters_first"
    assert new.company.screening.form_file == rec.cfg.company.screening.form_file   # fayl paketdan o'zgarmaydi
    assert new.company.policies[-1].startswith("Saralashdan")
    v = new.vacancies[slug]
    assert v.description == "Yangilangan tavsif" and v.title == old.title and v.criteria == old.criteria
    assert v.salary.note == "kelishiladi" and v.salary.min == old.salary.min
    assert v.ext_filter.min_iq == 100 and v.ext_filter.personality == ["E"] and v.ext_filter.note == "Sotuv"
    assert new.vacancies["mobilograf"].ext_filter.min_iq == 100
    assert "saralash" in prop.docs and prop.patch.open_questions == ["Maosh qancha?"]
    assert "Mobilograf" in prop.text and "IQ ≥ 100" in prop.text
    assert rec.pending["web:x"] is prop
    assert rec.cfg.company.screening.order == "form_first"          # hali saqlanmagan
    rec.apply_config("web:x")
    assert rec.cfg.company.screening.order == "filters_first" and "mobilograf" in rec.cfg.vacancies


@pytest.mark.parametrize("text,msg", [
    ("a: 1", "hr_agent_pack"),
    ("hr_agent_pack: 1\nfoo: 1", "noma'lum"),
    ("hr_agent_pack: 1\nvacancies:\n  - slug: yangi\n    title: Yangi", "criteria"),
    ("hr_agent_pack: 1\nall_vacancies: {ext_filter: {min_iq: 20}}", "min_iq"),
    ("hr_agent_pack: 1", "o'zgarish yo'q"),
    ("hr_agent_pack: [", "YAML"),
])
def test_pack_errors(rec, text, msg):  # noqa: F811
    with pytest.raises(ValueError, match=msg):
        rec.load_pack("web:x", text)
    assert "web:x" not in rec.pending


def test_ai_patch_keeps_ext_filter(rec):  # noqa: F811
    from tests.test_setup import _patch, _vac
    cfg = rec.cfg.model_copy(deep=True)
    v = _vac()
    cfg.vacancies[v.slug] = configio._vacancy(v).model_copy(update={"ext_filter": ExtFilter(min_iq=110)})
    new, _, _ = configio.apply_patch(cfg, {}, _patch(company=None))
    assert new.vacancies[v.slug].ext_filter.min_iq == 110


def test_pack_api():
    from tests.test_panel import agent_of, fresh_client
    client, app = fresh_client("gift-master")
    agent = agent_of(client, app)
    slug = next(iter(agent.rec.cfg.vacancies))
    data = "data:application/x-yaml;base64," + base64.b64encode(PACK.format(slug=slug).encode()).decode()
    assert client.post("/api/setup/pack", json={"name": "p.txt", "data_b64": data}).json()["detail"] == "file_type"
    r = client.post("/api/setup/pack", json={"name": "rahbar.yaml", "data_b64": data})
    assert r.status_code == 200, r.text
    assert r.json()["questions"] == ["Maosh qancha?"]
    assert client.get("/api/vacancies").json()["pending"]["summary"].startswith("Rahbar")
    bad = base64.b64encode(b"hr_agent_pack: 2").decode()
    r = client.post("/api/setup/pack", json={"name": "x.yml", "data_b64": bad})
    assert r.status_code == 400 and "hr_agent_pack" in r.json()["detail"]
    assert client.post("/api/setup/apply", json={}).status_code == 200
    assert agent.rec.cfg.company.screening.order == "filters_first"
