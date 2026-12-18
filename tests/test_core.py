"""API'siz unit-testlar: sozlamalar, baholash formulasi, suhbat rejasi, baza, hisobotlar.

Ishga tushirish:  python -m pytest tests   (yoki)   python tests/test_core.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recruiter import reports  # noqa: E402
from recruiter.config import load_config  # noqa: E402
from recruiter.db import DB  # noqa: E402
from recruiter.evaluator import compute_score  # noqa: E402
from recruiter.interviewer import Interviewer  # noqa: E402
from recruiter.schemas import (CriterionScore, EvaluationOut, Fact, InterviewTurn, KnockoutCheck,  # noqa: E402
                               TestAnswer, TestScore)
from recruiter.settings import TEMPLATES_DIR as WORKSPACES_DIR  # noqa: E402

CONFIG_DIR = WORKSPACES_DIR / "korporativ-sovgalar" / "config"
from recruiter.textutil import contains_any, match_vacancy, to_latin  # noqa: E402

CFG = load_config(CONFIG_DIR)


def _db() -> DB:
    return DB(Path(tempfile.mkdtemp()) / "t.db")


def _eval(v, crit: int | None, test: int | None, ko: str = "pass") -> EvaluationOut:
    return EvaluationOut(
        knockouts=[KnockoutCheck(id=m.id, status=ko, evidence="") for m in CFG.must_haves(v)],
        criteria=[CriterionScore(id=c.id, score=crit, evidence="nomzod aytdi", comment="") for c in v.criteria],
        tests=[TestScore(question_id=t.id, score=test, comment="") for t in v.test],
        strengths=[], risks=[], missing_info=[], salary_expectation="", experience_summary="", summary="",
        interview_questions=[], recommendation="shortlist", confidence="high")


# ------------------------------------------------------------------ sozlamalar
def test_config_loads():
    assert {"haydovchi", "savdo_agenti", "pechatnik", "ishchi_xodim"} <= set(CFG.vacancies)
    for v in CFG.vacancies.values():
        assert v.criteria and sum(c.weight for c in v.criteria) > 0
        assert v.thresholds.reserve <= v.thresholds.shortlist


def test_knowledge_base():
    import shutil

    from recruiter import prompts
    assert CFG.knowledge == "" and "_namuna_faq.md" not in CFG.knowledge_files  # namuna e'tiborsiz
    tmp = Path(tempfile.mkdtemp()) / "config"
    shutil.copytree(CONFIG_DIR, tmp)
    (tmp / "knowledge" / "faq.md").write_text("Savol: Maosh qachon?\nJavob: har oyning 5-sanasida", encoding="utf-8")
    cfg = load_config(tmp)
    assert cfg.knowledge_files == ["faq.md"]
    assert "har oyning 5-sanasida" in prompts.interviewer_system(cfg, {})
    assert "bilimlar bazasi" not in prompts.interviewer_system(CFG, {}).split("# Muloqot uslubi")[0].lower()


# --------------------------------------------------------------------- matn
def test_translit_and_keywords():
    assert to_latin("Ҳайдовчи иши") == "haydovchi ishi"
    assert to_latin("Ищу работу") == "ishu rabotu"
    assert contains_any("Иш қидиряпман, тажрибам бор", ["ish qidir"])
    assert not contains_any("Sotiladi: Malibu 2020", ["ish qidir", "rezyume"])


def test_vacancy_matching():
    aliases = {v.slug: [v.title, *v.aliases] for v in CFG.open_vacancies()}
    assert match_vacancy("Ассалому алайкум, ҳайдовчи иши бўйича", aliases) == "haydovchi"
    assert match_vacancy("Здравствуйте, по вакансии торгового агента", aliases) == "savdo_agenti"
    assert match_vacancy("salom", aliases) is None


# ----------------------------------------------------------------- baholash
def test_score_perfect_and_zero():
    v = CFG.vacancies["haydovchi"]
    hi = compute_score(CFG, v, _eval(v, 5, 5))
    assert hi.total == 100 and hi.verdict == "shortlisted"
    lo = compute_score(CFG, v, _eval(v, 0, 0))
    assert lo.total == 0 and lo.verdict == "rejected"


def test_knockout_fail_rejects_even_high_score():
    v = CFG.vacancies["haydovchi"]
    s = compute_score(CFG, v, _eval(v, 5, 5, ko="fail"))
    assert s.verdict == "rejected" and any("Majburiy" in r for r in s.reasons)


def test_unknown_knockout_is_flagged_not_rejected():
    v = CFG.vacancies["haydovchi"]
    s = compute_score(CFG, v, _eval(v, 5, 5, ko="unknown"))
    assert s.verdict == "shortlisted" and any("Aniqlash" in r for r in s.reasons)


def test_weighting_formula():
    v = CFG.vacancies["haydovchi"]  # test_weight 0.3
    s = compute_score(CFG, v, _eval(v, 4, 2))       # mezonlar 80%, test 40%
    assert abs(s.total - (0.7 * 80 + 0.3 * 40)) < 0.01
    s2 = compute_score(CFG, v, _eval(v, None, None))  # ma'lumot yo'q → 40%, test 0
    assert abs(s2.criteria_pct - 40) < 0.01 and s2.test_pct == 0


def test_scores_are_clamped():
    v = CFG.vacancies["ishchi_xodim"]
    s = compute_score(CFG, v, _eval(v, 9, 7))
    assert s.total == 100


# ------------------------------------------------------------ suhbat rejasi
def _turn(**kw) -> InterviewTurn:
    base = dict(reply="ok", language="uz_latn", vacancy=None, facts=[], covered=[], test_asked=[], test_answers=[],
                status="continue", hr_note="")
    base.update(kw)
    return InterviewTurn(**base)


def test_plan_progression():
    db = _db()
    cfg = CFG.model_copy(deep=True)
    cfg.company.screening.tests_enabled = False      # onlayn testlar bosqichi alohida testda (test_screening)
    iv = Interviewer(cfg, db, llm=None)  # type: ignore[arg-type]
    c = db.create_candidate("simulator", "x1", stage="new")
    assert iv.plan(c).phase == "identify"
    v = CFG.vacancies["haydovchi"]
    all_ids = [m.id for m in CFG.must_haves(v)] + [t.id for t in CFG.topics(v)]
    # 1-navbat: vakansiya aniqlandi, faktlar keldi
    r = iv.apply(c, iv.plan(c), _turn(vacancy="haydovchi", facts=[Fact(key="full_name", value="Otabek", evidence="Otabek")],
                                      covered=["full_name"]))
    c = db.get_candidate(c["id"])
    assert c["vacancy"] == "haydovchi" and c["full_name"] == "Otabek" and r.stage == "screening"
    assert iv.plan(c).phase == "screening"
    # Barcha mavzular yopildi → test bosqichi
    iv.apply(c, iv.plan(c), _turn(vacancy="haydovchi", covered=all_ids))
    c = db.get_candidate(c["id"])
    p = iv.plan(c)
    assert p.phase == "testing" and p.next_test.id == "t1"
    # Model test_asked ni qaytarmasa ham, ko'rsatma bo'yicha t1 berilgan deb hisoblanadi
    iv.apply(c, p, _turn(vacancy="haydovchi"))
    c = db.get_candidate(c["id"])
    p = iv.plan(c)
    assert p.awaiting_test.id == "t1" and p.next_test.id == "t2" and c["stage"] == "testing"
    # Javoblar
    iv.apply(c, p, _turn(vacancy="haydovchi", test_answers=[TestAnswer(question_id="t1", answer="rahbarga aytaman")],
                         test_asked=["t2"]))
    c = db.get_candidate(c["id"])
    iv.apply(c, iv.plan(c), _turn(vacancy="haydovchi", test_answers=[TestAnswer(question_id="t2", answer="sanab ko'raman")],
                                  test_asked=["t3"]))
    c = db.get_candidate(c["id"])
    r = iv.apply(c, iv.plan(c), _turn(vacancy="haydovchi", test_answers=[TestAnswer(question_id="t3", answer="Halqa yo'li")],
                                      status="continue"))
    # Model "continue" desa ham — hammasi yig'ilgani uchun baholashga o'tadi
    assert r.finished
    c = db.get_candidate(c["id"])
    assert iv.plan(c).phase == "closing" and len(c["progress"]["test_answers"]) == 3


def test_opt_out_and_not_candidate():
    db = _db()
    iv = Interviewer(CFG, db, llm=None)  # type: ignore[arg-type]
    c = db.create_candidate("simulator", "x2", stage="new")
    iv.apply(c, iv.plan(c), _turn(status="opt_out"))
    c = db.get_candidate(c["id"])
    assert c["stage"] == "declined" and c["opted_out"]
    c2 = db.create_candidate("simulator", "x3", stage="new")
    iv.apply(c2, iv.plan(c2), _turn(reply="", status="not_candidate"))
    c2 = db.get_candidate(c2["id"])
    assert c2["stage"] == "not_candidate" and c2["ai_paused"]


def test_history_roles_and_merge():
    db = _db()
    iv = Interviewer(CFG, db, llm=None)  # type: ignore[arg-type]
    c = db.create_candidate("simulator", "x4", stage="new")
    db.add_message(c["id"], "agent", "Salom!")           # biz boshlagan (outreach)
    db.add_message(c["id"], "candidate", "salom")
    db.add_message(c["id"], "candidate", "haydovchi")    # ketma-ket — birlashadi
    db.add_message(c["id"], "note", "ichki izoh")         # modelga yuborilmaydi
    h = iv.history(c["id"])
    assert [m["role"] for m in h] == ["user", "assistant", "user"]
    assert h[-1]["content"] == "salom\nhaydovchi"


# ---------------------------------------------------------------- hisobot
def test_reports_render():
    db = _db()
    v = CFG.vacancies["haydovchi"]
    c = db.create_candidate("simulator", "x5", stage="new", vacancy="haydovchi", full_name="Test Nomzod", phone="+998901112233")
    s = compute_score(CFG, v, _eval(v, 4, 4))
    db.add_evaluation(c["id"], "haydovchi", s.total, s.criteria_pct, s.test_pct, s.verdict,
                      {"criteria": s.criteria, "tests": s.tests, "knockouts": s.knockouts, "reasons": s.reasons,
                       "strengths": ["Tajribali"], "risks": [], "missing_info": [], "salary_expectation": "4.5 mln",
                       "experience_summary": "5 yil", "summary": "Yaxshi", "interview_questions": ["?"],
                       "ai_recommendation": "shortlist", "confidence": "high",
                       "thresholds": {"shortlist": 70, "reserve": 55}, "test_weight": 0.3}, "test")
    db.update_candidate(c["id"], score=s.total, verdict=s.verdict, stage="shortlisted")
    txt = reports.shortlist_text(CFG, db, "haydovchi")
    assert "Test Nomzod" in txt and "80/100" in txt
    assert "Haydovchi" in reports.pipeline_text(CFG, db)
    out = Path(tempfile.mkdtemp())
    assert reports.export_xlsx(CFG, db, out).exists()
    assert reports.export_docx(CFG, db, out, "haydovchi").exists()
    assert len(reports.split_message("a\n" * 5000, 1000)) > 5


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"✔ {name}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"✘ {name}: {type(e).__name__}: {e}")
    sys.exit(1 if failed else 0)


def test_updater_checks_every_15_minutes():
    from recruiter import updater
    assert updater.INTERVAL == 15 * 60
