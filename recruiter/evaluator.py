"""Baholash: AI (Gemini) har bir mezonga dalil bilan 0–5 ball beradi, yakuniy ball va qaror esa
shaffof formula bo'yicha kodda hisoblanadi (bir xil ma'lumot → bir xil natija)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from . import discipline, integrity, prompts, screening
from .config import AppConfig, Vacancy
from .db import DB
from .llm import LLM, LLMError
from .schemas import EvaluationOut
from .textutil import fmt_local

log = logging.getLogger("recruiter.evaluator")

UNKNOWN_FACTOR = 0.4      # ma'lumot yo'q mezon → 5 dan 2 ball sifatida (va "aniqlash kerak" belgisi)
LOW_CONFIDENCE_REASON = "AI ishonchi past — saralashdan oldin HR suhbatni o'zi ko'rib chiqsin"
VERDICT_STAGE = {"shortlisted": "shortlisted", "reserve": "reserve", "rejected": "rejected"}
DOUBTFUL_PENALTY = 5      # halollik shubhali — ball ayriladi, HR suhbatda tekshiradi
DISHONEST_PENALTY = 15    # yolg'on / begona yordam aniq — ball ayriladi va ko'pi bilan "zaxira"


@dataclass
class Score:
    total: float
    criteria_pct: float
    test_pct: float | None
    verdict: str              # shortlisted | reserve | rejected
    reasons: list[str]
    knockouts: list[dict]
    criteria: list[dict]
    tests: list[dict]


def _clamp(x: int | None) -> int | None:
    return None if x is None else max(0, min(5, int(x)))


def compute_score(cfg: AppConfig, v: Vacancy, out: EvaluationOut) -> Score:
    """Deterministik formula: (1 − test_ulushi) × mezonlar% + test_ulushi × test%."""
    crit_by_id = {c.id: c for c in out.criteria}
    criteria, num, den = [], 0.0, 0.0
    unproven_titles: list[str] = []
    for c in v.criteria:
        got = crit_by_id.get(c.id)
        s = _clamp(got.score) if got else None
        frac = (s / 5) if s is not None else UNKNOWN_FACTOR
        # 2.5.0 (aniqlik): nomzod so'zidan dalil keltirilmagan yuqori ball «ma'lumot yo'q» darajasidan oshmaydi —
        # AI taxmini nomzodni asossiz ko'tarmasin. Past ball (dalilsiz ham) o'zgarmaydi.
        unproven = bool(got and s is not None and not (got.evidence or "").strip() and frac > UNKNOWN_FACTOR)
        if unproven:
            frac = UNKNOWN_FACTOR
            unproven_titles.append(c.title)
        num += c.weight * frac
        den += c.weight
        criteria.append({"id": c.id, "title": c.title, "weight": c.weight, "score": s,
                         "evidence": got.evidence if got else "", "comment": got.comment if got else "Baholanmadi",
                         **({"unproven": True} if unproven else {})})
    criteria_pct = 100 * num / den if den else 0.0

    tests, test_pct = [], None
    if v.test:
        t_by_id = {t.question_id: t for t in out.tests}
        tn = td = 0.0
        for t in v.test:
            got = t_by_id.get(t.id)
            s = _clamp(got.score) if got else None
            tn += t.weight * ((s / 5) if s is not None else 0.0)   # javob berilmagan test = 0
            td += t.weight
            tests.append({"id": t.id, "question": t.question, "score": s, "comment": got.comment if got else ""})
        test_pct = 100 * tn / td if td else None

    if test_pct is None:
        total = criteria_pct
    else:
        total = (1 - v.test_weight) * criteria_pct + v.test_weight * test_pct

    ko_by_id = {k.id: k for k in out.knockouts}
    knockouts = []
    for m in cfg.must_haves(v):
        got = ko_by_id.get(m.id)
        knockouts.append({"id": m.id, "text": m.text, "status": got.status if got else "unknown",
                          "evidence": got.evidence if got else ""})

    reasons: list[str] = []
    failed = [k for k in knockouts if k["status"] == "fail"]
    unknown = [k for k in knockouts if k["status"] == "unknown"]
    if failed:
        verdict = "rejected"
        reasons.append("Majburiy talab bajarilmagan: " + "; ".join(k["text"] for k in failed))
    elif total >= v.thresholds.shortlist:
        verdict = "shortlisted"
    elif total >= v.thresholds.reserve:
        verdict = "reserve"
    else:
        verdict = "rejected"
        reasons.append(f"Umumiy ball {total:.0f} < {v.thresholds.reserve:g} (zaxira chegarasi)")
    if unknown and verdict != "rejected":
        reasons.append("Aniqlash kerak: " + "; ".join(k["text"] for k in unknown))
    if unproven_titles:
        reasons.append("Dalilsiz ball (past hisoblandi, suhbatda aniqlang): " + "; ".join(unproven_titles))
    return Score(total=round(total, 1), criteria_pct=round(criteria_pct, 1),
                 test_pct=None if test_pct is None else round(test_pct, 1), verdict=verdict,
                 reasons=reasons, knockouts=knockouts, criteria=criteria, tests=tests)


class Evaluator:
    def __init__(self, cfg: AppConfig, db: DB, llm: LLM, skills: dict | None = None, lang: str = "uz"):
        self.cfg = cfg
        self.db = db
        self.llm = llm
        self.skills = skills or {}
        self.system = prompts.evaluator_system(cfg, lang)

    def transcript(self, cid: int) -> str:
        names = {"candidate": "NOMZOD", "agent": "AGENT", "hr": "HR"}
        lines = []
        for m in self.db.get_messages(cid):
            who = names.get(m["role"])
            if not who:
                continue
            ts = fmt_local(m["created_at"], self.cfg.company.utc_offset_hours)
            lines.append(f"[{ts}] {who}: {m['text']}")
        return "\n".join(lines)

    async def evaluate(self, cid: int) -> dict:
        cand = self.db.get_candidate(cid)
        if not cand:
            raise LLMError(f"Nomzod #{cid} topilmadi")
        v = self.cfg.vacancy(cand.get("vacancy"))
        if v is None:
            raise LLMError("Nomzodning vakansiyasi aniqlanmagan — baholab bo'lmaydi")
        transcript = self.transcript(cid)
        out = await self.llm.parse(
            system=self.system,
            messages=[{"role": "user", "content": prompts.evaluator_input(self.cfg, v, cand, transcript, self.skills)}],
            schema=EvaluationOut, purpose="evaluate", effort="high", max_tokens=12000)
        sc = compute_score(self.cfg, v, out)
        # Onlayn testlar bo'yicha vakansiya filtri (Mensa IQ, 16Personalities) — kodda, aniq qoida bilan
        fails, unknown = screening.filter_check(self.cfg, v, cand)
        prog = cand.get("progress") or {}
        unver = integrity.unverified_tests(prog)
        if not fails and unver and v.ext_filter.min_iq and screening.find_result(
                self.cfg, {k: val for k, val in screening.ext_results(cand).items() if k in unver}, "iq"):
            unknown.append("IQ natijasi tasdiqlanmagan (so'ralgandan juda tez keldi) — suhbatda qayta tekshiring")
        if fails:
            if sc.verdict != "rejected":
                sc.verdict = "rejected"
            sc.reasons.append("Onlayn test filtri: " + "; ".join(fails))
        elif unknown and sc.verdict != "rejected":
            sc.reasons.append("Aniqlash kerak (onlayn test): " + "; ".join(unknown))
        base_total = sc.total
        adjust = self._adjust(v, sc, out, prog, hard=bool(fails) or any(k["status"] == "fail" for k in sc.knockouts))
        if sc.verdict == "shortlisted" and out.confidence == "low":
            sc.reasons.append(LOW_CONFIDENCE_REASON)
        data = {
            "criteria": sc.criteria, "tests": sc.tests, "knockouts": sc.knockouts, "reasons": sc.reasons,
            "strengths": out.strengths, "risks": out.risks, "missing_info": out.missing_info,
            "salary_expectation": out.salary_expectation, "experience_summary": out.experience_summary,
            "summary": out.summary, "interview_questions": out.interview_questions,
            "ai_recommendation": out.recommendation, "confidence": out.confidence,
            "thresholds": {"shortlist": v.thresholds.shortlist, "reserve": v.thresholds.reserve},
            "test_weight": v.test_weight,
            "integrity": out.integrity, "integrity_notes": out.integrity_notes,
            "integrity_flags": (prog.get("integrity") or {}).get("flags") or [],
            "discipline": discipline.marks(prog), "discipline_text": discipline.summary(self.cfg, prog),
            "base_total": base_total, "adjust": adjust,
        }
        self.db.add_evaluation(cid, v.slug, sc.total, sc.criteria_pct, sc.test_pct, sc.verdict, data, self.llm.model)
        self.db.update_candidate(cid, score=sc.total, verdict=sc.verdict)
        # Inson qo'lda qo'ygan yakuniy bosqichlarni (suhbat, ishga olindi) o'zgartirmaymiz
        if cand["stage"] not in ("interview", "hired"):
            self.db.set_stage(cid, VERDICT_STAGE[sc.verdict], f"baholash: {sc.total:.0f}")
        self.db.log(cid, "evaluated", f"{v.slug}: {sc.total:.1f} → {sc.verdict}")
        return {"total": sc.total, "criteria_score": sc.criteria_pct, "test_score": sc.test_pct,
                "verdict": sc.verdict, "vacancy": v.slug, "data": data}

    def _adjust(self, v: Vacancy, sc: Score, out: EvaluationOut, prog: dict, *, hard: bool) -> float:
        """2.6.0: intizom (punktual +, va'daga xilof −) va halollik bahosi ballga va qarorga ta'siri.
        hard — majburiy talab yoki onlayn test filtri bajarilmagan (rad qarori o'zgarmaydi)."""
        delta, reasons = discipline.score_delta(self.cfg, prog)
        notes = (out.integrity_notes or "").strip()
        cap = None
        if out.integrity == "doubtful":
            delta -= DOUBTFUL_PENALTY
            why = notes or "testlar yoki javoblar mustaqil bajarilganiga shubha bor"
            reasons.append(f"Halollik shubhali (−{DOUBTFUL_PENALTY}): {why} — HR yuzma-yuz suhbatda tekshirsin")
        elif out.integrity == "dishonest":
            delta -= DISHONEST_PENALTY
            cap = "reserve"
            why = notes or "yolg'on ma'lumot yoki begona yordam"
            reasons.append(f"Halollik buzilgan (−{DISHONEST_PENALTY}, ko'pi bilan zaxira): {why} — HR ko'rib chiqsin")
        if not delta and cap is None:
            return 0.0
        sc.total = round(max(0.0, min(100.0, sc.total + delta)), 1)
        if not hard:
            sc.reasons[:] = [r for r in sc.reasons if not r.startswith("Umumiy ball ")]
            if sc.total >= v.thresholds.shortlist:
                sc.verdict = "shortlisted"
            elif sc.total >= v.thresholds.reserve:
                sc.verdict = "reserve"
            else:
                sc.verdict = "rejected"
                sc.reasons.append(f"Umumiy ball {sc.total:.0f} < {v.thresholds.reserve:g} (zaxira chegarasi)")
            if cap == "reserve" and sc.verdict == "shortlisted":
                sc.verdict = "reserve"
        sc.reasons.extend(reasons)
        return round(delta, 1)
