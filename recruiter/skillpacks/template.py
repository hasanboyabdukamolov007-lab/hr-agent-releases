"""2.9.0: shablon rejimi — AI'siz, qat'iy qoidalar bo'yicha ishlaydigan skill (`template.yaml`).

Shablon nima qiladi: savollarni birma-bir beradi → javobni turi bo'yicha tekshiradi → (ixtiyoriy) o'rnatilgan
kalkulyatorni ishlatadi → hujjat yaratadi (DOCX, XLSX, Markdown yoki SVG) → AI ilovasi uchun tayyor prompt tuzadi.

Halol chegara: shablon yangi g'oya o'ylab topmaydi va rasm chizmaydi. U o'lcham hisoblaydi, TZ/anketa/taklif/
bayonnoma yozadi, fayl talablarini tekshiradi — ya'ni qoidaga asoslangan ishlarni qiladi.

Matn maydonlari bitta qator (o'zbek lotin) yoki tillar bo'yicha lug'at: {uz, uz_cyrl, ru, en}. uz_cyrl berilmasa
o'zbek lotin matni avtomatik kirillga o'giriladi.

Hech qanday kod ishga tushirilmaydi: kalkulyatorlar — shu faylda yozilgan tayyor funksiyalar (nomi bilan
tanlanadi), formula yoki eval yo'q.
"""
from __future__ import annotations

import io
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..textutil import normalize_phone, to_cyrillic, to_latin
from . import SkillError

LANGS = ("uz", "uz_cyrl", "ru", "en")
Text = str | dict[str, str]
QType = Literal["text", "long", "number", "choice", "phone", "email", "date", "size", "yesno"]
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_QUESTIONS = 40


def tr(text: Text | None, lang: str) -> str:
    """Matnni tanlangan tilda qaytaradi (yo'q bo'lsa — o'zbek lotin, uz_cyrl — avtomatik)."""
    if text is None:
        return ""
    if isinstance(text, str):
        return to_cyrillic(text) if lang == "uz_cyrl" else text
    if lang in text and text[lang]:
        return text[lang]
    if lang == "uz_cyrl" and text.get("uz"):
        return to_cyrillic(text["uz"])
    return text.get("uz") or next(iter(text.values()), "")


def _check_text(v: Any) -> Any:
    if isinstance(v, dict):
        v = {k: str(s) for k, s in v.items() if k in LANGS and str(s).strip()}
        if "uz" not in v:
            raise ValueError("matnda «uz» (o'zbek lotin) bo'lsin")
    elif v is not None and not isinstance(v, str):
        v = str(v)
    return v


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str
    label: Text
    data: dict[str, float | int | str] = {}     # kalkulyator uchun (masalan, standart o'lcham)

    _t = field_validator("label", mode="before")(lambda cls, v: _check_text(v))


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    ask: Text
    type: QType = "text"
    required: bool = True
    options: list[Option] = []
    min: float | None = None
    max: float | None = None
    unit: str = ""
    hint: Text | None = None
    when: dict[str, str | list[str]] = {}      # oldingi javobga bog'liq: {savol_id: qiymat yoki [qiymatlar]}

    _t = field_validator("ask", "hint", mode="before")(lambda cls, v: _check_text(v))

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not ID_RE.match(v):
            raise ValueError("id: kichik lotin harf, raqam va _ (harf bilan boshlansin)")
        return v

    @model_validator(mode="after")
    def _opts(self):
        if self.type == "choice" and not self.options:
            raise ValueError(f"{self.id}: choice savolda options bo'lsin")
        return self


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    heading: Text | None = None
    text: Text | None = None                   # {o'rinbosarlar} bilan
    rows: list[list[Text]] = []                # jadval: [[sarlavha, qiymat], …]
    when: dict[str, str | list[str]] = {}

    _t = field_validator("heading", "text", mode="before")(lambda cls, v: _check_text(v))

    @field_validator("rows", mode="before")
    @classmethod
    def _rows(cls, v):
        return [[_check_text(c) for c in row] for row in v]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["docx", "xlsx", "md", "svg"] = "docx"
    filename: str = "{title}-{date}"
    title: Text | None = None
    sections: list[Section] = []

    _t = field_validator("title", mode="before")(lambda cls, v: _check_text(v))


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Text
    audience: Literal["client", "manager", "both"] = "client"
    use_in_chat: Literal["no_ai", "always", "never"] = "no_ai"
    record: Literal["lead", "order", "booking", "task", "complaint", "request"] = "request"
    intro: Text | None = None
    outro: Text | None = None
    questions: list[Question] = Field(min_length=1, max_length=MAX_QUESTIONS)
    calc: str | None = None
    document: Document = Document()
    prompt: Text | None = None                 # AI ilovasi uchun prompt ({o'rinbosarlar} bilan)

    _t = field_validator("title", "intro", "outro", "prompt", mode="before")(lambda cls, v: _check_text(v))

    @model_validator(mode="after")
    def _check(self):
        ids = [q.id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError("savol id'lari takrorlanmasin")
        for i, q in enumerate(self.questions):
            for dep in q.when:
                if dep not in ids[:i]:
                    raise ValueError(f"{q.id}.when: «{dep}» oldingi savollar orasida yo'q")
        if self.calc and self.calc not in CALCULATORS:
            raise ValueError(f"calc: «{self.calc}» yo'q. Mavjudlari: {', '.join(CALCULATORS)}")
        return self

    def in_chat(self) -> bool:
        return self.audience in ("client", "both") and self.use_in_chat != "never"


def parse_template(text: str) -> Template:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise SkillError(f"template.yaml o'qilmadi: {e}") from e
    if not isinstance(data, dict):
        raise SkillError("template.yaml «kalit: qiymat» ko'rinishida bo'lsin")
    try:
        return Template(**data)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(x) for x in first.get("loc", ()))
        raise SkillError(f"template.yaml: {where} — {first.get('msg')}") from e


def load_template(folder: Path) -> Template | None:
    for n in ("template.yaml", "template.yml"):
        p = Path(folder) / n
        if p.is_file():
            return parse_template(p.read_text(encoding="utf-8"))
    return None


# ============================================================================ savollar oqimi
def _match(cond: dict[str, str | list[str]], answers: dict) -> bool:
    for k, want in cond.items():
        got = answers.get(k)
        if got is None:
            return False
        want = want if isinstance(want, list) else [want]
        if str(got) not in [str(w) for w in want]:
            return False
    return True


def active_questions(t: Template, answers: dict) -> list[Question]:
    return [q for q in t.questions if _match(q.when, answers)]


def possible_total(t: Template, answers: dict) -> int:
    """Taraqqiyot uchun savollar soni: javobi hali noma'lum shartlarni «bo'lishi mumkin» deb sanaydi —
    shunda «2/9» kabi son faqat kamayadi (oshib ketib, chalg'itmaydi)."""
    n = 0
    for q in t.questions:
        known = {k: v for k, v in q.when.items() if k in answers}
        if _match(known, answers) if known else True:
            n += 1
    return n


def next_question(t: Template, answers: dict) -> Question | None:
    for q in active_questions(t, answers):
        if q.id not in answers:
            return q
    return None


# ============================================================================ javobni tekshirish
MSG = {
    "required": {"uz": "Bu savolga javob kerak.", "ru": "Нужен ответ на этот вопрос.",
                 "en": "This question needs an answer."},
    "number": {"uz": "Raqam yozing (masalan: 120).", "ru": "Напишите число (например: 120).",
               "en": "Please type a number (for example: 120)."},
    "min": {"uz": "Kamida {v} bo'lsin.", "ru": "Не меньше {v}.", "en": "It should be at least {v}."},
    "max": {"uz": "Ko'pi bilan {v} bo'lsin.", "ru": "Не больше {v}.", "en": "It should be at most {v}."},
    "choice": {"uz": "Ro'yxatdan raqamini yoki nomini yozing.", "ru": "Напишите номер или название из списка.",
               "en": "Type the number or the name from the list."},
    "phone": {"uz": "Telefon raqamini to'liq yozing (masalan: +998 90 123 45 67).",
              "ru": "Напишите номер телефона полностью (например: +998 90 123 45 67).",
              "en": "Please type the full phone number (for example: +998 90 123 45 67)."},
    "email": {"uz": "Email manzilni to'g'ri yozing (masalan: ism@kompaniya.uz).",
              "ru": "Напишите email правильно (например: name@company.uz).",
              "en": "Please type a valid email (for example: name@company.com)."},
    "date": {"uz": "Sanani kun.oy.yil ko'rinishida yozing (masalan: 25.12.2026).",
             "ru": "Напишите дату как день.месяц.год (например: 25.12.2026).",
             "en": "Type the date as day.month.year (for example: 25.12.2026)."},
    "size": {"uz": "O'lchamni eni×bo'yi ko'rinishida yozing (masalan: 90x50 mm yoki 6x3 m).",
             "ru": "Напишите размер как ширина×высота (например: 90x50 мм или 6x3 м).",
             "en": "Type the size as width×height (for example: 90x50 mm or 6x3 m)."},
    "yesno": {"uz": "«Ha» yoki «Yo'q» deb yozing.", "ru": "Напишите «Да» или «Нет».",
              "en": "Please answer «Yes» or «No»."},
    "long": {"uz": "Matn juda uzun, qisqaroq yozing.", "ru": "Слишком длинно, напишите короче.",
             "en": "That's too long, please make it shorter."},
}


def msg(key: str, lang: str, **kw) -> str:
    return tr(MSG[key], lang).format(**kw)


class Invalid(ValueError):
    def __init__(self, key: str, **kw):
        super().__init__(key)
        self.key, self.kw = key, kw

    def text(self, lang: str) -> str:
        return msg(self.key, lang, **self.kw)


SKIP_WORDS = {"-", "—", "otkazish", "o'tkazish", "skip", "пропустить", "propustit", "keyin", "yoq", "yo'q", "нет"}
YES = {"ha", "xa", "ha.", "yes", "y", "da", "да", "ок", "ok", "1", "albatta", "конечно", "хорошо", "xo'p", "xop"}
NO = {"yo'q", "yoq", "yuq", "no", "n", "нет", "net", "2", "kerak emas", "не надо"}
_NUM = re.compile(r"[-+]?\d+(?:[.,]\d+)?")
_UNIT_MM = {"mm": 1, "мм": 1, "sm": 10, "cm": 10, "см": 10, "m": 1000, "м": 1000, "metr": 1000, "metr.": 1000}


def _num(s: str) -> float | None:
    m = _NUM.search(s.replace(" ", "").replace(" ", ""))
    return float(m.group().replace(",", ".")) if m else None


def _fmt_num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}".rstrip("0").rstrip(".")


def parse_size(raw: str) -> tuple[float, float] | None:
    """«90x50», «90×50 mm», «6 x 3 m», «600*300 sm» → (eni_mm, bo'yi_mm)."""
    s = raw.lower().replace(",", ".").replace("х", "x").replace("×", "x").replace("*", "x")
    m = re.search(r"(\d+(?:\.\d+)?)\s*([a-zа-я.]*)\s*x\s*(\d+(?:\.\d+)?)\s*([a-zа-я.]*)", s)
    if not m:
        return None
    unit = m.group(4) or m.group(2) or "mm"
    k = _UNIT_MM.get(unit.strip("."), _UNIT_MM.get(unit))
    if k is None:
        k = 1
    w, h = float(m.group(1)) * k, float(m.group(3)) * k
    if w <= 0 or h <= 0:
        return None
    return w, h


_REL_DAYS = {"bugun": 0, "сегодня": 0, "segodnya": 0, "today": 0, "ertaga": 1, "завтра": 1, "zavtra": 1,
             "tomorrow": 1, "indinga": 2, "indin": 2, "послезавтра": 2, "poslezavtra": 2}
_MONTHS = {
    1: ("yanvar", "январ", "jan"), 2: ("fevral", "феврал", "feb"), 3: ("mart", "март", "mar"),
    4: ("aprel", "апрел", "apr"), 5: ("may", "мая", "май"), 6: ("iyun", "июн", "jun"), 7: ("iyul", "июл", "jul"),
    8: ("avgust", "август", "aug"), 9: ("sentabr", "сентябр", "sep"), 10: ("oktabr", "октябр", "oct"),
    11: ("noyabr", "ноябр", "nov"), 12: ("dekabr", "декабр", "dec"),
}


def parse_date(raw: str, today: date | None = None) -> date | None:
    """«25.12.2026», «2026-12-25», «25.12», «25 dekabr», «ertaga», «3 kundan keyin» → sana."""
    s = raw.strip().lower()
    today = today or date.today()
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    word = s.strip(" .!")
    if word in _REL_DAYS:
        return today + timedelta(days=_REL_DAYS[word])
    m = re.fullmatch(r"(\d{1,3})\s*(kun|kundan|дн|день|дня|дней|days?)\b.*", word)
    if m:
        return today + timedelta(days=int(m.group(1)))
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})", word)
    day = month = None
    if m:
        day, month = int(m.group(1)), int(m.group(2))
    else:
        m = re.fullmatch(r"(\d{1,2})[\s-]*([a-zа-яё']+)\.?(?:\s+(\d{4}))?", word)
        if m:
            day = int(m.group(1))
            month = next((k for k, names in _MONTHS.items() if any(m.group(2).startswith(n) for n in names)), None)
            if m.group(3) and month:
                try:
                    return date(int(m.group(3)), month, day)
                except ValueError:
                    return None
    if day and month:
        try:
            d = date(today.year, month, day)
        except ValueError:
            return None
        return d if d >= today else d.replace(year=today.year + 1)
    return None


_STOP = {"yoki", "uchun", "bilan", "kerak", "менга", "нужно", "или", "для", "with", "need", "and", "the", "boshqa",
         "другое", "other"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) >= 4 and w not in _STOP}


def validate(q: Question, raw: str, lang: str = "uz", *, country_code: str = "998") -> Any:
    """Xom javob → saqlanadigan qiymat. Noto'g'ri bo'lsa Invalid. O'tkazib yuborilsa — "" (faqat ixtiyoriyda)."""
    s = (raw or "").strip()
    if not s or (not q.required and to_latin(s).strip(" .!") in SKIP_WORDS and q.type not in ("yesno", "choice")):
        if q.required:
            raise Invalid("required")
        return ""
    if q.type == "text":
        if len(s) > 500:
            raise Invalid("long")
        return s
    if q.type == "long":
        if len(s) > 3000:
            raise Invalid("long")
        return s
    if q.type == "number":
        v = _num(s)
        if v is None:
            raise Invalid("number")
        if q.min is not None and v < q.min:
            raise Invalid("min", v=_fmt_num(q.min))
        if q.max is not None and v > q.max:
            raise Invalid("max", v=_fmt_num(q.max))
        return v
    if q.type == "choice":
        low = to_latin(s).strip(" .)!")
        if low.isdigit() and 1 <= int(low) <= len(q.options):
            return q.options[int(low) - 1].value
        for o in q.options:
            names = {to_latin(o.value)} | {to_latin(tr(o.label, lg)) for lg in LANGS}
            if low in names:
                return o.value
        hits = [o for o in q.options if any(low and low in n for n in
                                            {to_latin(tr(o.label, lg)) for lg in LANGS})]
        if len(hits) == 1:
            return hits[0].value
        # «Instagram post» → «Ijtimoiy tarmoq uchun post»: bitta variant bilan umumiy so'z bo'lsa, o'shani olamiz
        said = _words(low)
        hits = [o for o in q.options if said & set().union(*(_words(to_latin(tr(o.label, lg))) for lg in LANGS),
                                                           _words(to_latin(o.value)))]
        if len(hits) == 1:
            return hits[0].value
        if not q.required and low in SKIP_WORDS:
            return ""
        raise Invalid("choice")
    if q.type == "phone":
        v = normalize_phone(s, country_code)
        if not v:
            raise Invalid("phone")
        return v
    if q.type == "email":
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", s):
            raise Invalid("email")
        return s.lower()
    if q.type == "date":
        d = parse_date(s)
        if d is None:
            raise Invalid("date")
        return d.isoformat()
    if q.type == "size":
        wh = parse_size(s)
        if wh is None:
            raise Invalid("size")
        for v in wh:
            if q.min is not None and v < q.min:
                raise Invalid("min", v=f"{_fmt_num(q.min)} mm")
            if q.max is not None and v > q.max:
                raise Invalid("max", v=f"{_fmt_num(q.max)} mm")
        return f"{_fmt_num(wh[0])}x{_fmt_num(wh[1])}"
    if q.type == "yesno":
        low = to_latin(s).strip(" .!")
        if low in {"-", "—"}:      # «-» — «yo'q» deb tushunamiz (o'tkazib yuborish odati)
            return "" if not q.required else "no"
        if low in {to_latin(x) for x in YES}:
            return "yes"
        if low in {to_latin(x) for x in NO}:
            return "no"
        if not q.required and low in SKIP_WORDS:
            return ""
        raise Invalid("yesno")
    return s


def question_text(q: Question, lang: str, n: int | None = None, total: int | None = None) -> str:
    head = f"({n}/{total}) " if n and total else ""
    lines = [head + tr(q.ask, lang)]
    if q.type == "choice":
        lines += [f"{i}. {tr(o.label, lang)}" for i, o in enumerate(q.options, 1)]
    if q.hint:
        lines.append(tr(q.hint, lang))
    elif q.type == "yesno":
        lines.append({"ru": "(Да / Нет)", "en": "(Yes / No)"}.get(lang, tr("(Ha / Yo'q)", lang)))
    if not q.required:
        lines.append({"ru": "Можно пропустить: напишите «-».", "en": "You can skip it: type «-»."}.get(
            lang, tr("O'tkazib yuborish mumkin: «-» deb yozing.", lang)))
    return "\n".join(lines)


def display(q: Question, value: Any, lang: str) -> str:
    """Saqlangan qiymat → hujjatda ko'rinadigan matn."""
    if value in ("", None):
        return "—"
    if q.type == "choice":
        for o in q.options:
            if o.value == value:
                return tr(o.label, lang)
    if q.type == "yesno":
        return {"yes": {"uz": "Ha", "ru": "Да", "en": "Yes"}, "no": {"uz": "Yo'q", "ru": "Нет", "en": "No"}}[
            value].get(lang if lang != "uz_cyrl" else "uz", "Ha") if lang != "uz_cyrl" else to_cyrillic(
            {"yes": "Ha", "no": "Yo'q"}[value])
    if q.type == "number":
        return _fmt_num(float(value)) + (f" {q.unit}" if q.unit else "")
    if q.type == "size":
        return str(value).replace("x", " × ") + " mm"
    if q.type == "date":
        try:
            return date.fromisoformat(value).strftime("%d.%m.%Y")
        except ValueError:
            return str(value)
    return str(value)


def validate_all(t: Template, raw: dict[str, Any], lang: str = "uz", *, country_code: str = "998") -> tuple[
        dict, dict[str, str]]:
    """Paneldagi forma: barcha javoblar bir yo'la. → (qiymatlar, xatolar {savol_id: matn})."""
    answers: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for q in t.questions:
        if not _match(q.when, answers):
            continue
        try:
            answers[q.id] = validate(q, str(raw.get(q.id, "") or ""), lang, country_code=country_code)
        except Invalid as e:
            errors[q.id] = e.text(lang)
    return answers, errors


# ============================================================================ kalkulyatorlar
# Chop etish uchun standart o'lchamlar: (eni_mm, bo'yi_mm, tavsiya DPI, vylet_mm, xavfsiz_zona_mm)
PRINT_PRESETS: dict[str, tuple[float, float, int, float, float]] = {
    "vizitka": (90, 50, 300, 2, 3),
    "flayer_a5": (148, 210, 300, 2, 4),
    "flayer_a4": (210, 297, 300, 3, 5),
    "plakat_a2": (420, 594, 200, 3, 10),
    "rollup": (850, 2000, 120, 5, 30),
    "banner": (3000, 1000, 72, 30, 50),
    "lightboks": (1000, 700, 150, 10, 30),
    "billbord": (6000, 3000, 30, 50, 150),
}
# Ko'rish masofasi bo'yicha tavsiya DPI (yaqin — qo'lda, o'rta — xona/vitrina, uzoq — ko'cha)
DISTANCE_DPI = {"near": 300, "mid": 150, "far": 72, "very_far": 30}


def calc_print_size(a: dict) -> dict:
    """Maket o'lchami: mm ↔ px, vylet (bleed) va xavfsiz zona bilan to'liq hajm."""
    preset = PRINT_PRESETS.get(str(a.get("product", "")))
    if a.get("size"):
        w, h = (float(x) for x in str(a["size"]).split("x"))
    elif preset:
        w, h = preset[0], preset[1]
    else:
        w, h = float(a.get("width_mm") or 0), float(a.get("height_mm") or 0)
    if w <= 0 or h <= 0:
        return {}
    dpi = int(a.get("dpi") or 0) or (DISTANCE_DPI.get(str(a.get("distance", ""))) if a.get("distance") else 0) \
        or (preset[2] if preset else (300 if max(w, h) <= 600 else 150 if max(w, h) <= 2000 else 72))
    bleed = float(a.get("bleed_mm") if a.get("bleed_mm") not in (None, "") else (preset[3] if preset else
                                                                                  (3 if max(w, h) <= 600 else 10)))
    safe = float(preset[4] if preset else max(3.0, round(min(w, h) * 0.04)))
    px = lambda mm: int(round(mm / 25.4 * dpi))  # noqa: E731
    fw, fh = w + 2 * bleed, h + 2 * bleed
    out = {
        "width_mm": _fmt_num(w), "height_mm": _fmt_num(h), "dpi": dpi, "bleed_mm": _fmt_num(bleed),
        "safe_mm": _fmt_num(safe), "width_px": px(w), "height_px": px(h), "full_width_mm": _fmt_num(fw),
        "full_height_mm": _fmt_num(fh), "full_width_px": px(fw), "full_height_px": px(fh),
        "safe_width_mm": _fmt_num(w - 2 * safe), "safe_height_mm": _fmt_num(h - 2 * safe),
        "area_m2": f"{w * h / 1e6:.2f}".rstrip("0").rstrip("."),
        "megapixels": f"{px(fw) * px(fh) / 1e6:.1f}",
    }
    out["color"] = "CMYK" if str(a.get("print_method", "")) in ("ofset", "offset", "") else "RGB/CMYK"
    return out


def calc_offer_total(a: dict) -> dict:
    """Tijorat taklifi: miqdor × narx, chegirma va QQS bilan jami."""
    qty = float(a.get("quantity") or 0)
    price = float(a.get("unit_price") or 0)
    disc = float(a.get("discount_pct") or 0)
    vat = float(a.get("vat_pct") or 0)
    sub = qty * price
    after = sub * (1 - disc / 100)
    vat_sum = after * vat / 100
    money = lambda v: f"{v:,.2f}".replace(",", " ").replace(".00", "")  # noqa: E731
    return {"subtotal": money(sub), "discount_sum": money(sub - after), "vat_sum": money(vat_sum),
            "total": money(after + vat_sum)}


CALCULATORS: dict[str, Callable[[dict], dict]] = {
    "print_size": calc_print_size,
    "offer_total": calc_offer_total,
}


def run_calc(t: Template, answers: dict) -> dict:
    if not t.calc:
        return {}
    try:
        return CALCULATORS[t.calc](answers)
    except (ValueError, TypeError, ZeroDivisionError):
        return {}


# ============================================================================ o'rinbosarlar va hujjat
_PH = re.compile(r"\{([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)?)\}")


def context(t: Template, answers: dict, lang: str, *, company: str = "", calc: dict | None = None) -> dict[str, str]:
    ctx = {q.id: display(q, answers.get(q.id, ""), lang) for q in t.questions}
    ctx.update({"date": date.today().strftime("%d.%m.%Y"), "company": company or "—", "title": tr(t.title, lang)})
    for k, v in (calc if calc is not None else run_calc(t, answers)).items():
        ctx[f"calc.{k}"] = str(v)
    return ctx


def fill(text: str, ctx: dict[str, str]) -> str:
    out = _PH.sub(lambda m: ctx.get(m.group(1), "—"), text or "")
    # «{quantity} {unit}» — birlik bo'sh bo'lsa «1000 —» emas, «1000» chiqsin
    if (text or "").rstrip().endswith("}") and out.endswith(" —") and out.strip() != "—":
        out = out[:-2].rstrip()
    return out


def _sections(t: Template, answers: dict, lang: str, ctx: dict) -> list[dict]:
    secs = t.document.sections or [Section(rows=[[q.ask, "{" + q.id + "}"] for q in t.questions])]
    out = []
    for s in secs:
        if not _match(s.when, answers):
            continue
        rows = [[fill(tr(c, lang), ctx) for c in r] for r in s.rows]
        rows = [r for r in rows if not (len(r) >= 2 and r[-1] == "—" and not any(c != "—" for c in r[1:]))]
        text = fill(tr(s.text, lang), ctx)
        if not rows and text.strip() in ("", "—") and (s.rows or s.text):
            continue                                   # faqat bo'sh javobdan iborat bo'lim ko'rsatilmaydi
        out.append({"heading": fill(tr(s.heading, lang), ctx), "text": "" if text.strip() == "—" else text,
                    "rows": rows})
    return out


def filename(t: Template, answers: dict, ctx: dict) -> str:
    """Fayl nomi har doim lotin o'zbekcha kontekstdan (Windows va pochtada muammosiz)."""
    base = fill(t.document.filename, ctx).replace("—", "")
    base = re.sub(r"[^\w\-. ]+", "", base, flags=re.U).strip(" .-")
    base = re.sub(r"\s+", "-", base)[:80] or "hujjat"
    return f"{base}.{t.document.format}"


def render(t: Template, answers: dict, lang: str = "uz", *, company: str = "") -> tuple[str, bytes, dict]:
    """→ (fayl nomi, baytlar, kontekst). Format: docx | xlsx | md | svg."""
    calc = run_calc(t, answers)
    ctx = context(t, answers, lang, company=company, calc=calc)
    title = fill(tr(t.document.title or t.title, lang), ctx)
    secs = _sections(t, answers, lang, ctx)
    fmt = t.document.format
    if fmt == "md":
        data = _md(title, secs).encode("utf-8")
    elif fmt == "docx":
        data = _docx(title, secs, company)
    elif fmt == "xlsx":
        data = _xlsx(title, secs)
    else:
        data = print_scheme_svg(calc, title).encode("utf-8") if t.calc == "print_size" else _svg_text(title, secs)
    name_ctx = ctx if lang == "uz" else context(t, answers, "uz", company=company, calc=calc)
    return filename(t, answers, name_ctx), data, ctx


def build_prompt(t: Template, answers: dict, lang: str = "uz", *, company: str = "") -> str:
    """AI ilovasi (ChatGPT, Claude, Gemini) uchun tayyor prompt. Shablonda prompt bo'lmasa — javoblardan tuziladi."""
    ctx = context(t, answers, lang, company=company)
    if t.prompt:
        text = fill(tr(t.prompt, lang), ctx)
        return "\n".join(ln for ln in text.split("\n") if not re.search(r":\s*—\s*$", ln)).strip()
    lines = [tr(t.title, lang), ""]
    for q in active_questions(t, answers):
        lines.append(f"- {tr(q.ask, lang)} {ctx.get(q.id, '—')}")
    return "\n".join(lines).strip()


def summary(t: Template, answers: dict, lang: str, *, company: str = "") -> str:
    """Qisqa natija (chat va rahbar xabari uchun): hujjat jadvalidagi «nom: qiymat» qatorlari."""
    ctx = context(t, answers, lang, company=company)
    lines = []
    for sec in _sections(t, answers, lang, ctx):
        for r in sec["rows"]:
            vals = [c for c in r[1:] if c and c != "—"]
            if r and vals:
                lines.append(f"• {r[0].rstrip(':')}: {' · '.join(vals)}")
    if lines:
        return "\n".join(lines)
    return "\n".join(f"• {tr(q.ask, lang).rstrip('?: ')}: {ctx[q.id]}" for q in active_questions(t, answers)
                     if ctx.get(q.id, "—") != "—")


def _md(title: str, secs: list[dict]) -> str:
    out = [f"# {title}", ""]
    for s in secs:
        if s["heading"]:
            out += [f"## {s['heading']}", ""]
        if s["text"]:
            out += [s["text"], ""]
        if s["rows"]:
            for r in s["rows"]:
                out.append(f"- **{r[0]}:** {' · '.join(r[1:])}" if len(r) > 1 else f"- {r[0]}")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _docx(title: str, secs: list[dict], company: str) -> bytes:
    from docx import Document as Docx
    from docx.shared import Pt

    doc = Docx()
    st = doc.styles["Normal"]
    st.font.name = "Arial"
    st.font.size = Pt(11)
    if company:
        p = doc.add_paragraph(company)
        p.runs[0].bold = True
    doc.add_heading(title, level=1)
    for s in secs:
        if s["heading"]:
            doc.add_heading(s["heading"], level=2)
        if s["text"]:
            for para in s["text"].split("\n"):
                doc.add_paragraph(para)
        if s["rows"]:
            cols = max(len(r) for r in s["rows"])
            table = doc.add_table(rows=0, cols=cols)
            table.style = "Table Grid"
            for r in s["rows"]:
                cells = table.add_row().cells
                for i, c in enumerate(r):
                    cells[i].text = c
                if len(r) > 1 and cells[0].paragraphs[0].runs:
                    cells[0].paragraphs[0].runs[0].bold = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _xlsx(title: str, secs: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Hujjat"
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    for s in secs:
        ws.append([])
        if s["heading"]:
            ws.append([s["heading"]])
            ws.cell(ws.max_row, 1).font = Font(bold=True)
        if s["text"]:
            for para in s["text"].split("\n"):
                ws.append([para])
        for r in s["rows"]:
            ws.append(r)
            ws.cell(ws.max_row, 1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 60
    for row in ws.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _svg_text(title: str, secs: list[dict]) -> bytes:
    lines = [title] + [f"{r[0]}: {' · '.join(r[1:])}" for s in secs for r in s["rows"]]
    h = 40 + 24 * len(lines)
    body = "".join(f'<text x="24" y="{40 + 24 * i}" font-size="{18 if i == 0 else 14}">{_esc(t)}</text>'
                   for i, t in enumerate(lines))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="{h}" viewBox="0 0 800 {h}" '
            f'font-family="Arial, sans-serif">{body}</svg>').encode("utf-8")


def print_scheme_svg(c: dict, title: str = "") -> str:
    """Maket sxemasi: kesish chizig'i, vylet va xavfsiz zona (millimetrda, masshtabga keltirilgan)."""
    if not c:
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="80"><text x="10" y="40">'
                "—</text></svg>")
    w, h = float(c["width_mm"]), float(c["height_mm"])
    b, s = float(c["bleed_mm"]), float(c["safe_mm"])
    fw, fh = w + 2 * b, h + 2 * b
    k = min(640 / fw, 400 / fh)
    W, H = fw * k, fh * k
    pad, top = 40, 70
    x0, y0 = pad, top
    f = lambda v: f"{v:.1f}"  # noqa: E731
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{f(W + 2 * pad)}" height="{f(H + top + 90)}" '
        f'viewBox="0 0 {f(W + 2 * pad)} {f(H + top + 90)}" font-family="Arial, sans-serif" font-size="13">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{pad}" y="28" font-size="16" font-weight="bold">{_esc(title)}</text>',
        f'<text x="{pad}" y="50" fill="#555">{c["width_mm"]} × {c["height_mm"]} mm · {c["dpi"]} DPI · '
        f'{c["width_px"]} × {c["height_px"]} px</text>',
        # vylet (to'liq hajm)
        f'<rect x="{f(x0)}" y="{f(y0)}" width="{f(W)}" height="{f(H)}" fill="#fde2e2" stroke="#d33" '
        'stroke-width="1"/>',
        # kesish chizig'i
        f'<rect x="{f(x0 + b * k)}" y="{f(y0 + b * k)}" width="{f(w * k)}" height="{f(h * k)}" fill="#ffffff" '
        'stroke="#111" stroke-width="1.5"/>',
        # xavfsiz zona
        f'<rect x="{f(x0 + (b + s) * k)}" y="{f(y0 + (b + s) * k)}" width="{f(max(w - 2 * s, 0) * k)}" '
        f'height="{f(max(h - 2 * s, 0) * k)}" fill="none" stroke="#1a7f37" stroke-width="1.2" '
        'stroke-dasharray="6 4"/>',
        f'<text x="{pad}" y="{f(y0 + H + 24)}"><tspan fill="#d33">■</tspan> vylet {c["bleed_mm"]} mm '
        f'({c["full_width_mm"]} × {c["full_height_mm"]} mm, {c["full_width_px"]} × {c["full_height_px"]} px)'
        "</text>",
        f'<text x="{pad}" y="{f(y0 + H + 44)}"><tspan fill="#111">■</tspan> kesish chizig\'i '
        f'{c["width_mm"]} × {c["height_mm"]} mm</text>',
        f'<text x="{pad}" y="{f(y0 + H + 64)}"><tspan fill="#1a7f37">■</tspan> xavfsiz zona: chetdan '
        f'{c["safe_mm"]} mm ichkarida ({c["safe_width_mm"]} × {c["safe_height_mm"]} mm)</text>',
        "</svg>",
    ]
    return "".join(parts)


def needs_mm(v: float) -> str:
    return _fmt_num(math.floor(v * 10) / 10)
