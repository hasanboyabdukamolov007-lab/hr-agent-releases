"""3.6.0: nomzod uchun onlayn ishga qabul anketasi.

Anketa bosqichida nomzodga shaxsiy havola beriladi (/f/<ish joyi>/<kalit>). Sahifada savollar birma-bir so'raladi,
javoblar avtomatik saqlanadi. Nomzod oxirida o'zi tasdiqlab yuborgach, tizim:
  * kompaniya shabloni bo'yicha Word (DOCX) anketa tayyorlaydi va nomzod fayllariga qo'shadi;
  * anketani qoidalar asosida baholaydi (AI'siz, API sarflanmaydi): to'liqlik, tajriba, maosh kutilmasi,
    tayyorlik, ko'nikmalar va halollik belgilari (nusxa qo'yish, juda tez to'ldirish, sanalar mos kelmasligi);
  * ishga aloqador javoblarni (ta'lim, tajriba, maosh, tillar, dasturlar) nomzod profiliga yozadi.

Shaxsiy ma'lumotlar (millati, oilasi, sog'lig'i, sudlanganlik, harbiy xizmat, kafil, ota-ona) HR uchun hujjatda
saqlanadi, lekin AI'ga yuborilmaydi va baholanmaydi.
"""
from __future__ import annotations

import io
import json
import re
import secrets
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .textutil import to_cyrillic

if TYPE_CHECKING:
    from .config import AppConfig, Vacancy
    from .db import DB

LANGS = ("uz", "uz_cyrl", "ru")
MAX_TEXT, MAX_LONG = 300, 2000


def T(uz: str, ru: str) -> dict:
    return {"uz": uz, "ru": ru}


def tr(text: Any, lang: str) -> str:
    if text is None:
        return ""
    if isinstance(text, str):
        return to_cyrillic(text) if lang == "uz_cyrl" else text
    if lang == "ru":
        return text.get("ru") or text.get("uz", "")
    s = text.get("uz", "")
    return to_cyrillic(s) if lang == "uz_cyrl" else s


YESNO = [("yes", T("Ha", "Да")), ("no", T("Yo'q", "Нет"))]
LEVELS = [("a", T("A'lo", "Отлично")), ("b", T("Yaxshi", "Хорошо")), ("c", T("Past", "Слабо")),
          ("", T("Bilmayman", "Не владею"))]
LANG_ROWS = [("uz", T("O'zbek tili", "Узбекский")), ("ru", T("Rus tili", "Русский")),
             ("en", T("Ingliz tili", "Английский")), ("zh", T("Xitoy tili", "Китайский")),
             ("other", T("Boshqa til", "Другой язык"))]
LANG_COLS = [("speak", T("Gapirish", "Говорить")), ("write", T("Yozish", "Писать")),
             ("read", T("O'qish", "Читать"))]
SKILL_GROUPS = [
    (T("Operatsion tizimlar", "Операционные системы"), [("msdos", "MS-DOS"), ("windows", "Windows (XP/7/8/10/11)")]),
    (T("Ofis dasturlari", "Офисные программы"), [("word", "MS Word"), ("excel", "MS Excel"), ("access", "MS Access")]),
    (T("Maxsus dasturlar", "Специальные программы"), [
        ("1c", "1C"), ("autocad", "AutoCAD"), ("ugnx", "UG NX"), ("solidworks", "SolidWorks"),
        ("corel", "CorelDRAW"), ("cimatron", "Cimatron"), ("photoshop", "Adobe Photoshop"), ("powermill", "PowerMill")]),
    (T("Dasturlash tillari", "Языки программирования"), [
        ("basic", "Basic"), ("pascal", "Pascal / Delphi"), ("cpp", "C / C++"), ("asm", "Assembler")]),
]
SKILL_IDS = [k for _, items in SKILL_GROUPS for k, _ in items]

# Bo'limlar va savollar — kompaniyaning qog'oz anketasi tartibida.
# type: text | long | date | phone | choice | yesno | table | langs | skills
# sens — shaxsiy ma'lumot: AI'ga berilmaydi, baholanmaydi (faqat HR hujjatida)
SECTIONS: list[dict] = [
    {"id": "position", "title": T("Lavozim", "Должность"), "q": [
        {"id": "department", "type": "text", "label": T("Qaysi bo'limga ishga kirmoqchisiz?", "В какой отдел вы хотите устроиться?")},
        {"id": "position", "type": "text", "req": True, "label": T("Lavozim", "Должность")},
    ]},
    {"id": "personal", "title": T("Shaxsiy ma'lumotlar", "Личные данные"), "q": [
        {"id": "full_name", "type": "text", "req": True,
         "label": T("Familiya, ism, otasining ismi", "Фамилия, имя, отчество")},
        {"id": "birth_date", "type": "date", "req": True, "label": T("Tug'ilgan sana", "Дата рождения")},
        {"id": "nationality", "type": "text", "sens": True, "label": T("Millati", "Национальность")},
        {"id": "birth_place", "type": "text", "label": T("Tug'ilgan joyi", "Место рождения")},
        {"id": "address", "type": "long", "req": True,
         "label": T("Doimiy yashash manzili (propiska)", "Адрес постоянной прописки")},
        {"id": "housing", "type": "choice", "label": T("Yashash joyi", "Тип жилья"),
         "opts": [("house", T("Hovli", "Дом")), ("flat", T("Kvartira", "Квартира"))]},
        {"id": "phone", "type": "phone", "req": True, "label": T("Mobil telefon raqami", "Мобильный телефон")},
    ]},
    {"id": "education", "title": T("Ma'lumoti", "Образование"), "q": [
        {"id": "edu_level", "type": "choice", "req": True, "label": T("Ma'lumotingiz", "Ваше образование"),
         "opts": [("secondary", T("O'rta", "Среднее")), ("special", T("O'rta maxsus / kasb-hunar", "Среднее специальное")),
                  ("bachelor", T("Oliy (bakalavr)", "Высшее (бакалавр)")), ("master", T("Oliy (magistr)", "Высшее (магистр)")),
                  ("incomplete", T("Tugallanmagan oliy", "Неоконченное высшее"))]},
        {"id": "education", "type": "table", "max": 5,
         "label": T("O'qigan joylaringiz", "Где вы учились"),
         "cols": [("years", T("Yillar (2015–2019)", "Годы (2015–2019)")), ("place", T("O'quv muassasasi", "Учебное заведение")),
                  ("faculty", T("Fakultet, mutaxassislik", "Факультет, специальность"))]},
    ]},
    {"id": "work", "title": T("Mehnat faoliyati", "Трудовая деятельность"), "q": [
        {"id": "work", "type": "table", "max": 6,
         "label": T("Oxirgi ish joylaringiz (avval eng oxirgisi)", "Последние места работы (сначала последнее)"),
         "hint": T("Ish qilmagan bo'lsangiz, bo'sh qoldiring.", "Если не работали, оставьте пустым."),
         "cols": [("from", T("Boshlagan (oy.yil)", "Начало (мес.год)")), ("to", T("Tugatgan (oy.yil yoki «hozir»)", "Окончание (мес.год или «сейчас»)")),
                  ("company", T("Korxona nomi", "Название организации")), ("role", T("Lavozimi va vazifalari", "Должность и обязанности")),
                  ("reason", T("Ketish sababi", "Причина ухода"))]},
    ]},
    {"id": "trips", "title": T("Chet elga chiqish", "Выезды за границу"), "q": [
        {"id": "trips", "type": "table", "max": 5,
         "label": T("Chet elga chiqqanmisiz? Qachon, qayerga, nima maqsadda?", "Выезжали ли за границу? Когда, куда, с какой целью?"),
         "hint": T("Chiqmagan bo'lsangiz, bo'sh qoldiring.", "Если не выезжали, оставьте пустым."),
         "cols": [("when", T("Qachon", "Когда")), ("where", T("Qayerga", "Куда")), ("why", T("Maqsadi", "Цель"))]},
    ]},
    {"id": "family", "title": T("Oilaviy ahvoli", "Семейное положение"), "q": [
        {"id": "marital", "type": "choice", "sens": True, "label": T("Oilaviy ahvolingiz", "Семейное положение"),
         "opts": [("married", T("Oilali", "Женат / замужем")), ("single", T("Oila qurmagan", "Не женат / не замужем")),
                  ("divorced", T("Ajrashgan", "Разведён(а)")), ("widowed", T("Beva", "Вдовец / вдова"))]},
        {"id": "family", "type": "table", "max": 8, "sens": True,
         "label": T("Oila a'zolaringiz", "Члены семьи"),
         "cols": [("relation", T("Qarindoshligi", "Родство")), ("name", T("F.I.Sh.", "Ф.И.О.")),
                  ("born", T("Tug'ilgan yili", "Год рождения")), ("job", T("Ish joyi", "Место работы")),
                  ("phone", T("Telefon", "Телефон")), ("address", T("Manzili", "Адрес")),
                  ("convicted", T("Sudlanganmi", "Судимость"))]},
    ]},
    {"id": "extra", "title": T("Qo'shimcha ma'lumotlar", "Дополнительные сведения"), "q": [
        {"id": "trips_ok", "type": "yesno", "label": T("Xizmat safarlariga chiqishga rozimisiz?", "Согласны ли вы на командировки?")},
        {"id": "military", "type": "choice", "sens": True, "label": T("Harbiy xizmatni o'taganmisiz?", "Проходили ли военную службу?"),
         "opts": [("yes", T("Ha", "Да")), ("no", T("Yo'q", "Нет")), ("na", T("Tegishli emas", "Не относится"))]},
        {"id": "criminal", "type": "yesno", "sens": True, "label": T("Sudlanganmisiz?", "Были ли судимы?")},
        {"id": "car", "type": "yesno", "label": T("Shaxsiy avtomobilingiz bormi?", "Есть ли личный автомобиль?")},
        {"id": "car_model", "type": "text", "when": ["car", "yes"], "label": T("Avtomobil rusumi", "Марка автомобиля")},
        {"id": "license", "type": "text", "label": T("Haydovchilik guvohnomasi toifasi (bo'lsa)", "Категория водительских прав (если есть)"),
         "ph": "B, C"},
    ]},
    {"id": "languages", "title": T("Tillarni bilish darajasi", "Знание языков"), "q": [
        {"id": "langs", "type": "langs", "req": True, "label": T("Har bir til uchun darajani belgilang", "Отметьте уровень по каждому языку")},
    ]},
    {"id": "computer", "title": T("Kompyuter savodxonligi", "Компьютерная грамотность"), "q": [
        {"id": "skills", "type": "skills", "label": T("Har bir dasturni qanchalik bilasiz (foizda)?", "Насколько вы владеете программами (в %)?"),
         "hint": T("Bilmaganlaringizni 0 da qoldiring.", "Незнакомые оставьте на 0.")},
    ]},
    {"id": "company", "title": T("Kompaniya bilan bog'liq", "О компании"), "q": [
        {"id": "source", "type": "text", "req": True,
         "label": T("Kompaniyamiz haqida qayerdan bildingiz?", "Откуда вы узнали о нашей компании?")},
        {"id": "guarantor", "type": "long", "sens": True,
         "label": T("Kafil (F.I.Sh., ish joyi, telefoni)", "Поручитель (Ф.И.О., место работы, телефон)")},
        {"id": "reference_ok", "type": "yesno",
         "label": T("Oxirgi ish joyingizdan tavsifnoma olib kela olasizmi?", "Сможете ли принести характеристику с последнего места работы?")},
        {"id": "inquiry_ok", "type": "yesno",
         "label": T("Oxirgi ish joyingizdan siz haqingizda so'rashimizga rozimisiz?", "Согласны ли вы, чтобы мы навели о вас справки на последнем месте работы?")},
    ]},
    {"id": "salary", "title": T("Maosh", "Зарплата"), "q": [
        {"id": "last_salary", "type": "text", "label": T("Oxirgi ish joyingizdagi oylik maoshingiz", "Зарплата на последнем месте работы")},
        {"id": "expected_salary", "type": "text", "req": True,
         "label": T("Qancha oylik maosh kutyapsiz?", "Какую зарплату вы ожидаете?"), "ph": T("masalan, 6 000 000 so'm", "например, 6 000 000 сум")},
        {"id": "stay_plan", "type": "text", "req": True,
         "label": T("Kompaniyamizda qancha muddat ishlashni rejalashtiryapsiz?", "Сколько времени планируете работать у нас?")},
    ]},
    {"id": "workq", "title": T("Ish bo'yicha savollar", "Вопросы о работе"), "q": [
        {"id": "overtime", "type": "yesno", "req": True,
         "label": T("Zarur bo'lganda ish vaqtidan tashqari ishlashga tayyormisiz?", "Готовы ли при необходимости работать сверхурочно?")},
        {"id": "meetings", "type": "yesno",
         "label": T("Majlis va yig'ilishlarda qatnashishga tayyormisiz?", "Готовы ли участвовать в собраниях и совещаниях?")},
        {"id": "teamwork", "type": "yesno", "req": True, "label": T("Jamoada ishlay olasizmi?", "Умеете ли работать в команде?")},
        {"id": "teamwork_meaning", "type": "long", "label": T("Siz uchun jamoaviy ish nima?", "Что для вас значит командная работа?")},
        {"id": "parents_ok", "type": "yesno", "sens": True,
         "label": T("Zarur hollarda ota-onangizni korxonaga taklif qilishimizga rozimisiz?", "Согласны ли при необходимости пригласить ваших родителей?")},
        {"id": "health", "type": "long", "sens": True,
         "label": T("Ishga ta'sir qiladigan sog'liq muammolaringiz bormi? (ixtiyoriy)", "Есть ли проблемы со здоровьем, влияющие на работу? (по желанию)")},
        {"id": "strengths", "type": "long", "req": True, "label": T("Ijobiy tomonlaringiz", "Ваши положительные стороны")},
        {"id": "weaknesses", "type": "long", "label": T("Salbiy tomonlaringiz", "Ваши отрицательные стороны")},
        {"id": "more", "type": "long", "label": T("Qo'shimcha aytmoqchi bo'lgan ma'lumotlaringiz", "Что ещё хотите добавить")},
    ]},
]
SECTION_IDS = [s["id"] for s in SECTIONS]
REQUIRED_SECTIONS = {"position", "personal"}   # o'chirib bo'lmaydi

DECLARATION = T(
    "Anketani o'zim to'ldirdim va barcha ma'lumotlar to'g'ri ekanini tasdiqlayman. Ma'lumotlar noto'g'ri bo'lsa yoki "
    "ishdan ketganimdan keyin 2 yil ichida kompaniya sirlarini oshkor qilsam, kompaniya qonuniy choralar ko'rishi "
    "mumkinligidan xabardorman.",
    "Анкету я заполнил(а) сам(а) и подтверждаю, что все сведения верны. Мне известно, что если сведения окажутся "
    "ложными или я разглашу коммерческую тайну компании в течение 2 лет после увольнения, компания может принять "
    "законные меры.")
CONSENT = T("Ma'lumotlarim faqat ishga qabul jarayonida ishlatilishiga roziman.",
            "Согласен(на), что мои данные используются только для приёма на работу.")
OFFICE_ROWS = [T("Suhbat sanasi", "Дата собеседования"), T("Natija", "Результат"),
               T("Suhbat o'tkazgan mutaxassis", "Специалист, проводивший собеседование")]

UI = {
    "title": T("Ishga qabul anketasi", "Анкета для приёма на работу"),
    "intro": T("Savollar birma-bir beriladi. Javoblaringiz avtomatik saqlanadi: sahifani yopsangiz ham keyin davom "
               "ettirasiz. Taxminan 10–15 daqiqa.",
               "Вопросы задаются по одному. Ответы сохраняются автоматически: можно закрыть страницу и продолжить позже. "
               "Примерно 10–15 минут."),
    "honest": T("Iltimos, o'zingiz javob bering: ma'lumotlar suhbatda tekshiriladi.",
                "Пожалуйста, отвечайте сами: сведения проверяются на собеседовании."),
    "start": T("Boshlash", "Начать"), "continue": T("Davom ettirish", "Продолжить"),
    "next": T("Keyingisi", "Далее"), "back": T("Orqaga", "Назад"), "skip": T("O'tkazib yuborish", "Пропустить"),
    "required": T("Bu savolga javob bering", "Ответьте на этот вопрос"),
    "add_row": T("Qator qo'shish", "Добавить строку"), "del_row": T("O'chirish", "Удалить"),
    "row": T("Qator", "Строка"),
    "review": T("Javoblaringizni tekshiring", "Проверьте ответы"), "edit": T("Tahrirlash", "Изменить"),
    "empty": T("javob yo'q", "нет ответа"),
    "sign_name": T("To'liq ismingizni yozing (imzo o'rniga)", "Введите полное имя (вместо подписи)"),
    "submit": T("Anketani yuborish", "Отправить анкету"),
    "sent_title": T("Rahmat! Anketangiz qabul qilindi.", "Спасибо! Анкета принята."),
    "sent_text": T("Keyingi qadam haqida sizga yozamiz. Bu sahifani yopishingiz mumkin.",
                   "Мы напишем вам о следующем шаге. Эту страницу можно закрыть."),
    "already": T("Bu anketa allaqachon yuborilgan.", "Эта анкета уже отправлена."),
    "saved": T("Saqlandi", "Сохранено"), "offline": T("Internet yo'q — javob telefonda saqlandi",
                                                      "Нет интернета — ответ сохранён на телефоне"),
    "need_decl": T("Yuborish uchun tasdiqlang va ismingizni yozing", "Для отправки подтвердите и введите имя"),
    "missing": T("Majburiy savollarga javob berilmagan", "Есть неотвеченные обязательные вопросы"),
    "step": T("{n}-savol / {total}", "Вопрос {n} из {total}"),
    "lang": T("Til", "Язык"), "pct": T("foiz", "%"),
    "other_lang": T("Qaysi til?", "Какой язык?"), "other_soft": T("Boshqa dastur (nomi)", "Другая программа (название)"),
    "preview": T("Namuna: bu sahifada javoblar saqlanmaydi.", "Образец: ответы на этой странице не сохраняются."),
    "error": T("Xatolik. Birozdan keyin qayta urinib ko'ring.", "Ошибка. Попробуйте позже."),
}


# ------------------------------------------------------------------ shablon
def sections(off: list[str] | None = None) -> list[dict]:
    off_set = set(off or []) - REQUIRED_SECTIONS
    return [s for s in SECTIONS if s["id"] not in off_set]


def questions(off: list[str] | None = None) -> list[dict]:
    return [q for s in sections(off) for q in s["q"]]


def _opts(opts: list, lang: str) -> list[dict]:
    return [{"v": v, "l": tr(lab, lang)} for v, lab in opts]


def public_schema(lang: str, off: list[str] | None = None) -> dict:
    """Sahifa uchun: tanlangan tilda tayyor matnlar."""
    lang = lang if lang in LANGS else "uz"
    out = []
    for s in sections(off):
        qs = []
        for q in s["q"]:
            item = {"id": q["id"], "type": q["type"], "label": tr(q["label"], lang), "req": bool(q.get("req"))}
            if q.get("hint"):
                item["hint"] = tr(q["hint"], lang)
            if q.get("ph"):
                item["ph"] = tr(q["ph"], lang)
            if q.get("when"):
                item["when"] = q["when"]
            if q["type"] == "choice":
                item["opts"] = _opts(q["opts"], lang)
            elif q["type"] == "yesno":
                item["opts"] = _opts(YESNO, lang)
            elif q["type"] == "table":
                item["cols"] = [{"id": c, "l": tr(lab, lang)} for c, lab in q["cols"]]
                item["max"] = q.get("max", 5)
            elif q["type"] == "langs":
                item["rows"] = [{"id": r, "l": tr(lab, lang)} for r, lab in LANG_ROWS]
                item["cols"] = [{"id": c, "l": tr(lab, lang)} for c, lab in LANG_COLS]
                item["opts"] = _opts(LEVELS, lang)
            elif q["type"] == "skills":
                item["groups"] = [{"l": tr(g, lang), "items": [{"id": k, "l": n} for k, n in items]}
                                  for g, items in SKILL_GROUPS]
            qs.append(item)
        out.append({"id": s["id"], "title": tr(s["title"], lang), "q": qs})
    return {"sections": out, "declaration": tr(DECLARATION, lang), "consent": tr(CONSENT, lang),
            "ui": {k: tr(v, lang) for k, v in UI.items()}}


# ------------------------------------------------------------------ javoblarni tozalash
def _clip(v: Any, n: int) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v if v is not None else "")).strip()[:n]


def clean(raw: Any, off: list[str] | None = None) -> dict:
    """Nomzod yuborgan javoblar → shablonga mos, uzunligi cheklangan lug'at (begona kalitlar tashlanadi)."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for q in questions(off):
        qid, typ, val = q["id"], q["type"], raw.get(q["id"])
        if val is None:
            continue
        if typ in ("text", "date", "phone"):
            s = _clip(val, MAX_TEXT)
        elif typ == "long":
            s = _clip(val, MAX_LONG)
        elif typ in ("choice", "yesno"):
            allowed = {v for v, _ in (YESNO if typ == "yesno" else q["opts"])}
            s = str(val) if str(val) in allowed else ""
        elif typ == "table":
            rows = []
            for r in (val if isinstance(val, list) else [])[: q.get("max", 5)]:
                if isinstance(r, dict):
                    row = {c: _clip(r.get(c), MAX_TEXT) for c, _ in q["cols"]}
                    if any(row.values()):
                        rows.append(row)
            if rows:
                out[qid] = rows
            continue
        elif typ == "langs":
            g = {}
            src = val if isinstance(val, dict) else {}
            for r, _ in LANG_ROWS:
                cell = src.get(r) if isinstance(src.get(r), dict) else {}
                lv = {c: str(cell.get(c)) for c, _ in LANG_COLS if str(cell.get(c) or "") in ("a", "b", "c")}
                if lv:
                    g[r] = lv
            name = _clip(src.get("other_name"), 60)
            if name:
                g["other_name"] = name
            if g:
                out[qid] = g
            continue
        elif typ == "skills":
            src = val if isinstance(val, dict) else {}
            g = {}
            for k in SKILL_IDS + ["other"]:
                try:
                    n = int(float(src.get(k) or 0))
                except (TypeError, ValueError):
                    n = 0
                n = max(0, min(100, round(n / 10) * 10))
                if n:
                    g[k] = n
            name = _clip(src.get("other_name"), 60)
            if name:
                g["other_name"] = name
            if g:
                out[qid] = g
            continue
        else:
            continue
        if s:
            out[qid] = s
    return out


def clean_meta(raw: Any) -> dict:
    """Halollik belgilari (sahifa yig'adi): savol bo'yicha vaqt (ms), nusxa qo'yishlar, boshqa oynaga o'tishlar."""
    raw = raw if isinstance(raw, dict) else {}
    ids = {q["id"] for q in questions()}

    def nums(d: Any, cap: int) -> dict:
        out = {}
        for k, v in (d.items() if isinstance(d, dict) else []):
            if k in ids:
                try:
                    out[k] = max(0, min(cap, int(v)))
                except (TypeError, ValueError):
                    pass
        return out

    def num(v: Any, cap: int) -> int:
        try:
            return max(0, min(cap, int(v)))
        except (TypeError, ValueError):
            return 0
    return {"t": nums(raw.get("t"), 3_600_000), "paste": nums(raw.get("paste"), 50),
            "pasted_chars": nums(raw.get("pasted_chars"), 20_000),
            "blur": num(raw.get("blur"), 1000), "active": num(raw.get("active"), 86_400_000)}


def missing_required(answers: dict, off: list[str] | None = None) -> list[str]:
    miss = []
    for q in questions(off):
        if not q.get("req") or not _visible(q, answers):
            continue
        if not answers.get(q["id"]):
            miss.append(q["id"])
    return miss


def _visible(q: dict, answers: dict) -> bool:
    w = q.get("when")
    return not w or answers.get(w[0]) == w[1]


# ------------------------------------------------------------------ saqlash (kv)
class FormStore:
    """Nomzod anketasining kaliti, qoralamasi va yuborilgan javoblari (bazadagi kv jadvalida)."""

    def __init__(self, db: "DB"):
        self.db = db

    def token(self, cid: int, prog: dict | None = None) -> str:
        """Nomzodning doimiy kaliti. prog berilsa — kalit shu lug'atga yoziladi (chaqiruvchi o'zi saqlaydi),
        aks holda nomzod yozuviga darhol saqlanadi."""
        src = prog if prog is not None else dict((self.db.get_candidate(cid) or {}).get("progress") or {})
        tok = src.get("form_token")
        if tok and self.db.kv_get(f"anketa_tok:{tok}") == cid:
            return tok
        tok = secrets.token_urlsafe(18)
        self.db.kv_set(f"anketa_tok:{tok}", cid)
        if prog is not None:
            prog["form_token"] = tok
        else:
            fresh = dict((self.db.get_candidate(cid) or {}).get("progress") or {})
            fresh["form_token"] = tok
            self.db.update_candidate(cid, progress=fresh)
        return tok

    def cid_of(self, token: str) -> int | None:
        if not token or len(token) > 64 or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            return None
        cid = self.db.kv_get(f"anketa_tok:{token}")
        if not isinstance(cid, int) or self.db.get_candidate(cid) is None:
            return None
        return cid

    def get(self, cid: int) -> dict:
        d = self.db.kv_get(f"anketa:{cid}") or {}
        return d if isinstance(d, dict) else {}

    def save_draft(self, cid: int, answers: dict, meta: dict, lang: str) -> dict:
        d = self.get(cid)
        if d.get("submitted_at"):
            return d
        d.update(answers=answers, meta=meta, lang=lang if lang in LANGS else "uz", updated_at=_now())
        d.setdefault("opened_at", _now())
        self.db.kv_set(f"anketa:{cid}", d)
        return d

    def opened(self, cid: int) -> None:
        d = self.get(cid)
        if not d.get("opened_at"):
            d["opened_at"] = _now()
            self.db.kv_set(f"anketa:{cid}", d)

    def submit(self, cid: int, answers: dict, meta: dict, lang: str, signed_name: str) -> dict:
        d = self.get(cid)
        d.update(answers=answers, meta=meta, lang=lang if lang in LANGS else "uz", signed_name=signed_name,
                 submitted_at=_now(), declaration=True)
        d.setdefault("opened_at", d["submitted_at"])
        self.db.kv_set(f"anketa:{cid}", d)
        return d

    def set(self, cid: int, d: dict) -> None:
        self.db.kv_set(f"anketa:{cid}", d)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ------------------------------------------------------------------ ko'rinish (panel, hujjat)
def _val(q: dict, v: Any, lang: str) -> str:
    if v in (None, "", [], {}):
        return ""
    if q["type"] == "yesno":
        return tr(dict(YESNO).get(v, v), lang)
    if q["type"] == "choice":
        return tr(dict(q["opts"]).get(v, v), lang)
    return str(v)


def view(answers: dict, lang: str = "uz", off: list[str] | None = None, *, hide_sensitive: bool = False) -> list[dict]:
    """Bo'limlar bo'yicha o'qiladigan ko'rinish: [{title, items: [{label, kind, value|rows|cols}]}]."""
    out = []
    lv = dict(LEVELS)
    for s in sections(off):
        items = []
        for q in s["q"]:
            if hide_sensitive and q.get("sens"):
                continue
            if not _visible(q, answers):
                continue
            v = answers.get(q["id"])
            lab = tr(q["label"], lang)
            if q["type"] == "table":
                items.append({"label": lab, "kind": "table", "cols": [tr(c, lang) for _, c in q["cols"]],
                              "rows": [[r.get(c, "") for c, _ in q["cols"]] for r in (v or [])], "sens": bool(q.get("sens"))})
            elif q["type"] == "langs":
                rows = []
                for r, rl in LANG_ROWS:
                    cell = (v or {}).get(r) or {}
                    if not cell:
                        continue
                    name = tr(rl, lang) + (f" ({v.get('other_name')})" if r == "other" and v.get("other_name") else "")
                    rows.append([name] + [tr(lv.get(cell.get(c, ""), ""), lang) if cell.get(c) else "—"
                                          for c, _ in LANG_COLS])
                items.append({"label": lab, "kind": "table", "cols": [""] + [tr(c, lang) for _, c in LANG_COLS],
                              "rows": rows})
            elif q["type"] == "skills":
                rows = []
                names = {k: n for _, its in SKILL_GROUPS for k, n in its}
                for k in SKILL_IDS + ["other"]:
                    n = (v or {}).get(k)
                    if n:
                        nm = names.get(k) or (v or {}).get("other_name") or tr(UI["other_soft"], lang)
                        rows.append([nm, f"{n}%"])
                items.append({"label": lab, "kind": "table", "cols": ["", "%"], "rows": rows})
            else:
                items.append({"label": lab, "kind": "text", "value": _val(q, v, lang), "sens": bool(q.get("sens"))})
        out.append({"title": tr(s["title"], lang), "items": items, "sens": bool(s.get("sens"))})
    return out


def build_docx(answers: dict, *, company: str, lang: str = "uz", off: list[str] | None = None,
               signed_name: str = "", submitted_at: str = "", vacancy: str = "") -> bytes:
    """Kompaniya anketasi ko'rinishidagi Word hujjat (HR uchun, barcha javoblar bilan)."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(11)
    if company:
        p = doc.add_paragraph(company)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h = doc.add_paragraph()
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = h.add_run(tr(UI["title"], lang).upper())
    r.bold = True
    r.font.size = Pt(15)
    if vacancy:
        doc.add_paragraph(vacancy).alignment = WD_ALIGN_PARAGRAPH.CENTER

    for sec in view(answers, lang, off):
        hp = doc.add_paragraph()
        hr = hp.add_run(sec["title"])
        hr.bold = True
        hr.font.size = Pt(12.5)
        simple = [it for it in sec["items"] if it["kind"] == "text"]
        if simple:
            t = doc.add_table(rows=0, cols=2)
            t.style = "Table Grid"
            for it in simple:
                cells = t.add_row().cells
                cells[0].text = it["label"]
                cells[1].text = it["value"] or "—"
        for it in sec["items"]:
            if it["kind"] != "table":
                continue
            doc.add_paragraph(it["label"]).runs[0].italic = True
            cols = it["cols"]
            t = doc.add_table(rows=1, cols=len(cols))
            t.style = "Table Grid"
            for i, c in enumerate(cols):
                t.rows[0].cells[i].text = c
                for run in t.rows[0].cells[i].paragraphs[0].runs:
                    run.bold = True
            for row in it["rows"] or [["—"] + [""] * (len(cols) - 1)]:
                cells = t.add_row().cells
                for i, val in enumerate(row[: len(cols)]):
                    cells[i].text = str(val)
    doc.add_paragraph()
    doc.add_paragraph(tr(DECLARATION, lang))
    doc.add_paragraph(tr(CONSENT, lang))
    when = submitted_at[:16].replace("T", " ") if submitted_at else ""
    sig = doc.add_paragraph()
    sig.add_run(f"{tr(T('Sana', 'Дата'), lang)}: {when}    ")
    sig.add_run(f"{tr(T('Nomzod (elektron tasdiq)', 'Кандидат (электронное подтверждение)'), lang)}: {signed_name}").bold = True
    doc.add_paragraph()
    op = doc.add_paragraph()
    op.add_run(tr(T("Kadrlar bo'limi to'ldiradi", "Заполняется отделом кадров"), lang)).bold = True
    t = doc.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    for lab in OFFICE_ROWS:
        cells = t.add_row().cells
        cells[0].text = tr(lab, lang)
        cells[1].text = ""
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ baholash (AI'siz)
_MONTH_RE = re.compile(r"(?:(\d{1,2})\s*[./-]\s*)?((?:19|20)\d{2})")
_NOW_WORDS = ("hozir", "hozirgacha", "xozir", "ҳозир", "сейчас", "по наст", "наст", "now", "present")


def _ym(text: str, *, end: bool = False) -> tuple[int, int] | None:
    s = (text or "").strip().lower()
    if end and any(w in s for w in _NOW_WORDS):
        t = date.today()
        return t.year, t.month
    m = _MONTH_RE.search(s)
    if not m:
        return None
    y = int(m.group(2))
    mo = int(m.group(1)) if m.group(1) and 1 <= int(m.group(1)) <= 12 else (12 if end else 1)
    return y, mo


def experience(answers: dict) -> tuple[int, list[str]]:
    """Ish jadvalidan jami oylar va sanalar bo'yicha belgilar (kelajak sana, uzilishlar)."""
    flags: list[str] = []
    spans = []
    today = date.today()
    for r in answers.get("work") or []:
        a, b = _ym(r.get("from", "")), _ym(r.get("to", ""), end=True)
        if not a:
            continue
        b = b or a
        if b < a:
            flags.append(f"«{r.get('company', '?')}»: tugash sanasi boshlanishidan oldin")
            continue
        if a > (today.year, today.month):
            flags.append(f"«{r.get('company', '?')}»: boshlanish sanasi kelajakda")
            continue
        spans.append((a, min(b, (today.year, today.month))))
    months = 0
    for a, b in spans:
        months += max(1, (b[0] - a[0]) * 12 + b[1] - a[1])
    spans.sort()
    for (a1, b1), (a2, _) in zip(spans, spans[1:]):
        gap = (a2[0] - b1[0]) * 12 + a2[1] - b1[1]
        if gap > 12:
            flags.append(f"ish faoliyatida {gap} oylik uzilish ({b1[1]:02d}.{b1[0]} – {a2[1]:02d}.{a2[0]})")
    bd = _ym(answers.get("birth_date", ""))
    if bd and spans and spans[0][0][0] - bd[0] < 14:
        flags.append("ish boshlangan yil tug'ilgan yilga juda yaqin (sanalarni tekshiring)")
    return months, flags


def _money(text: str) -> int | None:
    s = (text or "").lower().replace(",", ".")
    m = re.search(r"(\d+(?:[ .]\d{3})*(?:\.\d+)?)\s*(mln|million|млн)?", s)
    if not m:
        return None
    num = m.group(1)
    if m.group(2):
        try:
            return int(float(num.replace(" ", "")) * 1_000_000)
        except ValueError:
            return None
    digits = re.sub(r"[ .]", "", num)
    return int(digits) if digits.isdigit() else None


def _vacancy_text(v: "Vacancy | None") -> str:
    if v is None:
        return ""
    parts = [v.title, v.description, *v.duties, *v.conditions, *(m.text for m in v.must_have)]
    return " ".join(str(p) for p in parts if p).lower()


SKILL_WORDS = {"excel": ("excel",), "word": ("word",), "1c": ("1c", "1с"), "autocad": ("autocad",),
               "solidworks": ("solidworks",), "corel": ("corel",), "photoshop": ("photoshop",),
               "powermill": ("powermill",), "cimatron": ("cimatron",), "ugnx": ("nx",), "access": ("access",)}


def evaluate(answers: dict, meta: dict, vacancy: "Vacancy | None" = None, off: list[str] | None = None) -> dict:
    """Anketa bo'yicha 100 ballik baho. Faqat ishga aloqador javoblar; shaxsiy bandlar hisobga olinmaydi."""
    meta = clean_meta(meta)
    parts: list[dict] = []
    flags: list[str] = []

    # 1) to'liqlik — 25
    qs = [q for q in questions(off) if not q.get("sens") and _visible(q, answers)]
    req = [q for q in qs if q.get("req")]
    opt = [q for q in qs if not q.get("req") and q["type"] not in ("table",)]
    rq = sum(1 for q in req if answers.get(q["id"])) / max(1, len(req))
    oq = sum(1 for q in opt if answers.get(q["id"])) / max(1, len(opt))
    pts = round(18 * rq + 7 * oq)
    parts.append({"id": "complete", "label": "To'liqlik", "points": pts, "max": 25,
                  "note": f"majburiy {round(rq * 100)}%, qo'shimcha {round(oq * 100)}%"})

    # 2) tajriba — 20
    months, wflags = experience(answers)
    flags += wflags
    pts = 20 if months >= 36 else 15 if months >= 18 else 10 if months >= 6 else 5 if months else 2
    jobs = len(answers.get("work") or [])
    if jobs >= 4 and months and months / jobs < 9:
        flags.append(f"ish joylari tez-tez almashgan: {jobs} ta joy, o'rtacha {months // jobs} oy")
        pts = max(0, pts - 4)
    parts.append({"id": "experience", "label": "Tajriba", "points": pts, "max": 20,
                  "note": f"{months // 12} yil {months % 12} oy, {jobs} ta ish joyi" if months else "ish tajribasi ko'rsatilmagan"})

    # 3) maosh kutilmasi — 15
    exp = _money(answers.get("expected_salary", ""))
    vmax = vacancy.salary.max or vacancy.salary.min if vacancy else None
    if exp and vmax:
        ratio = exp / vmax
        pts = 15 if ratio <= 1.0 else 10 if ratio <= 1.15 else 5 if ratio <= 1.4 else 1
        note = f"kutilma {exp:,} / vakansiyada {vmax:,}".replace(",", " ")
    else:
        pts, note = 9, "taqqoslab bo'lmadi"
    parts.append({"id": "salary", "label": "Maosh kutilmasi", "points": pts, "max": 15, "note": note})

    # 4) ishga tayyorlik — 15
    keys = ["overtime", "meetings", "teamwork", "trips_ok", "inquiry_ok", "reference_ok"]
    yes = [k for k in keys if answers.get(k) == "yes"]
    no = [k for k in keys if answers.get(k) == "no"]
    pts = round(15 * len(yes) / len(keys))
    if answers.get("inquiry_ok") == "no":
        flags.append("oxirgi ish joyidan so'rashga rozi emas")
    parts.append({"id": "ready", "label": "Ishga tayyorlik", "points": pts, "max": 15,
                  "note": f"«ha»: {len(yes)}, «yo'q»: {len(no)} / {len(keys)}"})

    # 5) ko'nikmalar — 15 (tillar 6, dasturlar 9; vakansiyada tilga olingan dasturlar ustun)
    langs = answers.get("langs") or {}
    good = [r for r in ("uz", "ru", "en", "zh", "other") if (langs.get(r) or {}).get("speak") in ("a", "b")]
    lp = min(6, 2 * len(good))
    sk = answers.get("skills") or {}
    vtext = _vacancy_text(vacancy)
    wanted = [k for k, words in SKILL_WORDS.items() if any(re.search(rf"\b{re.escape(w)}\b", vtext) for w in words)]
    if wanted:
        avg = sum(sk.get(k, 0) for k in wanted) / len(wanted)
        sp = round(9 * avg / 100)
        snote = "vakansiyadagi dasturlar: " + ", ".join(f"{k} {sk.get(k, 0)}%" for k in wanted)
    else:
        top = sorted((v for k, v in sk.items() if isinstance(v, int)), reverse=True)[:3]
        sp = round(9 * (sum(top) / 3) / 100) if top else 0
        snote = f"eng yaxshi 3 dastur o'rtachasi {round(sum(top) / 3) if top else 0}%"
    parts.append({"id": "skills", "label": "Tillar va dasturlar", "points": lp + sp, "max": 15,
                  "note": f"{len(good)} tilda yaxshi gapiradi; {snote}"})

    # 6) halollik belgilari — 10
    hp = 10
    pastes = {k: n for k, n in (meta.get("paste") or {}).items() if n}
    long_ids = {q["id"] for q in questions(off) if q["type"] == "long"}
    pasted_long = [k for k in pastes if k in long_ids and (meta.get("pasted_chars") or {}).get(k, 0) >= 40]
    if pasted_long:
        hp -= min(6, 3 * len(pasted_long))
        flags.append("matnli javoblarga nusxa qo'yilgan: " + ", ".join(pasted_long) + " (AI yoki boshqa odam yozgan bo'lishi mumkin)")
    active_min = (meta.get("active") or 0) / 60000
    answered = sum(1 for q in questions(off) if answers.get(q["id"]))
    if meta.get("active") and answered >= 15 and active_min < 4:
        hp -= 4
        flags.append(f"anketa juda tez to'ldirilgan ({active_min:.1f} daqiqa)")
    if (meta.get("blur") or 0) >= 15:
        hp -= 2
        flags.append(f"to'ldirish paytida boshqa oynaga {meta['blur']} marta o'tilgan")
    if wflags:
        hp -= 2
    hp = max(0, hp)
    parts.append({"id": "honesty", "label": "Halollik belgilari", "points": hp, "max": 10,
                  "note": "belgi yo'q" if hp == 10 else "pastdagi belgilarni suhbatda aniqlang"})

    total = sum(p["points"] for p in parts)
    return {"score": total, "parts": parts, "flags": flags, "months": months,
            "missing": missing_required(answers, off), "at": _now()}


# ------------------------------------------------------------------ AI'ga beriladigan qisqa faktlar
def profile_facts(answers: dict) -> dict[str, str]:
    """Faqat ishga aloqador javoblar (shaxsiy bandlar yo'q) — suhbatdosh va baholovchi uchun."""
    f: dict[str, str] = {}
    lvl = {"a": "a'lo", "b": "yaxshi", "c": "past"}
    edu = dict(SECTIONS[2]["q"][0]["opts"]).get(answers.get("edu_level", ""))
    rows = answers.get("education") or []
    if edu or rows:
        f["anketa_education"] = "; ".join(filter(None, [tr(edu, "uz") if edu else "",
                                                         *(" ".join(filter(None, [r.get("years"), r.get("place"), r.get("faculty")])) for r in rows)]))[:400]
    work = answers.get("work") or []
    if work:
        months, _ = experience(answers)
        lines = [f"{r.get('from', '')}–{r.get('to', '')} {r.get('company', '')}: {r.get('role', '')}".strip() for r in work[:6]]
        f["anketa_experience"] = (f"jami ~{months // 12} yil {months % 12} oy. " if months else "") + "; ".join(lines)[:600]
    if answers.get("expected_salary"):
        f["anketa_expected_salary"] = answers["expected_salary"]
    if answers.get("last_salary"):
        f["anketa_last_salary"] = answers["last_salary"]
    langs = answers.get("langs") or {}
    ls = []
    for r, lab in LANG_ROWS:
        c = langs.get(r) or {}
        if c.get("speak") or c.get("write") or c.get("read"):
            name = langs.get("other_name") if r == "other" and langs.get("other_name") else tr(lab, "uz")
            ls.append(f"{name}: gapirish {lvl.get(c.get('speak', ''), '—')}, yozish {lvl.get(c.get('write', ''), '—')}")
    if ls:
        f["anketa_languages"] = "; ".join(ls)
    sk = answers.get("skills") or {}
    names = {k: n for _, its in SKILL_GROUPS for k, n in its}
    ss = [f"{names.get(k) or sk.get('other_name') or k} {v}%" for k, v in sk.items() if isinstance(v, int) and v >= 30]
    if ss:
        f["anketa_software"] = ", ".join(ss)
    ready = {k: answers.get(k) for k in ("overtime", "meetings", "teamwork", "trips_ok") if answers.get(k)}
    if ready:
        f["anketa_readiness"] = ", ".join(f"{k}={'ha' if v == 'yes' else 'yo`q'}" for k, v in ready.items())
    for k in ("stay_plan", "strengths", "teamwork_meaning"):
        if answers.get(k):
            f["anketa_" + k] = answers[k][:400]
    if answers.get("license") or answers.get("car"):
        f["anketa_driving"] = " ".join(filter(None, [f"guvohnoma: {answers.get('license')}" if answers.get("license") else "",
                                                     "shaxsiy avtomobil bor" if answers.get("car") == "yes" else ""]))
    return f


def summary_text(ev: dict) -> str:
    lines = [f"Anketa balli: {ev['score']}/100"]
    lines += [f"• {p['label']}: {p['points']}/{p['max']} — {p['note']}" for p in ev["parts"]]
    if ev.get("flags"):
        lines.append("Tekshirish kerak:")
        lines += [f"⚠️ {x}" for x in ev["flags"][:8]]
    return "\n".join(lines)


def link_line(lang: str, url: str) -> str:
    lab = {"ru": "Ссылка на анкету", "en": "Application form"}.get(lang, "Anketa havolasi")
    return f"{lab}: {url}"


def dumps(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)


def page_html() -> str:
    return (Path(__file__).parent / "web" / "static" / "anketa.html").read_text(encoding="utf-8")
