"""API'siz testlar: skillar, sozlash ustasi patch'i, diskka yozish/tarix/qaytarish, yordamchi funksiyalar.

Ishga tushirish:  python tests/test_setup.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import configio, playbooks, prompts  # noqa: E402
from recruiter.config import load_config  # noqa: E402
from recruiter.schemas import (CompanyD, ConfigPatch, CriterionD, InterviewD, KnowledgeDoc, RequirementD,  # noqa: E402
                               SalaryD, TestD, ThresholdsD, TopicD, VacancyD)
from recruiter.settings import TEMPLATES_DIR as WORKSPACES_DIR, slugify  # noqa: E402
from recruiter.textutil import normalize_phone, sheet_title  # noqa: E402

GM = WORKSPACES_DIR / "korporativ-sovgalar" / "config"


def _vac(slug="ofitsiant", weights=(30, 30, 20, 20), title="Ofitsiant") -> VacancyD:
    return VacancyD(
        slug=slug, title=title, status="open", playbook="mijozlarga-xizmat", aliases=["ofitsiant", "oficiant"],
        location="Toshkent", schedule="2/2, 10:00–22:00",
        salary=SalaryD(min=4_000_000, max=None, currency="so'm", note="+ choychaqa"),
        duties=["Mijozlarga xizmat"], conditions=["Tushlik bepul"], description="",
        must_have=[RequirementD(id="Rus tili!", text="Rus tilida muloqot qila oladi", ask="Rus tilini bilasizmi?")],
        screening=[TopicD(id="smena", ask="2/2 grafik to'g'ri keladimi?")],
        criteria=[CriterionD(id=f"c {i}", title=f"Mezon {i}", weight=w, rubric="0 — yo'q; 3 — bor; 5 — a'lo")
                  for i, w in enumerate(weights, 1)],
        test=[TestD(id="t1", question="Mijoz jahli chiqdi. Nima qilasiz?", ideal="tinglaydi; uzr; yechim",
                    kind="situational")],
        test_weight=0.9, thresholds=ThresholdsD(shortlist=65, reserve=80))


def _company() -> CompanyD:
    return CompanyD(
        name="Oqtepa", about="Restoranlar tarmog'i", address="Toshkent", contacts="@oqtepa_hr", language="ru",
        agent_role="HR bo'limining AI-yordamchisi", greeting="Salom!", tone="Samimiy", response_sla="1 kun",
        policies=["Nomzoddan rasm so'rama", "  "], notify_rejected=True,
        common_must_have=[RequirementD(id="age_18", text="18 yoshga to'lgan", ask="Yoshingiz?")],
        common_screening=[TopicD(id="full_name", ask="Ismingiz")],
        interview=InterviewD(place="Ofis", slots="Du–Ju", what_to_bring="Pasport", contact_person="HR"),
        working_start="9:00", working_end="25:99", utc_offset_hours=5, phone_country_code="+998")


def _patch(**kw) -> ConfigPatch:
    base = dict(summary="Tayyor", company=_company(), sources=None, vacancies_upsert=[_vac()], vacancies_remove=[],
                knowledge_upsert=[KnowledgeDoc(name="FAQ", text="Savol: Maosh?\nJavob: 5-sanada")],
                knowledge_remove=[], open_questions=[], assumptions=[])
    base.update(kw)
    return ConfigPatch(**base)


# --------------------------------------------------------------------- skillar
def test_skills_load_and_sections():
    sk = playbooks.load_skills()
    assert {"strukturali-intervyu", "savdo", "haydovchi-logistika", "mijozlarga-xizmat", "it-texnik"} <= set(sk)
    for s in sk.values():
        assert s.description and len(s.description) > 60, s.name
        assert s.sections("Qizil bayroqlar"), f"{s.name}: 'Qizil bayroqlar' bo'limi yo'q"
    iv = playbooks.for_interviewer(sk, ["savdo"])
    assert "Suhbat texnikasi" in iv and "Suhbatda chuqurlashtirish" in iv
    assert "Test savollari banki" not in iv  # ideal javoblar suhbatdoshga sizib chiqmasin
    ev = playbooks.for_evaluator(sk, "savdo")
    assert "Rubrika langarlari" in ev and "Baholash tamoyillari" in ev


def test_workspace_skill_overrides_builtin():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "savdo").mkdir()
    (tmp / "savdo" / "SKILL.md").write_text("---\nname: savdo\ndescription: Kompaniyaga xos savdo metodikasi, "
                                            "uzunroq tavsif bu yerda yoziladi.\n---\n## Qizil bayroqlar\n- maxsus\n",
                                            encoding="utf-8")
    sk = playbooks.load_skills(tmp)
    assert "maxsus" in sk["savdo"].body and "haydovchi-logistika" in sk


# ------------------------------------------------------------- sozlash patch
def test_apply_patch_new_company_normalizes():
    cfg, docs, changes = configio.apply_patch(None, {}, _patch(), "Oqtepa")
    v = cfg.vacancies["ofitsiant"]
    assert abs(sum(c.weight for c in v.criteria) - 100) < 0.5
    assert v.must_have[0].id == "rus_tili"               # id tozalandi
    assert v.thresholds.reserve <= v.thresholds.shortlist  # noto'g'ri chegara tuzatildi
    assert v.test_weight == 0.6                          # haddan tashqari ulush cheklandi
    assert cfg.company.working_hours.start == "09:00" and cfg.company.working_hours.end == "20:00"
    assert cfg.company.phone_country_code == "998" and cfg.company.policies == ["Nomzoddan rasm so'rama"]
    assert "faq" in docs and "5-sanada" in cfg.knowledge
    assert any("qo'shildi" in c for c in changes)


def test_apply_patch_update_keeps_other_vacancies():
    cur = load_config(GM)
    before = set(cur.vacancies)
    cfg, _, changes = configio.apply_patch(cur, {}, _patch(company=None, knowledge_upsert=[],
                                                            vacancies_remove=["pechatnik"]))
    assert "pechatnik" not in cfg.vacancies and "ofitsiant" in cfg.vacancies
    assert (before - {"pechatnik"}) <= set(cfg.vacancies)
    assert cfg.company.name == cur.company.name           # company=null → o'zgarmaydi
    assert any("o'chirildi" in c for c in changes)


def test_apply_patch_rejects_duplicate_ids():
    bad = _vac()
    bad.screening.append(TopicD(id="full_name", ask="takror"))  # umumiy mavzu bilan to'qnashadi
    try:
        configio.apply_patch(None, {}, _patch(vacancies_upsert=[bad]))
    except ValueError as e:
        assert "takrorlanmoqda" in str(e)
    else:
        raise AssertionError("takrorlangan id xatosi kutilgan edi")


def test_write_history_and_rollback():
    root = Path(tempfile.mkdtemp())
    cdir, hdir = root / "config", root / "history"
    shutil.copytree(GM, cdir)
    cfg, docs, _ = configio.apply_patch(load_config(cdir), configio.knowledge_docs(cdir), _patch())
    snap = configio.write_config(cdir, hdir, cfg, docs, "test")
    assert snap and snap.exists()
    new = load_config(cdir)
    assert new.company.name == "Oqtepa" and "ofitsiant" in new.vacancies and new.knowledge_files == ["faq.md"]
    assert (cdir / "knowledge" / "_namuna_faq.md").exists()   # namuna fayl o'chirilmaydi
    configio.rollback(cdir, hdir, snap.name)
    assert load_config(cdir).company.name == "Namuna Sovg'alar"
    assert len(configio.list_history(hdir)) == 2              # qaytarishdan oldingi holat ham saqlandi
    try:
        configio.rollback(cdir, hdir, "../../etc")
    except ValueError:
        pass
    else:
        raise AssertionError("papkadan tashqariga qaytarish taqiqlanishi kerak")


def test_policies_in_interviewer_prompt():
    cfg, _, _ = configio.apply_patch(None, {}, _patch(), "Oqtepa")
    sys_prompt = prompts.interviewer_system(cfg, playbooks.load_skills())
    assert "Nomzoddan rasm so'rama" in sys_prompt and "qat'iy qoidalar ustun" in sys_prompt
    assert "rus tilida yoz" in sys_prompt                     # standart til: ru
    assert "Suhbatda chuqurlashtirish" in sys_prompt          # vakansiya skilli qo'shildi


def test_create_workspace():
    import os

    from recruiter import settings as st
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    ws = st.create_workspace("yangi-firma", company_name="Yangi Firma")
    cfg = load_config(ws / "config", allow_empty=True)
    assert cfg.company.name == "Yangi Firma" and not cfg.vacancies
    assert (ws / "config" / "knowledge" / "_namuna_faq.md").exists()
    assert st.create_workspace("yangi-firma", company_name="X") == ws          # mavjud agent qayta yozilmaydi
    assert load_config(ws / "config", allow_empty=True).company.name == "Yangi Firma"
    al = st.create_workspace("alcana-test", template="alcana", company_name="ALCANA")
    assert len(load_config(al / "config").vacancies) == 8
    assert st.unique_slug("yangi-firma") != "yangi-firma"


# --------------------------------------------------------------------- yordamchi
def test_helpers():
    assert normalize_phone("93 555 44 33") == "+998935554433"
    assert normalize_phone("+998 (90) 123-45-67") == "+998901234567"
    assert normalize_phone("+7 916 123 45 67", "7") == "+79161234567"
    assert normalize_phone("12345") == ""
    used: set[str] = set()
    a = sheet_title("Savdo agenti: B2B/B2C [asosiy]?", used)
    assert not any(ch in a for ch in "[]:*?/\\") and len(a) <= 31
    b = sheet_title("Savdo agenti: B2B/B2C [asosiy]?", used)
    assert a != b and len(b) <= 31
    assert slugify("Oqtepa Lavash МЧЖ") == "oqtepa-lavash-mchj"


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"✔ {name}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                import traceback
                print(f"✘ {name}: {type(e).__name__}: {e}")
                traceback.print_exc()
    sys.exit(1 if failed else 0)
