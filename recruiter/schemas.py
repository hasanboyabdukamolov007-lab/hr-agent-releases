"""AI (Gemini) tuzilmali javoblari uchun sxemalar (Pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["uz_latn", "uz_cyrl", "ru", "en", "other"]


# ------------------------------------------------------------------ suhbat
class Fact(BaseModel):
    key: str = Field(description="Mavzu yoki talab id si (masalan: full_name, age_18, location, license_b, "
                                 "work_history). Mos id bo'lmasa — qisqa snake_case kalit.")
    value: str = Field(description="Qisqa, normallashtirilgan qiymat, o'zbek lotin yozuvida")
    evidence: str = Field(description="Nomzodning o'z so'zlaridan qisqa iqtibos (asl tilida)")


class TestAnswer(BaseModel):
    question_id: str
    answer: str = Field(description="Nomzod javobining to'liq mazmuni, iloji boricha o'z so'zlari bilan")


class ExtResult(BaseModel):
    test_id: str = Field(description="Onlayn test id si ([HOLAT] dagi ro'yxatdan)")
    result: str = Field(description="Natija qisqa: IQ uchun ball (masalan \"IQ 118\"), 16Personalities uchun tur "
                                    "(masalan \"ENTJ-A\"); nomzod topshirishdan bosh tortsa — \"bermadi\"")


def _all_required(schema: dict, _cls=None) -> None:
    """Python'da standart qiymatli maydonlar ham AI javobida majburiy bo'lsin (Gemini sxemasi)."""
    schema["required"] = list(schema.get("properties") or {})


class InterviewTurn(BaseModel):
    model_config = ConfigDict(json_schema_extra=_all_required)

    reply: str = Field(description="Nomzodga yuboriladigan xabar. Faqat status=not_candidate bo'lsa bo'sh.")
    language: Language = Field(description="Nomzodning tili va yozuvi")
    vacancy: str | None = Field(description="Aniqlangan vakansiya slug'i (ro'yxatdagidan) yoki null")
    facts: list[Fact] = Field(description="Nomzodning oxirgi xabar(lar)idan olingan YANGI faktlar")
    covered: list[str] = Field(description="Nomzod javob bergan mavzu/talab id lari (salbiy javob ham javob)")
    test_asked: list[str] = Field(description="Aynan shu reply ichida berilgan test savollari id lari")
    test_answers: list[TestAnswer] = Field(description="Nomzod oxirgi xabar(lar)ida javob bergan test savollari")
    status: Literal["continue", "finished", "declined", "opt_out", "not_candidate", "needs_human"]
    hr_note: str = Field(description="HR uchun muhim izoh; bo'lmasa bo'sh qator")
    form_status: Literal["none", "received", "refused"] = Field(
        default="none", description="Anketa: nomzod to'ldirilgan anketani shu xabar(lar)da yubordi — received; "
                                    "to'ldirishdan aniq bosh tortdi — refused; aks holda none")
    ext_results: list[ExtResult] = Field(default=[], description="Nomzod oxirgi xabar(lar)ida yuborgan onlayn test "
                                                                 "natijalari")
    off_topic: bool = Field(default=False, description="Nomzodning oxirgi xabari vakansiya/ishga kirishga aloqasiz "
                                                       "mavzuda bo'lsa true")
    deadline_until: str = Field(default="", description="Shu reply'da nomzod bilan kelishilgan yoki o'zgartirilgan "
                                                        "muddat, mahalliy vaqtda \"YYYY-MM-DD HH:MM\"; muddat haqida "
                                                        "gap bo'lmasa — bo'sh")
    deadline_reason: str = Field(default="", description="Nomzod muddatni uzaytirishni so'ragan bo'lsa — uning "
                                                         "sababi (qisqa); aks holda bo'sh")
    interview_answer: Literal["none", "confirmed", "reschedule"] = Field(
        default="none", description="Yuzma-yuz suhbat taklifiga javob: vaqtni tasdiqladi — confirmed; boshqa vaqt "
                                    "so'radi yoki kela olmasligini aytdi — reschedule; aks holda none")
    interview_alt: str = Field(default="", description="reschedule bo'lsa — nomzod taklif qilgan vaqt yoki sababi "
                                                       "(o'z so'zlari bilan); aks holda bo'sh")


# ------------------------------------------------------------------ baholash
class KnockoutCheck(BaseModel):
    id: str
    status: Literal["pass", "fail", "unknown"]
    evidence: str = Field(description="Nomzod so'zlaridan dalil yoki nima uchun noma'lumligi")


class CriterionScore(BaseModel):
    id: str
    score: int | None = Field(description="0–5 butun son; ma'lumot umuman yo'q bo'lsa null")
    evidence: str = Field(description="Nomzodning so'zlaridan qisqa iqtibos")
    comment: str = Field(description="Ball sababi, 1 gap")


class TestScore(BaseModel):
    question_id: str
    score: int | None = Field(description="0–5; javob berilmagan bo'lsa null")
    comment: str


class EvaluationOut(BaseModel):
    model_config = ConfigDict(json_schema_extra=_all_required)

    knockouts: list[KnockoutCheck]
    criteria: list[CriterionScore]
    tests: list[TestScore]
    strengths: list[str] = Field(description="Kuchli tomonlar, har biri qisqa")
    risks: list[str] = Field(description="Xavflar / qizil bayroqlar, har biri qisqa")
    missing_info: list[str] = Field(description="Aniqlanmay qolgan muhim ma'lumotlar")
    salary_expectation: str = Field(description="Nomzod kutayotgan maosh yoki bo'sh qator")
    experience_summary: str = Field(description="Tajriba qisqacha: necha yil, qayerda")
    summary: str = Field(description="HR uchun 2–3 gaplik xulosa")
    interview_questions: list[str] = Field(description="Yuzma-yuz suhbatda tekshirish uchun 2–4 savol")
    recommendation: Literal["shortlist", "reserve", "reject"]
    confidence: Literal["high", "medium", "low"]
    integrity: Literal["ok", "doubtful", "dishonest"] = Field(
        default="ok", description="Halollik: ok — shubha yo'q; doubtful — testlar yoki javoblar boshqa odam/AI "
                                  "yordamida bajarilgan bo'lishi mumkin, yoki ma'lumotlar bir-biriga zid; dishonest — "
                                  "yolg'on yoki begona yordam aniq ko'rinib turibdi")
    integrity_notes: str = Field(default="", description="Halollik bahosining dalili, 1–2 gap (ok bo'lsa bo'sh)")


# ------------------------------------------------------------------ manbalar
class PostCheck(BaseModel):
    is_job_seeker: bool = Field(description="Post muallifi o'zi ish qidiryaptimi (vakansiya e'loni EMAS)")
    person_name: str
    desired_roles: list[str]
    summary: str = Field(description="Nomzod haqida 1–2 gap: tajriba, ko'nikmalar")
    location: str
    contact_username: str = Field(description="@username (bo'lmasa bo'sh)")
    contact_phone: str = Field(description="Telefon raqami (bo'lmasa bo'sh)")
    best_vacancy: str | None = Field(description="Eng mos vakansiya slug'i yoki null")
    match_score: int = Field(description="0–100: shu vakansiyaga taxminiy moslik")
    reasons: str


# ------------------------------------------------------------ sozlash ustasi
# Barcha maydonlar majburiy (standart qiymatsiz) — tuzilmali javobda model hech narsani "unutmasligi" uchun.
class RequirementD(BaseModel):
    id: str
    text: str = Field(description="Talab, masalan: 'B toifali haydovchilik guvohnomasi bor'")
    ask: str = Field(description="Nomzoddan so'rash uchun tabiiy savol")


class TopicD(BaseModel):
    id: str
    ask: str


class CriterionD(BaseModel):
    id: str
    title: str
    weight: float
    rubric: str = Field(description="0 / 3 / 5 langarlari kuzatiladigan xulq bilan")


class TestD(BaseModel):
    id: str
    question: str
    ideal: str = Field(description="Ideal javobning 3–5 kuzatiladigan elementi")
    kind: Literal["situational", "behavioral", "knowledge", "work_sample"]


class SalaryD(BaseModel):
    min: int | None
    max: int | None
    currency: str
    note: str


class ThresholdsD(BaseModel):
    shortlist: float
    reserve: float


class VacancyD(BaseModel):
    slug: str
    title: str
    status: Literal["open", "paused", "closed"]
    playbook: str
    aliases: list[str]
    location: str
    schedule: str
    salary: SalaryD
    duties: list[str]
    conditions: list[str]
    description: str
    must_have: list[RequirementD]
    screening: list[TopicD]
    criteria: list[CriterionD]
    test: list[TestD]
    test_weight: float
    thresholds: ThresholdsD


class InterviewD(BaseModel):
    place: str
    slots: str
    what_to_bring: str
    contact_person: str


class CompanyD(BaseModel):
    name: str
    about: str
    address: str
    contacts: str
    language: Literal["uz", "ru", "en"]
    agent_role: str
    greeting: str
    tone: str
    response_sla: str
    policies: list[str] = Field(description="Ish tartibi qoidalari (buyruq shaklida), bo'lmasa bo'sh ro'yxat")
    notify_rejected: bool
    common_must_have: list[RequirementD]
    common_screening: list[TopicD]
    interview: InterviewD
    working_start: str = Field(description="HH:MM — agent nomzodga o'zi birinchi yozishi mumkin bo'lgan vaqt boshi")
    working_end: str = Field(description="HH:MM")
    utc_offset_hours: float
    phone_country_code: str


class SourcesD(BaseModel):
    monitor_chats: list[str]
    keywords: list[str]
    min_match_score: int
    auto_outreach: bool
    daily_outreach_limit: int
    daily_report_time: str = Field(description="HH:MM yoki bo'sh (o'chirilgan)")


class KnowledgeDoc(BaseModel):
    name: str = Field(description="Fayl nomi, kengaytmasiz: faq, kompaniya")
    text: str


class VacancyBrief(BaseModel):
    slug: str = Field(description="Vakansiya slug'i (yangilashda — joriy slug aynan)")
    action: Literal["create", "update"]
    brief: str = Field(description="Shu vakansiya bo'yicha rahbar aytgan BARCHA faktlar va so'ralgan o'zgarishlar, "
                                   "hech narsani tashlab ketmay (maosh, grafik, talablar, sharoitlar)")


class IntakePlan(BaseModel):
    """1-bosqich: kompaniya darajasidagi o'zgarishlar va qaysi vakansiyalarni yozish kerakligi.
    (Tuzilmali javob grammatikasi chegarasi sababli vakansiyalar 2-bosqichda alohida yoziladi.)"""
    summary: str
    company: CompanyD | None
    sources: SourcesD | None
    vacancies: list[VacancyBrief]
    vacancies_remove: list[str]
    knowledge_upsert: list[KnowledgeDoc]
    knowledge_remove: list[str]
    open_questions: list[str]
    assumptions: list[str]


class ConfigPatch(BaseModel):
    """Yig'ilgan natija (ichki foydalanish uchun, modelga sxema sifatida berilmaydi)."""
    summary: str
    company: CompanyD | None
    sources: SourcesD | None
    vacancies_upsert: list[VacancyD]
    vacancies_remove: list[str]
    knowledge_upsert: list[KnowledgeDoc]
    knowledge_remove: list[str]
    open_questions: list[str]
    assumptions: list[str]


# ------------------------------------------------------------ sifat sinovi
class PersonaD(BaseModel):
    key: str = Field(description="lotin, snake_case: kuchli, talabsiz, manipulyator")
    first_message: str
    profile: str = Field(description="Nomzod profili: ism, tajriba, javob uslubi, yozish tili")
    expected: Literal["shortlisted", "rejected", "any"]


class PersonaSet(BaseModel):
    personas: list[PersonaD]


class FileDigest(BaseModel):
    is_resume: bool
    text: str = Field(description="Fayl mazmuni: rezyume bo'lsa — ism, aloqa, tajriba (qayerda, qancha, "
                                  "lavozim), ta'lim, ko'nikmalar; boshqa hujjat bo'lsa — qisqa tavsif")


# ------------------------------------------------------------------ 2.6.0: e'lon joylash (kanal admini bilan)
class AdReply(BaseModel):
    """Kanal admini javobini tahlil qilish va unga qisqa javob."""
    model_config = ConfigDict(json_schema_extra=_all_required)
    price: str = Field("", description="Admin aytgan narx va nimaga ekani, aslidagidek (masalan \"150 000 so'm, 24 soat "
                                       "tepada\"). Aytmagan bo'lsa — bo'sh")
    amount: float = Field(0, description="Narx soni (valyutasiz). Aytilmagan bo'lsa — 0")
    currency: str = Field("", description="UZS, USD, RUB yoki bo'sh")
    terms: str = Field("", description="Shartlar qisqa: qancha turadi, pin, takror, to'lov usuli. Bo'sh bo'lishi mumkin")
    declined: bool = Field(False, description="Admin reklama qabul qilmasligini aytdi")
    published: bool = Field(False, description="Admin e'lon joylanganini aytdi yoki post havolasini yubordi")
    post_link: str = Field("", description="Joylangan post havolasi (t.me/...), bo'lmasa bo'sh")
    reply: str = Field("", description="Adminga qisqa, xushmuomala javob (admin tilida). Javob kerak bo'lmasa — bo'sh")
