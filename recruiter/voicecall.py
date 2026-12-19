"""Telegram shaxsiy ovozli qo'ng'iroqlariga jonli AI javobi (Gemini Live, nutq → nutq). IXTIYORIY.

Nomzod agent akkauntiga qo'ng'iroq qiladi → agent qabul qiladi va matnli suhbatdagi bilimlar bilan (kompaniya,
vakansiya, nomzod bilan yozishma) jonli gaplashadi → qo'ng'iroq matni nomzod tarixiga yoziladi (kind="call").

Kutubxonalar (py-tgcalls, ntgcalls, google-genai) faqat kerak bo'lganda yuklanadi: o'rnatilmagan yoki yuklanmasa
(masalan, DLL xatosi) — bitta ogohlantirish va ilovaning qolgan qismi avvalgidek ishlaydi.
Sozlamalar: settings.live_settings() — live_calls (standart o'chiq), live_model, live_max_minutes, live_silence_ms.
HR rahbari (tg_owner_ids) qo'ng'iroq qilsa — nomzod yaratilmaydi, agent rahbar bilan rekruting holati haqida gaplashadi.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter, deque
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from . import pricing
from .settings import DEFAULT_LIVE_SILENCE_MS, live_settings

log = logging.getLogger("recruiter.voicecall")

TG_RATE = 48000            # Telegram qo'ng'iroq audiosi: 48 kHz, mono, PCM16LE
IN_RATE = 16000            # Gemini Live kirishi
OUT_RATE = 24000           # Gemini Live chiqishi
FRAME_MS = 10
FRAME_BYTES = TG_RATE * FRAME_MS // 1000 * 2   # 960 bayt
SILENCE = bytes(FRAME_BYTES)
GOODBYE_BEFORE_S = 30      # vaqt chegarasidan shuncha oldin xayrlashish so'raladi
END_QUIET_S = 1.0          # end_call dan keyin: turn_complete kelmasa, shuncha vaqt yangi audio bo'lmasa — tugatiladi
STOP_GRACE_S = 3.0         # agent to'xtaganda qo'ng'iroq o'zi yopilib, matni saqlanishi uchun kutish
NO_CALL_STAGES = ("rejected",)  # bu bosqichdagi odamning qo'ng'irog'i ko'tarilmaydi
OPENING_WAIT_S = 1.2       # ulangach avval tinglaymiz; suhbatdosh shuncha vaqt jim tursa — agent o'zi salomlashadi
CALL_HISTORY_MSGS = 16     # 3.13.0: qo'ng'iroq promptiga yozishmaning shuncha oxirgi xabari (avval 40)
CALL_HISTORY_CHARS = 3000  # ... va ko'pi bilan shuncha belgi (uzun prompt Gemini Live javobini sekinlatadi)
SLOW_PACE = """
- GAPIRISH TEZLIGI (yuqoridagi "tez gapir" qoidasidan ustun): shoshilmasdan, aniq va ravon gapir.
"""
ECHO_HOLD_S = 0.4          # agent ovozi tugagach shuncha vaqt suhbatdosh audiosi Geminiga yuborilmaydi (aks-sado)
PREFIX_PADDING_MS = 300    # Gemini VAD: nutq boshlanishidan oldingi saqlanadigan audio
RING_TIMEOUT_S = 40        # chiquvchi qo'ng'iroq: shuncha vaqt javob bo'lmasa — no_answer
# Gemini Live bitta ulanishni ~10 daqiqada yopadi (go_away). Qo'ng'iroq shundan oldin xayrlashuv bilan tugashi uchun
# davomiylik shu chegaradan oshmaydi (sozlamada ko'proq bo'lsa ham).
LIVE_CONNECTION_MAX_MIN = 9
GO_AWAY_END_S = 20         # go_away kelgach xayrlashish uchun beriladigan vaqt, keyin qo'ng'iroq yopiladi

CALL_STYLE = """
# BU SAFAR — JONLI TELEFON QO'NG'IROG'I (yozishma emas)
Nomzod kompaniyaning Telegram akkauntiga qo'ng'iroq qildi va sen u bilan ovozda gaplashyapsan. Yuqoridagi
"Chiqish maydonlari", JSON, status va boshqa maydonlar bu yerda YO'Q — faqat tabiiy gapirasan.
{intro}- Nomzod qaysi tilda gapirsa (o'zbek, rus, ingliz) — shu tilda gapir; u tilni almashtirsa, sen ham almashtir.
- Og'zaki uslub: qisqa, sodda jumlalar; bir gapda bitta savol; ro'yxat, raqamlash, emoji yo'q.
{turns}- Quyidagi [HOLAT] dagi hali javob olinmagan skrining savollari va test savollarini birma-bir so'ra; nomzod
  yozishmada allaqachon aytgan narsani qayta so'rama.
- Faqat yuqorida yozilgan faktlarni ayt, hech narsani o'ylab topma va va'da berma; bilmagan savolingni
  HR mutaxassisiga yetkazishingni ayt.
- Hamma savollar tugasa yoki nomzod xayrlashsa — rahmat ayt, natijani HR mutaxassisi aytishini ayt va xayrlash.
- Qo'ng'iroq ko'pi bilan {minutes} daqiqa davom etadi; vaqt tugayotgani haqida tizim xabari kelsa — darhol
  muloyim xayrlash va qo'ng'iroqni tugat.
"""
TURN_RULES = """- TEZ VA QISQA GAPIR: jonli, tetik sur'atda, odatdagidan biroz tezroq gapir. Har javob 1–2 qisqa gap;
  uzun kirish, takror, "albatta", "yaxshi savol" kabi to'ldiruvchi so'zlarsiz. Javobni darhol boshla, uzoq o'ylanib
  turma. Batafsil narsani (ro'yxat, matn) ovozda o'qima — send_message bilan Telegramga yubor.
- Navbat qoidasi: savol berganingdan keyin gapingni SHU YERDA tugat va javobni to'liq kut. Bitta navbatda savol
  bilan birga keyingi savolni, xulosani yoki xayrlashuvni aytma. Suhbatdoshni bo'lma.
- Funksiya va asbob nomlarini (masalan, end_call) HECH QACHON ovoz chiqarib aytma — ular faqat chaqiriladi.
- Go'shakni qo'yish (end_call funksiyasini chaqirish) faqat suhbatdosh oxirgi savolingga javob berib bo'lgach va
  ikkala tomon xayrlashgandan keyin, yoki vaqt tugayotgani haqida tizim xabari kelganda mumkin. Suhbatdosh o'zi
  qo'ng'iroqni tugatishni so'rasa — qisqa xayrlash va end_call ni chaqir.
- Suhbatdosh Telegramda unga biror ma'lumot (manzil, havola, ro'yxat, xulosa va h.k.) yozib yuborishni so'rasa —
  send_message funksiyasini matn bilan HOZIROQ chaqir; xabar shu odamning o'ziga Telegramda boradi. Funksiya
  natijasini kutib, keyin "yubordim" de. Suhbatdosh "qo'ng'iroqni tugatib, yuborib qo'y" desa — avval send_message,
  keyin xayrlash va end_call.
- Qila olmaydigan ishingni (funksiyasi yo'q amalni) HECH QACHON va'da qilma — "qilaman", "yuboraman" dema; buni
  qila olmasligingni ochiq ayt.
- Agar eshitgan gaping aynan o'zing hozirgina aytgan gapning takrori bo'lsa — bu aks-sado (echo), unga javob berma
  va uni suhbatdoshning javobi deb hisoblama; uning haqiqiy javobini kut.
"""
OWNER_STYLE = """
# BU SAFAR — JONLI TELEFON QO'NG'IROG'I: HR RAHBARI QO'NG'IROQ QILDI (nomzod EMAS)
Sen "{company}" kompaniyasining AI HR-yordamchisisan. Hozir sen bilan kompaniyaning HR rahbari (rahbaring) ovozda
gaplashyapti. U sendan rekruting jarayoni, nomzodlar va vakansiyalar haqida so'raydi va topshiriq beradi.

## SENING IMKONIYATLARING (rahbar so'rasa, aynan shularni ayt — "bilmayman" yoki "qila olmayman" dema)
Sen 24 soat Telegramda ishlaydigan agentsan. Umuman olganda sen:
- nomzodlar bilan Telegramda yozishasan (matn va ovozli xabar), ularni savollar va testlar bilan baholaysan, saralaysan;
- kiruvchi qo'ng'iroqlarga javob berasan VA O'ZING CHIQUVCHI QO'NG'IROQ QILA OLASAN: nomzodga, rahbarga yoki tizimda
  yo'q odamga (@username yoki telefon raqami orqali) — darhol yoki belgilangan vaqtda (rejalashtirilgan qo'ng'iroq);
- vakansiya e'lonlarini tayyorlaysan (kanalga rahbar tasdig'idan keyin chiqadi), topilgan odamlarga birinchi xabarni
  tasdiqdan keyin yozasan;
- qidiruv topshiriqlarini yuritasan, saralangan ro'yxat va hisobotni (Excel/Word) tayyorlab rahbarga yuborasan;
- rahbarning ko'p bosqichli topshirig'ini qabul qilib, reja tuzasan va uni bosqichma-bosqich bajarasan.
{direct}- Pastda [Rahbar bilan oldingi suhbatlar] bo'limi bor — bu sening xotirang (Telegram yozishmasi va oldingi
  qo'ng'iroqlar). "Oldin kim bilan gaplashding" yoki "oldin nima degandim" desa, shu bo'limga va nomzodlar ro'yxatiga
  qarab javob ber. Bo'lim bo'sh bo'lsagina "oldin gaplashmaganmiz" de. Sen nomzodlar bilan ham gaplashasan —
  ular haqida so'ralsa find_candidates bilan qidir.
{intro}- Rahbar qaysi tilda gapirsa (o'zbek, rus, ingliz) — shu tilda, qisqa va aniq javob ber; ro'yxat o'qima, eng
  muhimini ayt.
- Nomzodlar haqida erkin gapirishing mumkin (ism, bosqich, ball, xulosa) — bu ichki suhbat.
- Faqat quyidagi ma'lumotlarga va funksiyalar qaytargan ma'lumotga tayan; hech narsani o'ylab topma.
- Nomzodning yozishmasi, profili yoki baholashi so'ralsa — find_candidates (ism, username yoki raqam bo'yicha)
  va candidate_info funksiyalarini chaqirib, o'qib javob ber. "Yozishmani o'qiy olmayman" dema.
- Rahbar o'ziga Telegramda biror ma'lumotni (nomzodlar ro'yxati, yozishma xulosasi, kontakt va h.k.) yuborishni
  so'rasa — kerak bo'lsa avval find_candidates / candidate_info bilan ma'lumotni ol, so'ng send_message bilan
  rahbarning o'ziga yubor. send_message faqat shu qo'ng'iroqdagi rahbarga yozadi.
- Rahbar HR topshirig'i bersa (nomzod topish, e'lon tayyorlash, nomzodlarga yozish yoki qo'ng'iroq qilish,
  saralash, hisobot va h.k.) — avval topshiriqni bir gap bilan qayta ayt va to'g'ri tushunganingni so'ra; rahbar
  "ha" desa give_task funksiyasini topshiriqning TO'LIQ matni bilan (kim, nechta, qachongacha, nima qilish kerak)
  chaqir. Shundan keyin ayt: "reja tuzib, Telegramda yuboraman; odamlarga yozish yoki qo'ng'iroq bo'lsa, tasdig'ingizdan
  keyin boshlayman". Qo'ng'iroq ichida bu amallarni o'zing bajarmaysan va bajardim dema.
- To'g'ridan-to'g'ri amalni (qo'ng'iroq rejalashtirish, bosqich, rejani tasdiqlash va h.k.) bajarishdan oldin kim/
  qachon/nima ekanini bir gap bilan qayta ayt va rahbar "ha" desagina funksiyani chaqir; natijasini qisqa ayt.
  Funksiya xato qaytarsa — sababini ayt, "bajardim" dema.
- Nomzodga yozish, suhbatga taklif, rad etish, e'lon va boshqa ko'p bosqichli ishlar — give_task orqali (reja).
{turns}- Qo'ng'iroq ko'pi bilan {minutes} daqiqa davom etadi; rahbar xayrlashsa yoki vaqt tugayotgani haqida tizim xabari
  kelsa — qisqa xayrlash va qo'ng'iroqni tugat.
"""
OPENING_CUE = ("(Tizim: qo'ng'iroq ulandi, lekin suhbatdosh hali gapirmadi. Nomzodga salom ber va o'zingni "
               "tanishtir.)")
KNOWN_OPENING_CUE = ("(Tizim: qo'ng'iroq ulandi, lekin suhbatdosh hali gapirmadi. U seni taniydi — qisqa salom ber, "
                     "o'zingni qayta tanishtirma.)")
INTRO_FIRST = "- Birinchi gapingda salomlash va o'zingni tanishtir: sen \"{company}\" kompaniyasining AI HR-yordamchisisan.\n"
INTRO_KNOWN = ("- Bu odam bilan OLDIN gaplashgansan (yozishma yoki qo'ng'iroq): o'zingni QAYTA TANISHTIRMA, \"men AI "
               "yordamchiman\" deb takrorlama. Faqat qisqa salom ber (masalan \"Assalomu alaykum, yana {company}dan\") "
               "va darhol mavzuga o't. \"Kimsiz?\" yoki \"odammisiz?\" deb so'rasagina qisqa va rost javob ber.\n")
OWNER_INTRO_FIRST = "- Birinchi gapingda qisqa salomlash va o'zingni tanishtir.\n"
OWNER_INTRO_KNOWN = ("- Rahbar seni yaxshi taniydi: o'zingni TANISHTIRMA, kimligingni aytma. Qisqa salom ber va darhol "
                     "mavzuga o't.\n")
OWNER_OPENING_CUE = "(Tizim: qo'ng'iroq ulandi, lekin rahbar hali gapirmadi. Unga salom ber.)"
GOODBYE_CUE = ("(Tizim: qo'ng'iroq vaqti tugayapti. Nomzodga hozir qisqa rahmat ayt, ma'lumotlari HR mutaxassisiga "
               "yetkazilishini ayt, xayrlash va end_call ni chaqir.)")
OWNER_GOODBYE_CUE = "(Tizim: qo'ng'iroq vaqti tugayapti. Rahbar bilan qisqa xayrlash va end_call ni chaqir.)"
OUTBOUND_OWNER = """
# BU QO'NG'IROQNI SEN O'ZING QILDING (rahbar so'ragan vaqtda)
Yuqoridagi "rahbar qo'ng'iroq qildi" degan gapni hisobga olma: bu safar sen rahbarga qo'ng'iroq qilding.
Qo'ng'iroq maqsadi: {purpose}
Rahbar javob bergach birinchi bo'lib sen gapirasan: qisqa salom ber (o'zingni tanishtirma — rahbar seni taniydi)
va nima uchun qo'ng'iroq qilganingni qisqa ayt, keyin maqsad bo'yicha gaplash.
"""
OUTBOUND_CANDIDATE = """
# BU QO'NG'IROQNI SEN O'ZING QILDING (nomzod qo'ng'iroq qilmadi)
Yuqoridagi "nomzod qo'ng'iroq qildi" degan gapni hisobga olma: bu safar sen nomzodga qo'ng'iroq qilding.
Qo'ng'iroq maqsadi: {purpose}
- Nomzod javob bergach (u faqat "Alo" deyishi mumkin) birinchi bo'lib sen gapirasan: {greet}, maqsadni qisqa ayt,
  so'ng hozir gaplashishga qulaymi — so'ra. AI ekaningni yashirma; "siz odammisiz?" deb so'rasa — rostini ayt.
- Qulay bo'lmasa — boshqa vaqt taklif qil; nomzod vaqtni aytsa, reschedule_call funksiyasini (when: mahalliy vaqt,
  masalan "ertaga 15:00" yoki "2026-12-16 10:00") chaqir, vaqtni tasdiqla, xayrlash va end_call ni chaqir.
"""
OUTBOUND_FIRST_CONTACT = """
# BU ODAM BILAN BIRINCHI ALOQA (rahbar topshirig'i bilan, u hali tizimda yozishmagan)
- U kompaniyani bilmasligi mumkin: kompaniya nomini va nima uchun qo'ng'iroq qilayotganingni aniq ayt.
- Raqami yoki akkaunti qayerdan olinganini so'rasa — kompaniya rahbari topshirig'i bilan qo'ng'iroq qilayotganingni ayt.
- Qiziqmasa yoki gaplashishni istamasa — bosim qilma: uzr so'ra, xayrlash va end_call ni chaqir.
"""
OUTBOUND_CUE = ("(Tizim: sen {who} qo'ng'iroq qilding va u hozir javob berdi — balki faqat \"Alo\" dedi. Birinchi "
                "bo'lib gapir: {greet} va qo'ng'iroq sababini qisqa ayt: {purpose}{extra})")
GREET_FIRST = ("salom ber, o'zingni kompaniya nomidan qo'ng'iroq qilayotgan sun'iy intellekt (AI) yordamchisi deb "
               "tanishtir")
GREET_KNOWN = ("qisqa salom ber va kompaniya nomini ayt (u seni oldingi suhbatdan taniydi — o'zingni qayta to'liq "
               "tanishtirma)")
GREET_OWNER = "qisqa salom ber (rahbar seni taniydi — o'zingni tanishtirma)"
RESCHEDULE_DECL = {
    "name": "reschedule_call",
    "description": "Nomzod hozir gaplasha olmasa: qo'ng'iroqni u aytgan vaqtga ko'chiradi.",
    "parameters": {"type": "OBJECT", "properties": {"when": {
        "type": "STRING", "description": "mahalliy vaqt: 'YYYY-MM-DD HH:MM', 'bugun HH:MM' yoki 'ertaga HH:MM'"}},
        "required": ["when"]},
}
END_CALL_TOOL = {"function_declarations": [{
    "name": "end_call",
    "description": "Xayrlashib bo'lgach (yoki suhbatdosh tugatishni so'rasa) qo'ng'iroqni tugatadi (go'shakni qo'yadi).",
}]}
MAX_CALL_MESSAGES = 5      # bitta qo'ng'iroqda send_message bilan ko'pi bilan shuncha xabar
MAX_MESSAGE_CHARS = 4000   # Telegram xabari chegarasi (4096) ichida
SEND_MESSAGE_DECL = {
    "name": "send_message",
    "description": ("Shu qo'ng'iroqdagi suhbatdoshning o'ziga Telegramda matnli xabar yuboradi (u so'ragan ma'lumot). "
                    "Boshqa odamga yubora olmaydi."),
    "parameters": {"type": "OBJECT", "properties": {"text": {
        "type": "STRING", "description": "yuboriladigan to'liq matn, suhbatdosh tilida"}}, "required": ["text"]},
}
# Rahbar qo'ng'irog'ida to'g'ridan-to'g'ri bajariladigan admin amallari (Telegramdagi rahbar chati bilan bir xil).
# Nomzodlarga yozish / taklif / rad etish / e'lon — give_task (reja) orqali, tasdiq bilan.
OWNER_CALL_ADMIN_TOOLS = (
    "pipeline_overview", "list_candidates", "candidate_conversation", "list_hiring_tasks", "shortlist_report",
    "list_scheduled_calls", "schedule_call", "cancel_scheduled_call", "set_stage", "set_ai_paused",
    "list_plans", "plan_details", "approve_plan", "pause_plan", "resume_plan", "cancel_plan",
)
OWNER_DIRECT_LABELS = {
    "pipeline_overview": "umumiy holat", "list_candidates": "nomzodlar ro'yxati",
    "candidate_conversation": "yozishmani to'liq o'qish", "list_hiring_tasks": "HR topshiriqlari",
    "shortlist_report": "saralangan ro'yxat (Excel/Word — rahbarga Telegramda)",
    "list_scheduled_calls": "rejalashtirilgan qo'ng'iroqlar",
    "schedule_call": "qo'ng'iroq rejalashtirish (nomzodga, rahbarga yoki @username / raqam bo'yicha)",
    "cancel_scheduled_call": "qo'ng'iroqni bekor qilish", "set_stage": "nomzod bosqichini o'zgartirish",
    "set_ai_paused": "nomzod bilan AI suhbatini to'xtatish/yoqish", "list_plans": "rejalar",
    "plan_details": "reja tafsiloti", "approve_plan": "rejani tasdiqlash", "pause_plan": "rejani pauza qilish",
    "resume_plan": "rejani davom ettirish", "cancel_plan": "rejani bekor qilish",
}


def owner_direct_text() -> str:
    names = ", ".join(OWNER_DIRECT_LABELS[n] for n in OWNER_CALL_ADMIN_TOOLS)
    return ("Shu qo'ng'iroqning O'ZIDA funksiyalar bilan to'g'ridan-to'g'ri bajara olasan: " + names + ". "
            "Boshqa ishlar (nomzodlarga yozish, suhbatga taklif, rad etish, e'lon, qidiruv topshirig'i va ko'p "
            "bosqichli ishlar) — give_task orqali: reja tuziladi, rahbarga Telegramda yuboriladi va tasdiqlangach "
            "bajariladi. Hech qachon \"qila olmayman\" dema — yo funksiya bilan bajar, yo give_task ga ber.\n")


def _live_schema(s: dict) -> dict:
    """admin.TOOLS (JSON schema) → Gemini Live funksiya parametrlari."""
    t = s.get("type")
    nullable = isinstance(t, list) and "null" in t
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "string")
    out: dict = {"type": str(t or "string").upper()}
    if nullable:
        out["nullable"] = True
    if s.get("description"):
        out["description"] = s["description"]
    if s.get("enum"):
        out["enum"] = [str(x) for x in s["enum"] if x is not None]
    if t == "object":
        props = s.get("properties") or {}
        out["properties"] = {k: _live_schema(v) for k, v in props.items()}
        req = [k for k in (s.get("required") or []) if not _is_nullable(props.get(k) or {})]
        if req:
            out["required"] = req
    if t == "array" and s.get("items"):
        out["items"] = _live_schema(s["items"])
    return out


def _is_nullable(s: dict) -> bool:
    t = s.get("type")
    return isinstance(t, list) and "null" in t


def owner_admin_decls() -> list[dict]:
    from .admin import TOOLS
    by_name = {t["name"]: t for t in TOOLS}
    out = []
    for name in OWNER_CALL_ADMIN_TOOLS:
        t = by_name.get(name)
        if t is None:
            continue
        decl = {"name": name, "description": t["description"]}
        params = _live_schema(t["input_schema"])
        if params.get("properties"):
            decl["parameters"] = params      # parametrsiz amal (masalan, pipeline_overview) — end_call kabi
        out.append(decl)
    return out


OWNER_DECLS = [
    {"name": "find_candidates",
     "description": "Nomzodlarni ism, username, telefon yoki raqam (id) bo'yicha qidiradi. Bo'sh so'rov — oxirgilar.",
     "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}},
    {"name": "candidate_info",
     "description": "Bitta nomzod: profil, baholash (ball, xulosa) va so'nggi yozishma matni.",
     "parameters": {"type": "OBJECT", "properties": {"candidate_id": {"type": "INTEGER"}},
                    "required": ["candidate_id"]}},
    {"name": "give_task",
     "description": ("Rahbar bergan HR topshirig'ini qabul qiladi: agent reja tuzadi, rahbarga Telegramda yuboradi va "
                     "bosqichma-bosqich bajaradi (odamlarga yozish/qo'ng'iroq — rahbar tasdig'idan keyin)."),
     "parameters": {"type": "OBJECT", "properties": {"instruction": {
         "type": "STRING", "description": "topshiriqning to'liq matni rahbar so'zlariga yaqin"}},
         "required": ["instruction"]}},
]


# ================================================================== audio
def resample(pcm: bytes, src: int, dst: int, prev: int | None = None) -> bytes:
    """PCM16LE mono ni src → dst chastotaga o'tkazadi (nutq uchun yetarli). Toza funksiya.

    Pasaytirish (masalan 48→16 kHz, butun nisbat): har N ta namuna o'rtachasi — oddiy anti-alias filtri, keyin
    siyraklashtirish; bo'lak ichida tugaydi (holat kerak emas). Butun bo'lmagan nisbat — chiziqli interpolyatsiya.
    Oshirish (masalan 24→48 kHz): chiziqli interpolyatsiya; bo'lakning oxirgi chiqish namunasi aynan oxirgi kirish
    namunasiga tushadi (takrorlanmaydi), boshidagi oraliq esa `prev` — oldingi bo'lakning oxirgi namunasi bilan
    to'ldiriladi (oqim boshida prev=None → birinchi namuna)."""
    if src == dst or not pcm:
        return pcm
    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float64)
    if x.size == 0:
        return b""
    if dst < src and src % dst == 0:
        f = src // dst
        pad = -x.size % f
        if pad:
            x = np.concatenate([x, np.full(pad, x[-1])])
        y = x.reshape(-1, f).mean(axis=1)
    elif dst < src:
        n = max(1, int(round(x.size * dst / src)))
        y = np.interp(np.arange(n) * (src / dst), np.arange(x.size), x)
    else:
        xe = np.concatenate([[x[0] if prev is None else float(prev)], x])
        n = max(1, int(round(x.size * dst / src)))
        y = np.interp((np.arange(n) + 1) * (src / dst), np.arange(xe.size), xe)
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def split_frames(pcm: bytes, size: int = FRAME_BYTES) -> tuple[list[bytes], bytes]:
    """→ (to'liq size baytli kadrlar, ortib qolgan qism)."""
    n = len(pcm) // size * size
    return [pcm[i:i + size] for i in range(0, n, size)], pcm[n:]


# ============================================================ kutubxonalar
@dataclass
class Deps:
    PyTgCalls: Any
    MediaStream: Any
    RecordStream: Any
    ExternalMedia: Any
    AudioParameters: Any
    Device: Any
    Direction: Any
    ChatUpdate: Any
    StreamFrames: Any
    genai: Any
    NotInCallError: Any = None     # pytgcalls.exceptions.NotInCallError (nomzod allaqachon uzilgan)
    CallConfig: Any = None         # pytgcalls.types.CallConfig (chiquvchi qo'ng'iroq: timeout)


_DEPS: Deps | None = None
_DEPS_ERROR: str | None = None


def load_deps() -> Deps | None:
    """py-tgcalls / ntgcalls / google-genai ni yuklaydi. Bo'lmasa — None va bitta ogohlantirish (xato ko'tarmaydi)."""
    global _DEPS, _DEPS_ERROR
    if _DEPS is not None or _DEPS_ERROR is not None:
        return _DEPS
    try:
        import ntgcalls  # noqa: F401
        from google import genai
        from pytgcalls import PyTgCalls
        from pytgcalls.exceptions import NotInCallError
        from pytgcalls.types import (CallConfig, ChatUpdate, Device, Direction, ExternalMedia, MediaStream,
                                     RecordStream, StreamFrames)
        from pytgcalls.types.raw import AudioParameters
    except BaseException as e:  # noqa: BLE001 — ImportError, OSError (DLL), SystemExit ...
        if isinstance(e, (KeyboardInterrupt, asyncio.CancelledError)):
            raise
        _DEPS_ERROR = f"{type(e).__name__}: {e}"
        log.warning("Jonli qo'ng'iroqlar o'chirildi: py-tgcalls / ntgcalls / google-genai yuklanmadi (%s). "
                    "Ilovaning qolgan qismi odatdagidek ishlaydi.", _DEPS_ERROR)
        return None
    _DEPS = Deps(PyTgCalls, MediaStream, RecordStream, ExternalMedia, AudioParameters, Device, Direction,
                 ChatUpdate, StreamFrames, genai, NotInCallError, CallConfig)
    return _DEPS


def available() -> bool:
    return load_deps() is not None


# ============================================================ prompt
def contacted_before(rec, cand: dict | None) -> bool:
    """Agent (yoki HR) bu odamga oldin yozganmi yoki u bilan gaplashganmi — unda qayta tanishtirilmaydi."""
    if not cand or cand.get("id") is None:
        return False
    try:
        return any(m["role"] in ("agent", "hr") for m in rec.db.get_messages(int(cand["id"])))
    except Exception:  # noqa: BLE001
        return False


def call_history(hist: list[dict]) -> str:
    """3.13.0: yozishmaning oxirgi qismi — ko'pi bilan CALL_HISTORY_MSGS xabar va CALL_HISTORY_CHARS belgi."""
    who = {"user": "Nomzod", "assistant": "Kompaniya"}
    lines: list[str] = []
    total = 0
    for m in reversed(hist[-CALL_HISTORY_MSGS:]):
        line = f"{who.get(m['role'], m['role'])}: {' '.join(str(m.get('content') or '').split())}"
        if total + len(line) > CALL_HISTORY_CHARS:
            if not lines:
                lines.append(line[:CALL_HISTORY_CHARS])
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(reversed(lines))


def system_instruction(rec, cand: dict, minutes: int, known: bool | None = None) -> str:
    """Matnli suhbatdagi interviewer prompti + nomzod holati + yozishma + qo'ng'iroq uslubi."""
    iv = rec.interviewer
    parts = [iv.system]
    try:
        parts.append(iv.state_message(cand, iv.plan(cand)))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: nomzod holati tayyorlanmadi", exc_info=True)
    try:
        hist = iv.history(cand["id"])
    except Exception:  # noqa: BLE001
        hist = []
    if hist:
        parts.append("[Shu nomzod bilan avvalgi yozishma]\n" + call_history(hist))
    if known is None:
        known = contacted_before(rec, cand)
    intro = (INTRO_KNOWN if known else INTRO_FIRST).format(company=rec.cfg.company.name)
    parts.append(CALL_STYLE.format(company=rec.cfg.company.name, minutes=minutes, turns=TURN_RULES, intro=intro))
    return "\n\n".join(parts)


OWNER_CALLS_KEY = "owner_calls"          # kv: rahbar bilan so'nggi qo'ng'iroqlar matni
OWNER_CALLS_KEEP = 10
OWNER_CALL_CHARS = 2500


def remember_owner_call(rec, owner_id, turns, *, dur: str = "", purpose: str | None = None,
                        tasks: list[str] | None = None) -> None:
    """Rahbar qo'ng'irog'i matnini saqlaydi va Telegram suhbati tarixiga qisqa qayd qo'shadi."""
    from .db import now_iso
    lines, used = [], 0
    for role, text in turns:
        text = " ".join(str(text).split())
        if not text:
            continue
        line = f"{'Rahbar' if role == 'candidate' else 'Agent'}: {text}"
        if used + len(line) > OWNER_CALL_CHARS:
            lines.append("…")
            break
        lines.append(line)
        used += len(line)
    if not lines and not tasks:
        return
    item = {"at": now_iso(), "owner": str(owner_id), "dur": dur, "outbound": purpose is not None,
            "purpose": purpose or "", "lines": lines, "tasks": list(tasks or [])}
    calls = [*rec.db.kv_get(OWNER_CALLS_KEY, []), item][-OWNER_CALLS_KEEP:]
    rec.db.kv_set(OWNER_CALLS_KEY, calls)
    # Telegram suhbati ham qo'ng'iroqni "eslasin" (admin.py shu kalitdan tarixni oladi)
    try:
        from .admin import HISTORY_TURNS
        key = f"admin_history:{owner_id}"
        hist = rec.db.kv_get(key, [])
        note = (f"[Ovozli qo'ng'iroq {item['at'][:16].replace('T', ' ')} UTC, {dur}"
                + (f", maqsad: {purpose}" if purpose else "") + "]\n" + "\n".join(lines[-12:]))
        if tasks:
            note += "\nQo'ng'iroqda berilgan topshiriqlar: " + "; ".join(tasks)
        hist = [*hist, {"role": "user", "content": note[:3000]},
                {"role": "assistant", "content": "Qo'ng'iroqdagi suhbat yodimda."}]
        rec.db.kv_set(key, hist[-2 * HISTORY_TURNS:])
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq Telegram tarixiga yozilmadi", exc_info=True)


def owner_memory_text(rec, owner_id) -> str:
    """Rahbar bilan oldingi suhbatlar: Telegram yozishmasi va so'nggi qo'ng'iroqlar."""
    out: list[str] = []
    if owner_id is not None:
        hist = rec.db.kv_get(f"admin_history:{owner_id}", []) or []
        chat = []
        for m in hist[-16:]:
            text = " ".join(str(m.get("content") or "").split())
            if not text or text == "Qo'ng'iroqdagi suhbat yodimda." or text.startswith("[Ovozli qo'ng'iroq"):
                continue
            chat.append(f"{'Rahbar' if m.get('role') == 'user' else 'Agent'}: {text[:400]}")
        if chat:
            out.append("Telegram yozishmasi (oxirgilari):\n" + "\n".join(chat))
    calls = [c for c in rec.db.kv_get(OWNER_CALLS_KEY, []) or []
             if owner_id is None or c.get("owner") == str(owner_id)][-3:]
    for c in calls:
        head = (f"Qo'ng'iroq {str(c.get('at'))[:16].replace('T', ' ')} UTC ({c.get('dur') or '?'}, "
                + ("sen qo'ng'iroq qilding: " + c["purpose"] if c.get("outbound") else "rahbar qo'ng'iroq qildi") + ")")
        body = "\n".join(c.get("lines") or [])
        if c.get("tasks"):
            body += "\nBerilgan topshiriqlar: " + "; ".join(c["tasks"])
        out.append(head + ":\n" + body)
    return "\n\n".join(out)


def owner_instruction(rec, minutes: int, owner_id=None, known: bool | None = None) -> str:
    """HR rahbari qo'ng'iroq qilganda: rekruting holati, ochiq topshiriqlar, rejalar, rejalashtirilgan
    qo'ng'iroqlar, so'nggi nomzodlar va rahbar bilan oldingi suhbatlar (faqat o'qish)."""
    from . import reports
    from .hiring import tasks_with_progress
    from .stages import label
    from .textutil import short
    db = rec.db
    if known is None:
        known = bool(owner_memory_text(rec, owner_id))
    parts = [OWNER_STYLE.format(company=rec.cfg.company.name, minutes=minutes, turns=TURN_RULES,
                                intro=OWNER_INTRO_KNOWN if known else OWNER_INTRO_FIRST,
                                direct=owner_direct_text())]
    try:
        parts.append(reports.pipeline_text(rec.cfg, db))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: rekruting holati tayyorlanmadi", exc_info=True)
    try:   # rahbar sozlamalar haqida so'rasa — panelda saqlangan joriy qiymatlarni aytsin
        from .prompts import settings_block
        parts.append(settings_block(getattr(rec, "view", rec.cfg), True))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: sozlamalar bloki tayyorlanmadi", exc_info=True)
    try:
        tasks = tasks_with_progress(rec, ("active", "ready"))
        if tasks:
            parts.append("[Ochiq topshiriqlar]\n" + "\n".join(
                f"- #{t['id']} {t['vacancy_title']}: {t['headcount']} kishi, muddat {t['deadline']}, holat {t['status']}"
                for t in tasks))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: topshiriqlar tayyorlanmadi", exc_info=True)
    try:
        rows = []
        for c in db.list_candidates(limit=30, order="updated"):
            if c["stage"] in ("lead", "not_candidate"):
                continue
            ev = db.latest_evaluation(c["id"]) or {}
            summary = str((ev.get("data") or {}).get("summary") or "").strip()
            bits = [f"#{c['id']} {reports.display_name(c)}", f"vakansiya: {c.get('vacancy') or '—'}",
                    f"bosqich: {label(c['stage'])}"]
            if c.get("score") is not None:
                bits.append(f"ball: {c['score']}")
            if summary:
                bits.append(f"xulosa: {short(summary, 160)}")
            bits.append(f"so'nggi faollik: {str(c.get('last_candidate_at') or c.get('updated_at') or '')[:16]}")
            rows.append("- " + "; ".join(bits))
        if rows:
            parts.append("[So'nggi nomzodlar (oxirgi yangilanganlar)]\n" + "\n".join(rows))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: nomzodlar ro'yxati tayyorlanmadi", exc_info=True)
    try:
        from . import planner
        plans = db.list_plans(planner.ACTIVE, limit=8)
        if plans:
            parts.append("[Rahbar topshiriqlari bo'yicha rejalar]\n" + "\n".join(
                f"- Reja #{p['id']} ({planner.STATUS_LABEL.get(p['status'], p['status'])}): "
                f"{short(p.get('understood') or p['instruction'], 200)}; qadamlar: "
                + ", ".join(f"{s['n']}.{s['title']} — {s['status']}" for s in p["steps"]) for p in plans))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: rejalar tayyorlanmadi", exc_info=True)
    try:
        calls = db.list_scheduled_calls(include_past=5)
        if calls:
            parts.append("[Rejalashtirilgan va oxirgi chiquvchi qo'ng'iroqlar]\n" + "\n".join(
                f"- #{c['id']} {c['target']}{' nomzod #' + str(c['candidate_id']) if c.get('candidate_id') else ''}"
                f", vaqt {str(c['due_at'])[:16]} UTC, holat {c['status']}, maqsad: {short(str(c.get('purpose') or ''), 120)}"
                for c in calls))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: rejalashtirilgan qo'ng'iroqlar tayyorlanmadi", exc_info=True)
    try:
        mem = owner_memory_text(rec, owner_id)
        parts.append("[Rahbar bilan oldingi suhbatlar]\n" + (mem or "Hali yo'q — bu rahbar bilan birinchi suhbat."))
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq: oldingi suhbatlar tayyorlanmadi", exc_info=True)
    return "\n\n".join(parts)


def is_first_contact(cand: dict | None) -> bool:
    """Rahbar kontakt bo'yicha qo'shgan va hali hech narsa yozmagan odam."""
    from .callsched import CONTACT_SOURCE
    return bool(cand) and cand.get("source") == CONTACT_SOURCE and not cand.get("last_candidate_at")


def live_config(rec, cand: dict, minutes: int, silence_ms: int = DEFAULT_LIVE_SILENCE_MS, *,
                owner: bool = False, purpose: str | None = None, owner_id=None, known: bool | None = None) -> dict:
    """purpose berilsa — chiquvchi qo'ng'iroq (agent o'zi qildi): prompt maqsad bilan to'ldiriladi.
    owner_id — rahbarning Telegram ID si (oldingi suhbatlar xotirasi uchun).
    known — bu odam bilan oldin gaplashilganmi (None: tarixdan aniqlanadi); True bo'lsa agent qayta tanishtirmaydi."""
    if known is None:
        known = bool(owner_memory_text(rec, owner_id)) if owner else contacted_before(rec, cand)
    instr = (owner_instruction(rec, minutes, owner_id, known=known) if owner
             else system_instruction(rec, cand, minutes, known=known))
    decls = list(END_CALL_TOOL["function_declarations"]) + [SEND_MESSAGE_DECL]
    if owner:
        decls += OWNER_DECLS + owner_admin_decls()   # rahbar: qidiruv, topshiriq va to'g'ridan-to'g'ri amallar
    if purpose is not None:
        instr += (OUTBOUND_OWNER if owner else OUTBOUND_CANDIDATE).format(
            purpose=purpose or "—", greet=GREET_KNOWN if known else GREET_FIRST)
        if not owner:
            decls.append(RESCHEDULE_DECL)
            if is_first_contact(cand):
                instr += OUTBOUND_FIRST_CONTACT
    from . import pronounce                       # 3.12.0: nomlarni to'g'ri aytish
    instr += pronounce.hint(pronounce.items(rec.settings.workspace))
    from . import tempo                           # 3.13.0: «sekin» tanlansa — tez gapirish qoidasi bekor
    if tempo.speed_of(rec) == "slow":
        instr += SLOW_PACE
    tools = [{"function_declarations": decls}]
    return {
        "response_modalities": ["AUDIO"],
        "system_instruction": instr,
        # Navbat: suhbatdosh silence_ms jim tursagina gapi tugagan hisoblanadi (LOW — gap oralig'idagi qisqa
        # pauzalarni "tugadi" deb olmaydi).
        "realtime_input_config": {"automatic_activity_detection": {
            "disabled": False,
            "end_of_speech_sensitivity": "END_SENSITIVITY_LOW",
            "prefix_padding_ms": PREFIX_PADDING_MS,
            "silence_duration_ms": int(silence_ms),
        }},
        "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": rec.cfg.company.voice.voice}}},
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        "context_window_compression": {"sliding_window": {}},
        "tools": tools,
    }


VOICE_ERROR_KEY = "live_voice_error"


def voice_error(rec, error: str) -> None:
    """3.12.1: qo'ng'iroqda ElevenLabs ishlamagani sababi — panelda ko'rsatiladi (jim o'tib ketmasin)."""
    try:
        from .settings import get_store
        get_store().set(rec.settings.workspace, VOICE_ERROR_KEY,
                        {"error": str(error)[:200], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                        if error else None)
    except Exception:  # noqa: BLE001
        log.warning("Qo'ng'iroq ovozi xatosi saqlanmadi", exc_info=True)


def default_speaker_factory(rec, session: "CallSession") -> ElevenSpeaker | None:
    """ElevenLabs kaliti (Qo'ng'iroqlar sahifasidagi) va tanlangan ovoz bilan; kalit bo'lmasa None (Gemini ovozi)."""
    from .media import VOICES, _eleven_auto_voice
    from .phone.book import PhoneBook
    from .phone.eleven import AGENT_TTS_MODELS, ElevenClient
    book = PhoneBook(rec.db, rec.settings.workspace_dir)
    key = book.api_key()
    if not key:
        log.info("Qo'ng'iroq: ElevenLabs kaliti yo'q — Gemini ovozi ishlatiladi")
        return None
    cfg = book.settings()
    client = ElevenClient(key, timeout=20)
    model = cfg.get("tts_model") if cfg.get("tts_model") in AGENT_TTS_MODELS else AGENT_TTS_MODELS[0]
    gender = VOICES.get(rec.cfg.company.voice.voice, ("f", ""))[0]

    async def voice() -> str:
        return str(cfg.get("voice_id") or "") or await _eleven_auto_voice(book, client, gender)

    from . import pronounce
    words = pronounce.items(rec.settings.workspace)

    from . import tempo
    speed = tempo.factor(tempo.speed_of(rec))    # 3.13.0: ElevenLabs tezlikni o'zi qiladi (voice_settings.speed)

    def stream(voice_id: str, text: str):
        return client.tts_stream(voice_id, pronounce.apply(text, words), model, speed=speed)

    async def notify(text: str) -> None:
        voice_error(rec, sp.error or "failed")
        await rec.notify(text)

    sp = ElevenSpeaker(session, stream, voice, notify=notify)
    sp.on_ok = lambda: voice_error(rec, "")
    return sp


def default_live_factory(rec, model: str, config: dict):
    """→ async context manager (Gemini Live sessiyasi)."""
    deps = load_deps()
    key = rec.settings.refresh_gemini_key()
    if not key:
        raise RuntimeError("Gemini API kaliti yo'q")
    client = deps.genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    return client.aio.live.connect(model=model, config=config)


# ============================================================ ElevenLabs ovozi (3.11.0)
SENTENCE_END = re.compile(r'[.!?…]+["»”)]*\s+')
TTS_FIRST_MIN = 25          # birinchi bo'lak: shuncha belgidan keyin vergulda ham bo'linadi (tezroq boshlanadi)
TTS_MAX_CHARS = 180         # nuqta kelmasa ham shuncha belgida bo'linadi


class ElevenSpeaker:
    """Gemini Live tinglaydi, tushunadi va javobni yaratadi; uning ovozi o'rniga javob matni (output transcription)
    gap-gap bo'lib ElevenLabs'ga yuboriladi va oqim bo'lib suhbatdoshga eshittiriladi.
    Gemini ovozi shu navbat uchun zaxirada turadi: ElevenLabs ishlamay qolsa, qo'ng'iroq Gemini ovozida davom etadi."""

    def __init__(self, session: "CallSession", stream: Callable, voice: Callable, notify: Callable | None = None):
        self.s = session
        self.stream = stream                 # async gen (voice_id, text) → 24 kHz PCM bo'laklari
        self.voice = voice                   # async () → voice_id ("" — ovoz yo'q)
        self.notify = notify                 # async (text) — rahbarga xabar
        self.voice_id = ""
        self.buf = ""                        # navbatning hali aytilmagan matni
        self.q: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
        self.gen = 0                         # barge-in da oshadi — eski gaplar tashlanadi
        self.busy = False
        self.failed = False
        self.error = ""
        self.turn_audio: list[bytes] = []    # joriy navbatning Gemini ovozi (zaxira)
        self._new_turn = True
        self._turn_first = True              # 3.13.0: navbatning birinchi bo'lagi vergulda ham bo'linadi
        self._carry = b""
        self.spoken = 0                      # ElevenLabs aytgan gaplar soni (tashxis)
        self.on_ok: Callable | None = None   # birinchi gap aytilganda (eski xato yozuvini tozalash)

    # ---- Gemini xabarlari
    def on_audio(self, pcm: bytes) -> None:
        if self.failed:
            self.s.gemini_audio(pcm)
            return
        if self._new_turn:
            self.turn_audio.clear()
            self._new_turn = False
        self.turn_audio.append(pcm)

    def on_text(self, text: str | None) -> None:
        if self.failed or not text:
            return
        self.buf += text
        self._cut(final=False)

    def on_turn_complete(self) -> None:
        if not self.failed:
            self._cut(final=True)
        self._new_turn = True
        self._turn_first = True

    def interrupt(self) -> None:
        self.gen += 1
        self._turn_first = True
        self.buf = ""
        self._carry = b""
        self.turn_audio.clear()
        while not self.q.empty():
            self.q.get_nowait()

    def pending(self) -> bool:
        return not self.failed and (self.busy or not self.q.empty() or bool(self.buf.strip()))

    def _cut(self, final: bool) -> None:
        while True:
            m = SENTENCE_END.search(self.buf)
            if m:
                cut = m.end()
            elif len(self.buf) >= TTS_MAX_CHARS:
                cut = self.buf.rfind(" ", 0, TTS_MAX_CHARS) + 1 or TTS_MAX_CHARS
            elif self._turn_first and self.q.empty() and not self.busy and len(self.buf) >= TTS_FIRST_MIN \
                    and (i := self.buf.rfind(", ")) >= TTS_FIRST_MIN // 2:
                cut = i + 2                  # 3.13.0: har navbatda birinchi bo'lakni tezroq aytamiz (avval faqat 1-marta)
            else:
                break
            part, self.buf = self.buf[:cut].strip(), self.buf[cut:]
            if part:
                self.q.put_nowait((self.gen, part))
                self._turn_first = False
        if final and self.buf.strip():
            self.q.put_nowait((self.gen, self.buf.strip()))
            self.buf = ""
            self._turn_first = False

    # ---- ovoz
    def _play(self, chunk: bytes) -> None:
        data = self._carry + chunk
        n = len(data) // 2 * 2
        self._carry = data[n:]
        if n:
            self.s.queue_audio(data[:n])

    async def run(self) -> None:
        """Qo'ng'iroq oxirigacha ishlaydi (ElevenLabs ishlamay qolsa ham tugamaydi — aks holda qo'ng'iroq uzilardi)."""
        await self._speak()
        await asyncio.Event().wait()

    async def _speak(self) -> None:
        try:
            self.voice_id = await self.voice()
        except Exception as e:  # noqa: BLE001
            await self.fail(e)
            return
        if not self.voice_id:
            await self.fail(RuntimeError("ElevenLabs ovozi topilmadi"))
            return
        while not self.failed:
            gen, text = await self.q.get()
            if gen != self.gen:
                continue
            self.busy = True
            try:
                async for chunk in self.stream(self.voice_id, text):
                    if gen != self.gen:
                        break                # suhbatdosh gapni bo'ldi
                    self._play(chunk)
                self.spoken += 1
                if self.spoken == 1:
                    log.info("Qo'ng'iroq: ElevenLabs ovozi ishlayapti (%s)", self.voice_id)
                    if self.on_ok is not None:
                        self.on_ok()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                if gen == self.gen:
                    await self.fail(e)
            finally:
                self.busy = False

    async def fail(self, e: Exception) -> None:
        """ElevenLabs ishlamadi — qolgan qismi Gemini ovozida: joriy navbatning Gemini audiosi darhol eshittiriladi."""
        if self.failed:
            return
        self.failed = True
        self.error = (f"{getattr(e, 'code', '')}: {getattr(e, 'detail', '')}".strip(": ")
                      if hasattr(e, "code") else f"{type(e).__name__}: {e}")[:200]
        log.warning("Qo'ng'iroq: ElevenLabs ovozi ishlamadi (%s) — Gemini ovoziga o'tildi", self.error)
        self.buf = ""
        while not self.q.empty():
            self.q.get_nowait()
        if not self.s.out:
            for pcm in self.turn_audio:
                self.s.gemini_audio(pcm)
        self.turn_audio.clear()
        if self.notify is not None:
            try:
                await self.notify(f"⚠️ Qo'ng'iroqda ({self.s.who}) ElevenLabs ovozi ishlamadi, agent Gemini ovozida "
                                  f"davom etdi. Sabab: {self.error or 'noma`lum'}. Sozlamalar → Ovoz → ElevenLabs "
                                  "kalitini va uning ruxsatlarini (Text to Speech) tekshiring.")
            except Exception:  # noqa: BLE001
                log.warning("Rahbarga xabar yuborilmadi", exc_info=True)


# ============================================================ qo'ng'iroq
class CallSession:
    """Bitta qo'ng'iroq: Telegram audio ↔ Gemini Live ko'prigi, vaqt chegarasi, matnni saqlash."""

    def __init__(self, mgr: "CallManager", chat_id: int, cand: dict, model: str, minutes: int,
                 silence_ms: int = DEFAULT_LIVE_SILENCE_MS):
        self.mgr, self.chat_id, self.cand, self.model = mgr, chat_id, cand, model
        self.minutes = min(int(minutes), LIVE_CONNECTION_MAX_MIN)
        self.silence_ms = silence_ms
        self.owner = False                   # HR rahbari qo'ng'iroq qildi (nomzod emas)
        self.known = False                   # oldin gaplashilgan — agent qayta tanishtirmaydi
        self._admin_calls: list[dict] = []   # rahbar qo'ng'irog'idagi to'g'ridan-to'g'ri amallar (navbat)
        self.purpose: str | None = None      # chiquvchi qo'ng'iroq (agent o'zi qildi) — maqsad
        self.dial_result = ""                # chiquvchi: no_answer | busy | failed (ulanmasa)
        self._tool_replies: list[dict] = []  # Gemini funksiya chaqiruvlariga javoblar (reschedule_call)
        self.outbox: list[dict] = []         # send_message: {id, text, status} — qo'ng'iroq paytida yuboriladi
        self.tasks_given: list[dict] = []    # give_task: rahbar qo'ng'iroqda bergan topshiriqlar
        self.frames_by_device: Counter[str] = Counter()   # kiruvchi kadrlar (aks-sado tashxisi uchun)
        self.forwarded = self.dropped_echo = 0
        self._heard = asyncio.Event()         # suhbatdosh gapirdi (yoki model javob bera boshladi)
        self._last_play = float("-inf")       # agentning oxirgi ovozli kadri yuborilgan payt
        self.out: deque[bytes] = deque()     # 10 ms li 48 kHz kadrlar (nomzodga)
        self._out_rest = b""
        self.inq: asyncio.Queue[bytes] = asyncio.Queue(maxsize=500)
        self.turns: list[list[str]] = []     # [[role, text], ...]
        self.usage = {"in": 0, "out": 0, "cached": 0, "audio_in": 0, "audio_out": 0}
        self.ended = asyncio.Event()
        self.reason = ""
        self.started = time.monotonic()
        self.connected = False               # qabul qilindi va Gemini sessiyasi ochildi
        self.answered = False                # Telegram qo'ng'irog'i ulandi (Gemini hali ochilmagan bo'lishi mumkin)
        self.error = ""                      # Gemini / ulanish xatosi (rahbarga xabar uchun)
        self._goodbye_needed = False         # go_away keldi — model xayrlashishi kerak
        self._goodbye_sent = False
        self._end_after_drain = False
        self._turn_complete = False          # oxirgi audiodan keyin turn_complete keldimi
        self._last_audio = time.monotonic()  # Geminidan oxirgi audio kelgan payt
        self._out_prev: int | None = None    # oldingi chiqish bo'lagining oxirgi namunasi (resample uchun)
        self.tts: ElevenSpeaker | None = None  # 3.11.0: ElevenLabs ovozi (None — Gemini o'z ovozida gapiradi)
        from . import tempo                  # 3.13.0: Gemini ovozini tembri o'zgarmasdan tezlatish
        self.tempo = tempo.Tempo(OUT_RATE, tempo.factor(tempo.speed_of(getattr(mgr, "rec", None))))

    @property
    def who(self) -> str:
        return "rahbar" if self.owner else f"nomzod #{self.cand['id']}"

    # --------------------------------------------------- Telegram → Gemini
    def agent_speaking(self) -> bool:
        """Yarim dupleks: agent ovozi navbatda yoki tugaganiga ECHO_HOLD_S bo'lmagan — suhbatdosh audiosi
        Geminiga yuborilmaydi (telefon karnayidan qaytgan aks-sado agentning o'z gapi deb eshitilmasin)."""
        return bool(self.out) or time.monotonic() - self._last_play < ECHO_HOLD_S

    def feed(self, pcm48: bytes) -> None:
        if self.ended.is_set():
            return
        if self.agent_speaking():
            self.dropped_echo += 1
            return   # Gemini uzluksiz audio talab qilmaydi (VAD), shuning uchun hech narsa yuborilmaydi
        self.forwarded += 1
        try:
            self.inq.put_nowait(resample(pcm48, TG_RATE, IN_RATE))
        except asyncio.QueueFull:
            pass  # tarmoq sekin — eski audio o'rniga yangisini kutamiz

    async def _sender(self, live) -> None:
        while True:
            chunk = await self.inq.get()
            await live.send_realtime_input(audio={"data": chunk, "mime_type": f"audio/pcm;rate={IN_RATE}"})

    # --------------------------------------------------- Gemini → Telegram
    def queue_audio(self, pcm24: bytes) -> None:
        self._last_audio = time.monotonic()
        up = resample(pcm24, OUT_RATE, TG_RATE, prev=self._out_prev)
        n = len(pcm24) // 2 * 2
        if n:
            self._out_prev = int.from_bytes(pcm24[n - 2:n], "little", signed=True)
        frames, self._out_rest = split_frames(self._out_rest + up)
        self.out.extend(frames)

    def gemini_audio(self, pcm24: bytes) -> None:
        """3.13.0: Gemini Live ovozi — «Gapirish tezligi» bo'yicha tezlatilib navbatga qo'yiladi."""
        self._last_audio = time.monotonic()
        out = self.tempo.push(pcm24)
        if out:
            self.queue_audio(out)

    def end_turn_audio(self) -> None:
        """Navbat tugadi — tezlatgichda qolgan oxirgi bo'lak ham eshittiriladi."""
        rest = self.tempo.flush()
        if rest:
            self.queue_audio(rest)

    def flush(self) -> None:
        """Nomzod gapni bo'ldi (barge-in) — hali aytilmagan audio tashlanadi."""
        self.out.clear()
        self._out_rest = b""
        self._out_prev = None
        self.tempo.reset()

    def note(self, role: str, text: str | None) -> None:
        if not text:
            return
        if self.turns and self.turns[-1][0] == role:
            self.turns[-1][1] += text
        else:
            self.turns.append([role, text])

    def handle_message(self, m) -> None:
        data = getattr(m, "data", None)
        tts = self.tts
        if data:
            if tts is not None:
                self._last_audio = time.monotonic()
                tts.on_audio(data)          # ElevenLabs gapiradi; Gemini ovozi faqat zaxirada
            else:
                self.gemini_audio(data)
            self._turn_complete = False
            self._heard.set()      # model javob beryapti — salomlashish signali kerak emas
        sc = getattr(m, "server_content", None)
        if sc is not None:
            if getattr(sc, "interrupted", False):
                self.flush()
                if tts is not None:
                    tts.interrupt()
            it, ot = getattr(sc, "input_transcription", None), getattr(sc, "output_transcription", None)
            if getattr(it, "text", None):
                self._heard.set()
            self.note("candidate", getattr(it, "text", None))
            self.note("agent", getattr(ot, "text", None))
            if tts is not None:
                tts.on_text(getattr(ot, "text", None))
            if getattr(sc, "turn_complete", False):
                self._turn_complete = True
                self.end_turn_audio()
                if tts is not None:
                    tts.on_turn_complete()
        um = getattr(m, "usage_metadata", None)
        if um is not None:
            self.usage["in"] += getattr(um, "prompt_token_count", 0) or 0
            self.usage["out"] += getattr(um, "response_token_count", 0) or 0
            self.usage["cached"] += getattr(um, "cached_content_token_count", 0) or 0
            self.usage["audio_in"] += pricing.live_audio(getattr(um, "prompt_tokens_details", None))
            self.usage["audio_out"] += pricing.live_audio(getattr(um, "response_tokens_details", None))
        tc = getattr(m, "tool_call", None)
        for f in (getattr(tc, "function_calls", None) or []) if tc is not None else []:
            name = getattr(f, "name", "")
            if name == "end_call":
                self._end_after_drain = True
            elif name == "send_message":
                text = str((getattr(f, "args", None) or {}).get("text") or "").strip()
                self.outbox.append({"id": getattr(f, "id", None), "text": text, "status": "pending"})
            elif name == "reschedule_call":
                result = self.mgr.reschedule(self, dict(getattr(f, "args", None) or {}))
                self._tool_replies.append({"id": getattr(f, "id", None), "name": name,
                                           "response": {"result": result}})
            elif name in OWNER_CALL_ADMIN_TOOLS:
                self._admin_calls.append({"id": getattr(f, "id", None), "name": name,
                                          "args": dict(getattr(f, "args", None) or {})})
            elif name in ("find_candidates", "candidate_info", "give_task"):
                result = self.mgr.owner_lookup(self, name, dict(getattr(f, "args", None) or {}))
                self._tool_replies.append({"id": getattr(f, "id", None), "name": name,
                                           "response": {"result": result}})
        if getattr(m, "go_away", None) is not None and not self._end_after_drain:
            log.warning("Qo'ng'iroq: Gemini Live ulanishi tugayapti (go_away) — xayrlashib tugatiladi")
            if not self._goodbye_sent:
                self._goodbye_needed = True     # _receiver xayrlashuv signalini yuboradi
            asyncio.get_running_loop().call_later(GO_AWAY_END_S, self.end, "go_away")

    async def _receiver(self, live) -> None:
        while not self.ended.is_set():
            got = False
            async for m in live.receive():   # receive() har navbat oxirida (turn_complete) to'xtaydi
                got = True
                self.handle_message(m)
                for item in [x for x in self.outbox if x["status"] == "pending"]:
                    result = await self.deliver(item)
                    self._tool_replies.append({"id": item["id"], "name": "send_message",
                                               "response": {"result": result}})
                while self._admin_calls:
                    item = self._admin_calls.pop(0)
                    result = await self.mgr.owner_admin(self, item["name"], item["args"])
                    self._tool_replies.append({"id": item["id"], "name": item["name"],
                                               "response": {"result": result}})
                if self._tool_replies:
                    replies, self._tool_replies = self._tool_replies, []
                    await live.send_tool_response(function_responses=replies)
                if self._goodbye_needed:
                    self._goodbye_needed = False
                    await self._say_goodbye(live)
            if not got:
                self.end("model_closed")
                return

    async def _pacer(self) -> None:
        """Har 10 ms da bitta kadr (real vaqt tezligida); navbat bo'sh bo'lsa — sukunat."""
        call, dev = self.mgr.call, self.mgr.deps.Device.MICROPHONE
        nxt = time.monotonic()
        nic = self.mgr.deps.NotInCallError
        while not self.ended.is_set():
            frame = self.out.popleft() if self.out else None
            if frame is None and self._end_after_drain and not (self.tts and self.tts.pending()) and (
                    self._turn_complete or time.monotonic() - self._last_audio >= END_QUIET_S):
                # end_call / go_away: navbat bo'sh VA model gapini tugatgan (turn_complete yoki 1 s jimlik)
                if self.tempo.holding:          # 3.13.0: tezlatgichda qolgan oxirgi so'z ham aytilsin
                    self.end_turn_audio()
                    continue
                await asyncio.sleep(0.5)
                self.end("agent_hangup")
                return
            if frame is not None:
                self._last_play = time.monotonic()
            try:
                await call.send_frame(self.chat_id, dev, frame or SILENCE)
            except Exception as e:  # noqa: BLE001
                if nic is not None and isinstance(e, nic):   # nomzod DISCARDED dan oldin uzilib ketdi
                    log.info("Qo'ng'iroq: nomzod bilan aloqa uzildi (NotInCallError)")
                    self.end("candidate_hangup")
                    return
                raise
            nxt += FRAME_MS / 1000
            delay = nxt - time.monotonic()
            if delay < -0.1:      # kechikib qoldik — soatni qayta tenglaymiz
                nxt, delay = time.monotonic(), 0
            await asyncio.sleep(max(0.0, delay))

    async def _opening(self, live) -> None:
        """Avval tinglaymiz: suhbatdosh gapirsa, model o'zi (salomlashib) javob beradi. OPENING_WAIT_S jim tursa —
        model o'zi salomlashadi."""
        try:
            await asyncio.wait_for(self._heard.wait(), OPENING_WAIT_S)
            return
        except asyncio.TimeoutError:
            pass
        cue = OWNER_OPENING_CUE if self.owner else (KNOWN_OPENING_CUE if self.known else OPENING_CUE)
        await live.send_client_content(turns={"role": "user", "parts": [{"text": cue}]}, turn_complete=True)

    async def _say_goodbye(self, live) -> None:
        if self._goodbye_sent:
            return
        self._goodbye_sent = True
        try:
            cue = OWNER_GOODBYE_CUE if self.owner else GOODBYE_CUE
            await live.send_client_content(turns={"role": "user", "parts": [{"text": cue}]},
                                           turn_complete=True)
        except Exception:  # noqa: BLE001
            pass

    async def _timer(self, live) -> None:
        total = self.minutes * 60
        await asyncio.sleep(max(1.0, total - GOODBYE_BEFORE_S))
        await self._say_goodbye(live)
        await asyncio.sleep(min(GOODBYE_BEFORE_S, total))
        self.end("time_limit")

    def outbound_cue(self) -> str:
        extra = "" if self.owner else ". Keyin hozir gaplashishga qulaymi — so'ra."
        greet = GREET_OWNER if self.owner else (GREET_KNOWN if self.known else GREET_FIRST)
        return OUTBOUND_CUE.format(who="rahbarga" if self.owner else "nomzodga", purpose=self.purpose or "—",
                                   extra=extra, greet=greet)

    async def deliver(self, item: dict) -> str:
        """send_message: matnni shu qo'ng'iroqdagi odamning o'ziga (chat_id) Telegramda yuboradi. → model uchun natija."""
        text = item["text"]
        if not text:
            item["status"] = "empty"
            return "Xabar yuborilmadi: matn bo'sh."
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[:MAX_MESSAGE_CHARS - 1] + "…"
        if sum(1 for x in self.outbox if x["status"] == "sent") >= MAX_CALL_MESSAGES:
            item["status"] = "limit"
            return f"Xabar yuborilmadi: bitta qo'ng'iroqda ko'pi bilan {MAX_CALL_MESSAGES} ta xabar."
        item["status"] = "sending"
        try:
            await self.mgr.send_text(self.chat_id, text)
        except Exception as e:  # noqa: BLE001
            log.warning("Qo'ng'iroq: xabar yuborilmadi (%s)", self.who, exc_info=True)
            item["status"] = "failed"
            return f"Xabar yuborilmadi ({type(e).__name__}). Suhbatdoshga buni ayt."
        item["status"], item["text"] = "sent", text
        log.info("Qo'ng'iroq: %s ga Telegramda xabar yuborildi (%d belgi)", self.who, len(text))
        return "Xabar Telegramda yuborildi."

    async def deliver_pending(self) -> None:
        """Qo'ng'iroq yopilganda hali yuborilmay qolgan send_message xabarlari (end_call bilan birga kelgan)."""
        for item in self.outbox:
            if item["status"] in ("pending", "sending"):
                await self.deliver(item)

    def end(self, reason: str) -> None:
        if not self.ended.is_set():
            self.reason = reason
            self.ended.set()

    # --------------------------------------------------- asosiy sikl
    async def _answer(self) -> bool:
        """Qo'ng'iroqni qabul qiladi (play + record). Nomzod shu payt go'shakni qo'ysa — darhol to'xtaydi → False."""
        mgr, deps = self.mgr, self.mgr.deps

        async def connect() -> None:
            media = deps.MediaStream(deps.ExternalMedia.AUDIO, deps.AudioParameters(TG_RATE, 1))
            if self.purpose is not None:
                # Chiquvchi: play() shaxsiy chat (user_id > 0) uchun P2P qo'ng'iroq so'raydi va javobni kutadi.
                await mgr.call.play(self.chat_id, media, deps.CallConfig(timeout=RING_TIMEOUT_S))
            else:
                await mgr.call.play(self.chat_id, media)
            await mgr.call.record(self.chat_id, deps.RecordStream(True, deps.AudioParameters(TG_RATE, 1)))

        answer = asyncio.create_task(connect())
        waiter = asyncio.create_task(self.ended.wait())
        try:
            await asyncio.wait({answer, waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (answer, waiter):
                t.cancel()
            await asyncio.gather(answer, waiter, return_exceptions=True)
        if self.ended.is_set():
            return False
        if self.purpose is not None and answer.exception() is not None:
            e = answer.exception()
            name = type(e).__name__
            from .callsched import tg_error_result
            mapped = tg_error_result(e)       # maxfiylik, flood, bloklangan — rahbarga aniq sabab
            self.dial_result = {"TimedOutAnswer": "no_answer", "CallDeclined": "no_answer",
                                "CallBusy": "busy"}.get(name) or (
                mapped if mapped in ("privacy", "flood", "blocked") else "failed")
            log.info("Chiquvchi qo'ng'iroq ulanmadi (%s): %s", self.who, name)
            self.end(self.dial_result)
            return False
        answer.result()   # play/record xatosi shu yerda ko'tariladi
        return True

    async def run(self) -> None:
        mgr = self.mgr
        try:
            # Avval qabul qilamiz, keyin Gemini: jiringlash paytida go'shak qo'yilsa Live sessiyasi ochilmaydi.
            if not await self._answer():
                return
            self.answered = True
            self.started = time.monotonic()
            log.info("Qo'ng'iroq qabul qilindi: %s", self.who)
            owner_id = self.chat_id if self.owner else None
            self.known = (bool(owner_memory_text(mgr.rec, owner_id)) if self.owner
                          else contacted_before(mgr.rec, self.cand))
            config = live_config(mgr.rec, self.cand, self.minutes, self.silence_ms, owner=self.owner,
                                 purpose=self.purpose, owner_id=owner_id, known=self.known)
            async with mgr.live_factory(mgr.rec, self.model, config) as live:
                self.connected = True
                if self.purpose is not None:   # chiquvchi: agent birinchi gapiradi (suhbatdosh "Alo" deyishi mumkin)
                    await live.send_client_content(turns={"role": "user", "parts": [{"text": self.outbound_cue()}]},
                                                   turn_complete=True)
                # Vazifalar Live sessiyasi yopilishidan OLDIN to'xtatiladi (yopilgan sessiyaga yozmasin).
                tasks: list[asyncio.Task] = []
                try:
                    tasks += [asyncio.create_task(c) for c in
                              (self._sender(live), self._receiver(live), self._pacer(), self._timer(live))]
                    if self.tts is not None:
                        tasks.append(asyncio.create_task(self.tts.run()))
                    tasks.append(asyncio.create_task(self._opening(live) if self.purpose is None
                                                     else asyncio.sleep(0)))
                    opening = tasks[-1]
                    waiter = asyncio.create_task(self.ended.wait())
                    tasks.append(waiter)
                    while True:
                        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        failed = [t for t in done if t is not waiter and not t.cancelled() and t.exception()]
                        for t in failed:
                            log.error("Qo'ng'iroq xatosi: %r", t.exception())
                            self.end("error")
                        if self.ended.is_set() or failed or done != {opening}:
                            break
                        tasks.remove(opening)   # salomlashish vazifasi o'z ishini tugatdi — kutishda davom etamiz
                    self.end(self.reason or "finished")
                finally:
                    for t in tasks:
                        t.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as e:  # noqa: BLE001
            log.exception("Qo'ng'iroq xatosi (%s)", self.who)
            self.error = f"{type(e).__name__}: {e}"[:300]
            self.end("error")
        finally:
            try:
                await mgr.hang_up(self.chat_id)
                await self.deliver_pending()
            except Exception:  # noqa: BLE001
                log.warning("Qo'ng'iroq: yakuniy xabarlar yuborilmadi", exc_info=True)
            finally:
                self.save()
            if self.answered and not self.connected and self.reason == "error":
                # Qo'ng'iroq ulandi, lekin AI ulanmadi — suhbatdosh jimlikni eshitib uzildi. Rahbarga aytamiz.
                try:
                    await mgr.rec.notify(f"⚠️ Qo'ng'iroq ({self.who}) ulandi, lekin AI (Gemini Live) ulanmadi va "
                                         f"qo'ng'iroq uzildi. Sabab: {self.error or 'noma`lum'}. Sozlamalar → AI "
                                         "bo'limida kalit va jonli qo'ng'iroq modelini tekshiring.")
                except Exception:  # noqa: BLE001
                    log.warning("Rahbarga xabar yuborilmadi", exc_info=True)

    def save(self) -> None:
        rec, cid = self.mgr.rec, self.cand["id"]
        secs = int(time.monotonic() - self.started) if self.connected else 0
        dur = f"{secs // 60}:{secs % 60:02d}"
        log.info("Qo'ng'iroq kadrlari (%s): qurilmalar %s, Geminiga yuborildi %d, aks-sado sababli tashlandi %d",
                 self.who, dict(self.frames_by_device) or "{}", self.forwarded, self.dropped_echo)
        if self.owner:
            self._save_owner(secs, dur)
            return
        try:
            spoken = [(role, text.strip()) for role, text in self.turns if text.strip()]
            for role, text in spoken:
                rec.db.add_message(cid, role, text, kind="call")
            for item in self.outbox:
                if item["status"] == "sent":    # qo'ng'iroq paytida Telegramda yuborilgan matn — yozishmada ham bo'lsin
                    rec.db.add_message(cid, "agent", item["text"])
            # Yakunlovchi qayd (agent nomidan): nomzodning so'nggi gapi "javobsiz xabar" bo'lib qolib,
            # fon vazifasi unga avtomatik matnli javob yubormasin. Faqat qo'ng'iroq haqiqatan bo'lgan bo'lsa —
            # ulanmagan qo'ng'iroq (kalit yo'q, play xatosi, Gemini xatosi) javobsiz matnni "yutib" yubormasin.
            if self.connected and (spoken or secs > 0):
                rec.db.add_message(cid, "agent", f"[Telefon qo'ng'irog'i yakunlandi — {dur}]", kind="call")
            rec.db.log(cid, "call", f"{secs}s, {self.model}, {self.reason}")
            self._save_usage(secs)
        except Exception:  # noqa: BLE001
            log.exception("Qo'ng'iroq matni saqlanmadi (nomzod #%s)", cid)
        log.info("Qo'ng'iroq tugadi: nomzod #%s, davomiyligi %s, model %s, sabab %s", cid, dur, self.model,
                 self.reason)

    def _save_usage(self, secs: int) -> None:
        """Xarajat: tokenlar (audio qismi alohida — narxi qimmatroq) va daqiqalar (panelda ko'rinadi)."""
        u = self.usage
        if any(u.values()) or secs:
            self.mgr.rec.db.add_usage(self.model, "call", u["in"], u["out"], u["cached"], 0,
                                      audio_in=u["audio_in"], audio_out=u["audio_out"], seconds=secs)

    def _save_owner(self, secs: int, dur: str) -> None:
        """Rahbar qo'ng'irog'i: nomzod yozishmasiga hech narsa yozilmaydi — hodisa, xarajat va qisqa matn
        (keyingi qo'ng'iroq va Telegram suhbatida agent nima deyilganini eslashi uchun)."""
        rec = self.mgr.rec
        try:
            if self.connected:
                rec.db.log(None, "owner_call", f"{secs}s, {self.model}, {self.reason}")
                remember_owner_call(rec, self.chat_id, self.turns, dur=dur, purpose=self.purpose,
                                    tasks=[x["text"] for x in self.tasks_given])
            sent = sum(1 for x in self.outbox if x["status"] == "sent")
            if sent:
                rec.db.log(None, "owner_call_message", f"{sent} ta xabar yuborildi")
            self._save_usage(secs)
        except Exception:  # noqa: BLE001
            log.exception("Rahbar qo'ng'irog'i qaydi saqlanmadi")
        log.info("Rahbar qo'ng'irog'i tugadi: davomiyligi %s, model %s, sabab %s", dur, self.model, self.reason)


class CallManager:
    """PyTgCalls ni Telethon mijoziga ulaydi va kiruvchi qo'ng'iroqlarni boshqaradi (bir vaqtda bitta)."""

    def __init__(self, rec, client, *, deps: Deps | None = None, live_factory: Callable | None = None,
                 settings_reader: Callable[[], dict] | None = None, get_user: Callable | None = None,
                 resolver: Callable | None = None, sender: Callable | None = None,
                 speaker_factory: Callable | None = None):
        self.rec, self.client = rec, client
        self.speaker_factory = speaker_factory or default_speaker_factory   # 3.11.0: ElevenLabs ovozi
        self.deps = deps
        self.live_factory = live_factory or default_live_factory
        self.settings_reader = settings_reader or (lambda: live_settings(rec.settings.workspace))
        self.get_user = get_user or client.get_entity
        self.resolver = resolver          # async (cand) → Telegram User (@username / telefon bo'yicha)
        self.sender = sender              # async (chat_id, text) — qo'ng'iroqdagi odamga Telegram xabari
        self.call = None
        self.active: CallSession | None = None
        self._tasks: set[asyncio.Task] = set()
        self._stopping = False

    def eleven_wanted(self, conf: dict) -> bool:
        """3.12.1: «eleven» — doim; «gemini» — hech qachon; «auto» (standart) — ElevenLabs kaliti bor va
        «Barcha ovozli javoblar ElevenLabs ovozida» yoqilgan bo'lsa (ovozli xabarlar bilan bir xil ovoz)."""
        mode = conf.get("live_voice") or "auto"
        if mode in ("eleven", "gemini"):
            return mode == "eleven"
        try:
            from .phone.book import PhoneBook
            book = PhoneBook(self.rec.db, self.rec.settings.workspace_dir)
            return bool(book.api_key()) and book.settings().get("eleven_voice", True) is not False
        except Exception:  # noqa: BLE001
            return False

    def attach_speaker(self, session: "CallSession", conf: dict) -> None:
        """3.11.0: ElevenLabs ovozi kerak bo'lsa (yuqoriga qarang) va kalit bo'lsa — qo'ng'iroq shu ovozda."""
        if not self.eleven_wanted(conf):
            log.info("Qo'ng'iroq ovozi: Gemini Live (sozlama: %s)", conf.get("live_voice") or "auto")
            return
        try:
            session.tts = self.speaker_factory(self.rec, session)
        except Exception as e:  # noqa: BLE001
            log.warning("Qo'ng'iroq: ElevenLabs ovozi ulanmadi — Gemini ovozi ishlatiladi", exc_info=True)
            voice_error(self.rec, f"{type(e).__name__}: {e}")
            session.tts = None
        if session.tts is None:
            voice_error(self.rec, "no_key")
        log.info("Qo'ng'iroq ovozi: %s", "ElevenLabs" if session.tts is not None else "Gemini Live (ElevenLabs ulanmadi)")

    @property
    def busy(self) -> bool:
        """Jonli qo'ng'iroq davom etmoqda (yoki ulanmoqda) — arzon tekshiruv (masalan, yangilanishdan oldin)."""
        return self.active is not None

    @property
    def ready(self) -> bool:
        """Chiquvchi qo'ng'iroq qilish mumkin: PyTgCalls ishga tushgan va sozlama hozir ham yoqilgan."""
        return self.call is not None and bool(self.settings_reader().get("live_calls"))

    def _over_budget(self) -> bool:
        """Kunlik AI xarajati chegarasi to'lganmi (Sozlamalar → AI). Testlardagi soxta rec'da — yo'q."""
        llm = getattr(self.rec, "llm", None)
        check = getattr(llm, "over_budget", None)
        try:
            return bool(check()) if callable(check) else False
        except Exception:  # noqa: BLE001
            return False

    async def place_call(self, user_id: int, *, owner: bool, cand: dict | None, purpose: str) -> str:
        """Chiquvchi shaxsiy qo'ng'iroq. → "done" | "no_answer" | "busy" | "failed" | "busy_local" | "disabled".
        Agent javobdan keyin birinchi gapiradi (maqsadni aytadi). Bir vaqtda bitta qo'ng'iroq."""
        if self.active is not None:
            return "busy_local"
        if not self.ready:
            return "disabled"
        if owner and int(user_id) not in [int(x) for x in (self.rec.settings.tg_owner_ids or [])]:
            log.warning("Rahbar qo'ng'irog'i rad etildi: %s rahbarlar ro'yxatida yo'q", user_id)
            return "not_owner"
        if not self.has_key():
            return "no_key"
        if self._over_budget():
            return "budget"
        conf = self.settings_reader()
        session = CallSession(self, int(user_id), cand if (cand and not owner) else {"id": None},
                              conf["live_model"], int(conf["live_max_minutes"]),
                              int(conf.get("live_silence_ms") or DEFAULT_LIVE_SILENCE_MS))
        session.owner, session.purpose = bool(owner), purpose or ""
        self.attach_speaker(session, conf)
        self.active = session
        try:
            await session.run()
        except Exception:  # noqa: BLE001
            log.exception("Chiquvchi qo'ng'iroq xatosi")
            return "failed"
        finally:
            self.active = None
        if session.connected:
            return "done"
        return session.dial_result or "failed"

    async def resolve_user(self, cand: dict) -> int:
        """Nomzodning Telegram ID si. @username yoki telefon bo'lsa — Telegramdan topadi (resolver).
        Topilmasa ValueError; Telegram xatolari (FloodWait, PeerFlood, ...) o'zgarishsiz ko'tariladi."""
        ext = str(cand.get("external_id") or "")
        if ext.lstrip("-").isdigit():
            return int(ext)
        if self.resolver is None:
            raise ValueError(f"Telegram manzilini aniqlab bo'lmadi: {ext}")
        ent = await self.resolver(cand)
        if ent is None or getattr(ent, "title", None) is not None or getattr(ent, "bot", False):
            raise ValueError(f"{ext} — shaxsiy Telegram akkaunti emas")
        return int(ent.id)

    async def send_text(self, chat_id: int, text: str) -> None:
        """Qo'ng'iroqdagi odamga (faqat shu chat_id ga) matnli Telegram xabari."""
        if self.sender is not None:
            await self.sender(chat_id, text)
            return
        if self.client is None:
            raise RuntimeError("Telegram mijozi yo'q")
        await self.client.send_message(chat_id, text, link_preview=False)

    def has_key(self) -> bool:
        """Gemini kaliti bormi (faqat haqiqiy Gemini ulanishi uchun; testlardagi soxta ulanish kalit talab qilmaydi)."""
        if self.live_factory is not default_live_factory:
            return True
        try:
            return bool(self.rec.settings.refresh_gemini_key())
        except Exception:  # noqa: BLE001
            return False

    def owner_lookup(self, session: "CallSession", name: str, args: dict) -> str:
        """Rahbar qo'ng'irog'idagi Gemini funksiyalari: nomzod qidirish va tafsilot (faqat o'qish)."""
        import json

        from .admin import candidate_details, find_candidates
        if not session.owner:
            return "Faqat rahbar qo'ng'irog'ida mumkin."
        if name == "give_task":
            return self.owner_task(session, str(args.get("instruction") or ""))
        try:
            if name == "find_candidates":
                rows = find_candidates(self.rec, str(args.get("query") or ""), 10)
                return json.dumps(rows, ensure_ascii=False) if rows else "Hech kim topilmadi."
            d = candidate_details(self.rec, int(args.get("candidate_id")), n_messages=25, chars=600)
            return json.dumps(d, ensure_ascii=False) if d else "Nomzod topilmadi."
        except Exception as e:  # noqa: BLE001
            log.warning("Rahbar qo'ng'irog'i: %s bajarilmadi", name, exc_info=True)
            return f"Xato: {e}"

    async def owner_admin(self, session: "CallSession", name: str, args: dict) -> str:
        """Rahbar qo'ng'irog'idagi to'g'ridan-to'g'ri amal: Telegramdagi rahbar chati bilan bir xil admin vositasi."""
        if not session.owner or name not in OWNER_CALL_ADMIN_TOOLS:
            return "Faqat rahbar qo'ng'irog'ida mumkin."
        admin = getattr(self.rec, "admin", None)
        if admin is None:
            return "Bu amal hozir mavjud emas."
        try:
            text, files = await admin.call_tool(str(session.chat_id), name, args)
        except Exception as e:  # noqa: BLE001
            log.warning("Rahbar qo'ng'irog'i: %s bajarilmadi", name, exc_info=True)
            return f"Xato: {e}"
        self.rec.db.log(None, "owner_call_action", f"{name}: {str(text)[:300]}")
        if files:
            try:
                await self.rec.notify(f"📞 Qo'ng'iroqda so'ralgan fayllar ({name})", files)
                text += f"\n({len(files)} ta fayl rahbarga Telegramda yuborildi)"
            except Exception:  # noqa: BLE001
                log.warning("Qo'ng'iroq: fayllar yuborilmadi", exc_info=True)
        return str(text)[:6000]

    def owner_task(self, session: "CallSession", instruction: str) -> str:
        """Qo'ng'iroqda berilgan topshiriq: reja fonda tuziladi va rahbarga Telegramda yuboriladi."""
        from . import planner
        instruction = instruction.strip()
        if len(instruction) < 5:
            return "Topshiriq matni bo'sh — rahbardan nima qilish kerakligini aniq so'ra."
        rec = self.rec
        given = getattr(session, "tasks_given", None)
        if given is not None:
            given.append({"text": instruction})

        async def go() -> None:
            try:
                plan = await planner.create_plan(rec, instruction, source="call", created_by=f"call:{session.chat_id}")
                await rec.notify("📞 Qo'ng'iroqda bergan topshirig'ingiz bo'yicha:\n\n" + planner.format_plan(plan))
            except Exception as e:  # noqa: BLE001
                log.exception("Qo'ng'iroqdagi topshiriq bo'yicha reja tuzilmadi")
                await rec.notify(f"⚠️ Qo'ng'iroqda bergan topshirig'ingiz bo'yicha reja tuzilmadi: {e}\n"
                                 f"Topshiriq: {instruction}\nIltimos, uni shu yerga matn bilan yozing.")
        t = asyncio.create_task(go(), name="owner-task-plan")
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return "Topshiriq qabul qilindi: reja tuzilib, rahbarga Telegramda yuboriladi."

    def reschedule(self, session: "CallSession", args: dict) -> str:
        """Gemini reschedule_call: nomzod aytgan vaqtga yangi rejalashtirilgan qo'ng'iroq."""
        from . import callsched
        cid = (session.cand or {}).get("id")
        if session.owner or cid is None:
            return "Faqat nomzod qo'ng'irog'ida mumkin."
        try:
            row = callsched.schedule(self.rec, target="candidate", when=str(args.get("when") or ""),
                                     purpose=session.purpose or "", candidate_id=cid, created_by="call")
        except ValueError as e:
            return str(e)
        return f"Qo'ng'iroq {callsched.local_str(self.rec, row['due_at'])} ga ko'chirildi."

    async def start(self) -> bool:
        """Sozlama yoqilgan va kutubxonalar yuklangan bo'lsa — PyTgCalls ishga tushadi. Aks holda hech narsa qilmaydi."""
        if not self.settings_reader().get("live_calls"):
            return False
        self.deps = self.deps or load_deps()
        if self.deps is None:
            return False
        self.call = self.deps.PyTgCalls(self.client)
        self.call.on_update()(self.on_update)
        await self.call.start()
        log.info("Jonli qo'ng'iroqlar yoqildi (model: %s)", self.settings_reader().get("live_model"))
        return True

    async def on_update(self, _client, update) -> None:
        d = self.deps
        try:
            if isinstance(update, d.StreamFrames):
                s = self.active
                if s and update.chat_id == s.chat_id and update.direction == d.Direction.INCOMING:
                    dev = getattr(update.device, "name", str(update.device))
                    s.frames_by_device[dev] += len(update.frames)
                    # record(RecordStream) PLAYBACK rejimida faqat MICROPHONE manbasini o'rnatadi (speaker=None):
                    # suhbatdoshning ovozi — INCOMING/MICROPHONE. SPEAKER kadrlari kutilmaydi va o'zimizning chiqish
                    # ovozimiz (loopback) bo'lishi mumkin — Geminiga yuborilmaydi, faqat sanaladi.
                    if update.device == d.Device.MICROPHONE:
                        for f in update.frames:
                            s.feed(f.frame)
            elif isinstance(update, d.ChatUpdate):
                st = update.status
                if st & d.ChatUpdate.Status.INCOMING_CALL and not self._stopping:
                    t = asyncio.create_task(self.handle_incoming(update.chat_id))
                    self._tasks.add(t)
                    t.add_done_callback(self._tasks.discard)
                elif st & d.ChatUpdate.Status.DISCARDED_CALL and self.active and update.chat_id == self.active.chat_id:
                    s = self.active
                    if s.purpose is not None and not s.connected and not s.dial_result:
                        # chiquvchi qo'ng'iroq jiringlash paytida rad etildi / band
                        s.dial_result = "busy" if st & d.ChatUpdate.Status.BUSY_CALL else "no_answer"
                    s.end("candidate_hangup")
        except Exception:  # noqa: BLE001
            log.exception("Qo'ng'iroq hodisasi xatosi")

    async def stop(self) -> None:
        """Agent to'xtaydi / qayta ishga tushadi (Telethon uzilishidan OLDIN chaqiriladi): faol qo'ng'iroq tugatiladi
        (matni saqlanadi), vazifalar bekor qilinib kutiladi, qo'ng'iroqdan chiqiladi. Xatolar yutiladi."""
        self._stopping = True
        try:
            s = self.active
            if s is not None:
                s.end("agent_stopped")
            tasks = list(self._tasks)
            if tasks:
                await asyncio.wait(tasks, timeout=STOP_GRACE_S)   # odatda o'zi yopilib, matnni saqlaydi
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if s is not None:
                await self.hang_up(s.chat_id)
        except Exception:  # noqa: BLE001
            log.warning("Jonli qo'ng'iroqlarni to'xtatishda xato", exc_info=True)

    async def hang_up(self, chat_id: int) -> None:
        try:
            await self.call.leave_call(chat_id)
        except Exception:  # noqa: BLE001 — qo'ng'iroq allaqachon tugagan bo'lishi mumkin
            pass

    def is_owner(self, user) -> bool:
        """HR rahbari (settings.tg_owner_ids) yoki akkauntning o'zi."""
        return bool(getattr(user, "is_self", False)) or getattr(user, "id", None) in (self.rec.settings.tg_owner_ids or [])

    async def resolve_candidate(self, chat_id: int, user=None) -> dict | None:
        """Matnli xabardagidek: Telegram ID → @username bo'yicha topadi, bo'lmasa yangi nomzod yaratadi."""
        from .telegram_agent import tg_name
        db = self.rec.db
        user = user if user is not None else await self.get_user(chat_id)
        if getattr(user, "bot", False) or getattr(user, "is_self", False):
            return None
        uname = getattr(user, "username", None)
        cand = db.find_candidate("telegram", user.id)
        if cand is None and uname:
            cand = db.find_candidate("telegram", f"@{uname.lower()}")
            if cand:
                db.update_external_id(cand["id"], user.id)
        if cand is None:
            cand = db.create_candidate("telegram", user.id, username=uname, full_name=tg_name(user),
                                       stage="new", source="inbound")
        return db.get_candidate(cand["id"])

    async def handle_incoming(self, chat_id: int) -> str:
        """→ "disabled" | "busy" | "skipped" | "done" (testlar uchun)."""
        conf = self.settings_reader()
        if not conf.get("live_calls"):
            return "disabled"          # Telegram odatdagidek jiringlaydi
        if getattr(self.rec, "paused", False):
            log.info("Kiruvchi qo'ng'iroq qabul qilinmadi: AI pauzada")
            return "paused"            # 2.6.5: umumiy pauza — agent go'shakni ko'tarmaydi, Telegram odatdagidek jiringlaydi
        if not self.has_key():
            log.warning("Kiruvchi qo'ng'iroq qabul qilinmadi: Gemini API kaliti yo'q")
            return "no_key"            # qabul qilinmaydi — Telegram odatdagidek jiringlaydi
        if self._over_budget():
            log.warning("Kiruvchi qo'ng'iroq qabul qilinmadi: kunlik AI xarajati chegarasi to'lgan")
            return "budget"            # qabul qilinmaydi — Telegram odatdagidek jiringlaydi
        if self.active is not None:
            await self.hang_up(chat_id)  # band — ikkinchi qo'ng'iroq rad etiladi
            log.info("Qo'ng'iroq rad etildi (boshqa qo'ng'iroq davom etyapti): %s", chat_id)
            return "busy"
        session = CallSession(self, chat_id, {"id": None}, conf["live_model"], int(conf["live_max_minutes"]),
                              int(conf.get("live_silence_ms") or DEFAULT_LIVE_SILENCE_MS))
        self.attach_speaker(session, conf)
        self.active = session          # nomzodni topish paytida ham band hisoblanadi
        try:
            user = await self.get_user(chat_id)
            if self.is_owner(user):
                session.owner = True   # rahbar: nomzod yaratilmaydi, should_reply tekshirilmaydi
            else:
                cand = await self.resolve_candidate(chat_id, user)
                if cand is not None and cand.get("stage") in NO_CALL_STAGES:
                    log.info("Qo'ng'iroq ko'tarilmadi: nomzod #%s rad etilgan", cand["id"])
                    self.rec.db.log(cand["id"], "call_ignored", "rad etilgan nomzod — qo'ng'iroq ko'tarilmadi")
                    return "rejected"  # rad etilgan — agent qo'ng'iroqni ko'tarmaydi
                from . import screening
                if cand is not None and self.rec.should_reply(cand) and not screening.call_allowed(self.rec.cfg, cand):
                    # API tejash: saralash avval yozishmada — qo'ng'iroq ko'tarilmaydi, bir marta qisqa matn yoziladi
                    log.info("Qo'ng'iroq ko'tarilmadi: nomzod #%s hali yozishmada saralanmoqda", cand["id"])
                    self.rec.db.log(cand["id"], "call_ignored", "saralash yozishmada — qo'ng'iroq ko'tarilmadi")
                    await screening.after_ignored_call(self.rec, cand)
                    return "text_first"
                if cand is None or not self.rec.should_reply(cand):
                    return "skipped"   # HR qo'lda boshqaryapti / AI pauzada — qabul qilinmaydi
                session.cand = cand
            if session.ended.is_set():
                return "skipped"       # nomzodni topish paytida go'shakni qo'ydi — run() chaqirilmaydi
            await session.run()
            return "done"
        except Exception:  # noqa: BLE001
            log.exception("Kiruvchi qo'ng'iroq xatosi")
            await self.hang_up(chat_id)
            return "error"
        finally:
            self.active = None
