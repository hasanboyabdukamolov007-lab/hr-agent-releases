"""Biznes sozlamalari: kompaniya, vakansiyalar, ish tartibi, manbalar, bilimlar bazasi.

Fayllar: workspaces/<kompaniya>/config/{company.yaml, sources.yaml, vacancies/*.yaml, knowledge/*.md}
Ularni qo'lda yoki sozlash ustasi (python -m recruiter setup / veb-panel "Sozlash") orqali o'zgartirish mumkin.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from . import looks as _looks


class Salary(BaseModel):
    min: int | None = None
    max: int | None = None
    currency: str = "so'm"
    note: str = ""

    def text(self) -> str:
        def mln(n: int) -> str:
            return f"{n / 1_000_000:g} mln" if n >= 1_000_000 else f"{n:,}".replace(",", " ")

        if self.min and self.max and self.min == self.max:
            s = f"{mln(self.min)} {self.currency}"
        elif self.min and self.max:
            s = f"{mln(self.min)} – {mln(self.max)} {self.currency}"
        elif self.min:
            s = f"{mln(self.min)} {self.currency} dan"
        elif self.max:
            s = f"{mln(self.max)} {self.currency} gacha"
        else:
            return self.note or "kelishiladi"
        return f"{s} ({self.note})" if self.note else s


class Requirement(BaseModel):
    """Majburiy talab (knockout): aniq bajarilmasa nomzod rad etiladi."""
    id: str
    text: str
    ask: str = ""


class Topic(BaseModel):
    """Skrining mavzusi: agent nomzoddan bilib olishi kerak bo'lgan ma'lumot."""
    id: str
    ask: str


class Criterion(BaseModel):
    id: str
    title: str
    weight: float = Field(gt=0)
    rubric: str


TestKind = Literal["situational", "behavioral", "knowledge", "work_sample"]


class TestQuestion(BaseModel):
    id: str
    question: str
    ideal: str
    kind: TestKind = "situational"
    weight: float = Field(default=1.0, gt=0)


class Thresholds(BaseModel):
    shortlist: float = 70
    reserve: float = 55


class ExtFilter(BaseModel):
    """Onlayn test natijalari bo'yicha vakansiya filtri (Sozlamalar → Vakansiya)."""
    min_iq: int | None = Field(default=None, ge=50, le=200)   # Mensa IQ shundan past bo'lsa — rad
    personality: list[str] = []      # mos 16Personalities turlari: "ENTJ", "E", "xSTJ" (x — istalgan harf)
    note: str = ""                   # qo'shimcha qoida baholovchi uchun (erkin matn)


class Vacancy(BaseModel):
    slug: str
    title: str
    status: Literal["open", "paused", "closed"] = "open"
    playbook: str = ""                     # metodika qo'llanmasi (recruiter/skills/<nom>)
    aliases: list[str] = []
    location: str = ""
    schedule: str = ""
    salary: Salary = Salary()
    duties: list[str] = []
    conditions: list[str] = []
    description: str = ""
    must_have: list[Requirement] = []
    screening: list[Topic] = []
    criteria: list[Criterion]
    test: list[TestQuestion] = []
    test_weight: float = Field(default=0.3, ge=0, le=1)
    thresholds: Thresholds = Thresholds()
    ext_filter: ExtFilter = ExtFilter()

    @model_validator(mode="after")
    def _check(self) -> "Vacancy":
        if not self.criteria:
            raise ValueError(f"{self.slug}: kamida bitta baholash mezoni (criteria) kerak")
        for group, items in (("must_have", self.must_have), ("screening", self.screening),
                             ("criteria", self.criteria), ("test", self.test)):
            ids = [i.id for i in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"{self.slug}: '{group}' ichida takrorlangan id bor")
        if self.thresholds.reserve > self.thresholds.shortlist:
            raise ValueError(f"{self.slug}: thresholds.reserve shortlist'dan katta bo'lmasligi kerak")
        return self


class Interview(BaseModel):
    place: str = ""
    slots: str = ""
    what_to_bring: str = ""
    contact_person: str = "HR mutaxassisi"


class WorkingHours(BaseModel):
    start: str = "09:00"
    end: str = "20:00"


class Followup(BaseModel):
    after_hours: float = 24
    max_count: int = 1
    unresponsive_after_hours: float = 72


class ReplyTiming(BaseModel):
    debounce_seconds: float = 12
    typing_min_seconds: float = 2
    typing_max_seconds: float = 12


class Voice(BaseModel):
    # mirror — nomzod ovozli xabar yuborsa, ovoz bilan javob; always — har doim; never — faqat matn
    replies: Literal["mirror", "always", "never"] = "mirror"
    voice: str = "Kore"               # Gemini TTS ovozi (Kore, Sulafat, Aoede — ayol; Charon, Achird, Puck — erkak)
    # Rahbarga: mirror — rahbar ovoz yuborsa yoki "ovozli yubor" desa ovoz bilan; always — barcha javob va
    # xabarnomalar ovozli (matni ostida); never — faqat matn
    owner: Literal["mirror", "always", "never"] = "mirror"


# 3.2.0: agent kayfiyati (emotsiya) — har biri 0–100%, rahbar panelda slayder bilan sozlaydi
MOODS: dict[str, str] = {
    "quvnoq": "quvnoq", "samimiy": "samimiy", "mehribon": "mehribon", "hazilkash": "hazilkash",
    "xotirjam": "xotirjam", "juratli": "jur'atli", "hayajonli": "hayajonli", "jiddiy": "jiddiy",
    "rasmiy": "rasmiy", "jahldor": "jahldor", "xafa": "xafa", "gamgin": "g'amgin",
}
NEGATIVE_MOODS = ("jahldor", "xafa", "gamgin")


class Persona(BaseModel):
    """Agentning shaxsi: ismi, jinsi (ovoz va avatar shunga qarab) va kayfiyati."""
    name: str = ""
    gender: Literal["f", "m"] = "f"
    moods: dict[str, int] = {}
    look: dict = {}                 # 3.5.0: 3D ko'rinish (recruiter/looks.py)

    @model_validator(mode="after")
    def _clean(self):
        self.name = " ".join(str(self.name or "").split())[:40]
        self.look = _looks.clean(self.look)
        clean: dict[str, int] = {}
        for k, v in (self.moods or {}).items():
            if k in MOODS:
                try:
                    n = int(round(float(v)))
                except (TypeError, ValueError):
                    continue
                n = max(0, min(100, n))
                if n:
                    clean[k] = n
        self.moods = clean
        return self


class Link(BaseModel):
    """Nomzodga yuborish mumkin bo'lgan havola (IQ test, sayt, anketa)."""
    title: str = ""
    url: str


class ExtTest(BaseModel):
    """Nomzod o'zi topshiradigan onlayn test (natija — skrinshot yoki havola)."""
    id: str
    title: str
    url: str


DEFAULT_EXT_TESTS = [
    ExtTest(id="mensa_iq", title="Mensa IQ Challenge", url="https://www.mensa.org/mensa-iq-challenge/#test"),
    ExtTest(id="personality_16p", title="16Personalities", url="https://www.16personalities.com/uz"),
]
DEFAULT_FORM_MESSAGE = (
    "Kompaniyamizda ishga qabul anketa to'ldirishdan boshlanadi. Iltimos, ilova qilingan anketani to'ldirib, "
    "fayl yoki aniq rasm ko'rinishida yuboring. Anketa tajribangiz va sharoitlaringiz kompaniyamizga va siz "
    "tanlagan lavozimga mos kelishini aniqlash uchun kerak.")
DEFAULT_TESTS_MESSAGE = (
    "Keyingi qadam — ikkita qisqa onlayn test. Ularda to'g'ri yoki noto'g'ri javob yo'q: fikrlash uslubingiz va "
    "shaxsiyat turingiz jamoamizga va siz tanlagan lavozimga qanchalik mos kelishini tushunishga yordam beradi. "
    "Testdan o'tgach, natija sahifasining skrinshotini yoki havolasini yuboring.")
DEFAULT_HONESTY_MESSAGE = (
    "Testlar va savollarga o'zingiz javob bering: boshqa odam yoki sun'iy intellekt (ChatGPT va shu kabilar) "
    "yordamisiz. Natijalar yuzma-yuz suhbatda qayta tekshiriladi, noto'g'ri ma'lumot esa arizani ko'rib chiqmaslikka "
    "sabab bo'ladi. Bu barcha nomzodlarni adolatli, bir xil sharoitda saralash uchun kerak.")
DEFAULT_CALL_TEXT = ("Hozircha savollarni shu yerda, yozishmada davom ettiramiz. Kerak bo'lsa, o'zimiz qo'ng'iroq "
                     "qilamiz.")


class Screening(BaseModel):
    """Nomzod bilan ishlash tartibi: API tejash, anketa, onlayn testlar, eslatma qo'ng'iroq (Sozlamalar)."""
    text_first: bool = True           # dastlabki saralash faqat matnda: ovozli javob yo'q (API tejash)
    incoming_calls: Literal["all", "after_screening", "never"] = "after_screening"
    # Bosqichlar tartibi: form_first — anketa → onlayn testlar → birlamchi savollar (2.4.0 dagidek);
    # filters_first — birlamchi savollar (majburiy talablar) → onlayn testlar (IQ, shaxsiyat) → anketa
    order: Literal["form_first", "filters_first"] = "form_first"
    call_text: str = DEFAULT_CALL_TEXT  # ko'tarilmagan qo'ng'iroqdan keyin bir marta yoziladigan xabar
    form_enabled: bool = True
    form_file: str = ""               # config/forms/ ichidagi fayl (Sozlamalarda yuklanadi)
    form_message: str = DEFAULT_FORM_MESSAGE
    # 3.6.0: online — nomzodga shaxsiy havola (savollar birma-bir, tizim Word anketa tuzadi va baholaydi);
    # file — eski usul (Word fayl yuboriladi). Ochiq manzil (tunnel) bo'lmasa, online o'rniga fayl ishlatiladi.
    form_mode: Literal["online", "file"] = "online"
    form_sections_off: list[str] = []   # onlayn anketada o'chirilgan bo'limlar (anketa.SECTION_IDS)
    tests_enabled: bool = True
    tests: list[ExtTest] = DEFAULT_EXT_TESTS
    tests_message: str = DEFAULT_TESTS_MESSAGE
    reminder_call: bool = True
    reminder_after_hours: float = Field(default=48, ge=1, le=720)
    reminder_stages: list[str] = ["testing", "shortlisted", "reserve", "interview"]
    offtopic_limit: int = Field(default=2, ge=1, le=10)
    ignore_unsuitable: bool = True    # rad etilganlar xabari o'qilmaydi va javob berilmaydi
    # 2.6.0: halol saralash — muddatlar, intizom belgilari, halollik nazorati, bosh HR bilan suhbat
    deadlines: bool = True            # anketa va onlayn testlar uchun aniq muddat kelishiladi
    deadline_hours: float = Field(default=6, ge=1, le=6)      # odatiy muddat (6 soatdan oshmaydi)
    deadline_max_days: int = Field(default=3, ge=1, le=3)     # sababli hollarda eng uzoq muddat
    punctual_bonus: float = Field(default=2, ge=0, le=10)     # muddatida bajargan nomzodga qo'shimcha ball
    late_penalty: float = Field(default=5, ge=0, le=20)       # va'daga xilof (muddat o'tdi) — ayriladigan ball
    honesty_check: bool = True        # AI bilan yechish va yolg'on ma'lumot belgilarini tekshirish
    honesty_message: str = DEFAULT_HONESTY_MESSAGE
    head_hr_name: str = ""            # bosh HR menejeri (oflayn suhbat uchun saralanganlar unga yuboriladi)
    head_hr_contact: str = ""         # @username, +998... yoki Telegram ID; bo'sh — rahbar(lar)ga
    interview_reminder: bool = True   # suhbatdan 1 kun oldin nomzod va bosh HR'ga eslatma

    @model_validator(mode="after")
    def _check(self) -> "Screening":
        ids = [t.id for t in self.tests]
        if len(ids) != len(set(ids)):
            raise ValueError("screening.tests ichida takrorlangan id bor")
        return self


class Company(BaseModel):
    name: str
    industry: str = ""                # soha
    about: str = ""
    address: str = ""                 # yagona manzil; boshqa matnlarda {address} deb yoziladi
    contacts: str = ""
    office_hours: str = ""            # ofis ish vaqti (nomzodga aytish uchun), masalan "Dushanba–Shanba, 09:00–18:00"
    links: list[Link] = []
    language: Literal["uz", "ru", "en"] = "uz"   # nomzod tili noma'lum bo'lganda birinchi xabar tili
    agent_role: str = "HR bo'limining AI-yordamchisi"
    greeting: str = ""
    tone: str = ""
    response_sla: str = "1–2 ish kuni"
    policies: list[str] = []          # ish tartibi: rahbar ko'rsatmalari (agent har suhbatda amal qiladi)
    notify_rejected: bool = False     # rad etilganlarga muloyim javob yuborish
    reject_after_hours: float = 20    # baholashdan qancha vaqt o'tib (ish vaqtida)
    common_must_have: list[Requirement] = []
    common_screening: list[Topic] = []
    interview: Interview = Interview()
    working_hours: WorkingHours = WorkingHours()
    utc_offset_hours: float = 5
    phone_country_code: str = "998"
    followup: Followup = Followup()
    reply_timing: ReplyTiming = ReplyTiming()
    voice: Voice = Voice()
    persona: Persona = Persona()      # 3.2.0
    max_agent_turns: int = 30
    screening: Screening = Screening()


class Sources(BaseModel):
    monitor_chats: list[str | int] = []
    keywords: list[str] = ["ish qidir", "ish kerak", "ishga kiraman", "rezyume", "rezume", "ishu rabotu",
                           "ishchu rabotu", "tajribam", "opyt raboty", "#ishqidiraman"]
    min_match_score: int = 60
    auto_outreach: bool = False
    daily_outreach_limit: int = 15
    outreach_interval_seconds: list[float] = [120, 300]
    allow_phone_outreach: bool = False
    post_chats: list[str | int] = []
    daily_report_time: str = "09:00"
    # 2.6.0: faol e'lon kanallarini topish, adminlar bilan joylashni kelishish (har bir kanal — rahbar tasdig'idan keyin)
    ad_placement: bool = True
    ad_queries: list[str] = []          # bo'sh — vakansiya nomlaridan va "ish e'lonlari" so'zlaridan tuziladi
    ad_min_members: int = Field(500, ge=0, le=10_000_000)
    ad_daily_contacts: int = Field(5, ge=0, le=20)


class AppConfig(BaseModel):
    company: Company
    vacancies: dict[str, Vacancy]
    sources: Sources = Sources()
    knowledge: str = ""                 # knowledge/*.md|*.txt — nomzod savollariga javob uchun faktlar
    knowledge_files: list[str] = []

    def vacancy(self, slug: str | None) -> Vacancy | None:
        return self.vacancies.get(slug) if slug else None

    def open_vacancies(self) -> list[Vacancy]:
        return [v for v in self.vacancies.values() if v.status == "open"]

    def must_haves(self, v: Vacancy) -> list[Requirement]:
        return [*self.company.common_must_have, *v.must_have]

    def topics(self, v: Vacancy) -> list[Topic]:
        return [*self.company.common_screening, *v.screening]


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: YAML obyekt (kalit: qiymat) bo'lishi kerak")
    return data


def load_config(config_dir: Path, *, allow_empty: bool = False) -> AppConfig:
    company = Company(**_read_yaml(config_dir / "company.yaml"))
    vacancies: dict[str, Vacancy] = {}
    for path in sorted((config_dir / "vacancies").glob("*.yaml")):
        try:
            v = Vacancy(**_read_yaml(path))
        except Exception as e:  # noqa: BLE001 — fayl nomi bilan aniq xabar beramiz
            raise ValueError(f"Vakansiya fayli xato: {path.name}: {e}") from e
        if v.slug in vacancies:
            raise ValueError(f"Takrorlangan vakansiya slug: {v.slug}")
        vacancies[v.slug] = v
    if not vacancies and not allow_empty:
        raise ValueError("Vakansiyalar yo'q. Sozlash ustasi orqali qo'shing: python -m recruiter setup")
    src_path = config_dir / "sources.yaml"
    sources = Sources(**_read_yaml(src_path)) if src_path.exists() else Sources()
    knowledge, files = read_knowledge(config_dir / "knowledge")
    return AppConfig(company=company, vacancies=vacancies, sources=sources, knowledge=knowledge,
                     knowledge_files=files)


KNOWLEDGE_LIMIT = 40_000  # belgi; undan ko'pi promptni qimmatlashtiradi


def read_knowledge(folder: Path) -> tuple[str, list[str]]:
    """'_' bilan boshlanmagan .md/.txt fayllarni bitta matnga yig'adi (namuna fayllar e'tiborsiz)."""
    if not folder.is_dir():
        return "", []
    parts, names = [], []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in (".md", ".txt") or path.name.startswith("_"):
            continue
        text = path.read_text(encoding="utf-8").strip()
        if text:
            parts.append(f"### {path.stem}\n{text}")
            names.append(path.name)
    joined = "\n\n".join(parts)
    if len(joined) > KNOWLEDGE_LIMIT:
        raise ValueError(f"knowledge papkasi juda katta ({len(joined)} belgi > {KNOWLEDGE_LIMIT}). Qisqartiring.")
    return joined, names
