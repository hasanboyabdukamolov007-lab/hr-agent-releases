"""Rahbar/HR uchun AI-yordamchi: tabiiy tilda savol-buyruqlar, vositalar (tools) orqali bazaga murojaat."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from . import reports
from .llm import LLMError
from .stages import STAGES, label

if TYPE_CHECKING:
    from .core import Recruiter

log = logging.getLogger("recruiter.admin")
HISTORY_TURNS = 12


def _tool(name: str, description: str, props: dict, required: list[str] | None = None) -> dict:
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props,
                             "required": required if required is not None else list(props),
                             "additionalProperties": False}}


NULL_STR = {"type": ["string", "null"]}
TOOLS = [
    _tool("pipeline_overview", "Umumiy holat: bosqichlar va vakansiyalar bo'yicha nomzodlar soni, e'tibor talab "
          "qiladiganlar, AI xarajati.", {}),
    _tool("list_candidates", "Nomzodlar ro'yxati (ball bo'yicha tartiblangan). Filtrlar ixtiyoriy (null).",
          {"vacancy": {**NULL_STR, "description": "vakansiya slug'i yoki null"},
           "stage": {**NULL_STR, "description": "bosqich kodi yoki null"},
           "name_query": {**NULL_STR, "description": "ism/username/telefon bo'yicha qidiruv yoki null"},
           "limit": {"type": "integer", "description": "nechta (1–50)"}}),
    _tool("candidate_details", "Bitta nomzod: profil, baholash (mezonlar, dalillar), so'nggi yozishma.",
          {"candidate_id": {"type": "integer"}}),
    _tool("candidate_conversation", "Nomzod bilan yozishmaning to'liq matni (matn, ovozli xabar matni, qo'ng'iroq "
          "matni, HR yozganlari). Eng oxirgi `limit` ta xabar, eskisidan yangisiga.",
          {"candidate_id": {"type": "integer"}, "limit": {"type": "integer", "description": "nechta xabar (1–200)"}}),
    _tool("list_hiring_tasks", "HR topshiriqlari: vakansiya, kerakli soni, dedlayn, holat va jarayon.", {}),
    _tool("schedule_call", "Agent Telegram orqali o'zi ovozli qo'ng'iroq qilishini rejalashtirish (FAQAT rahbar aniq "
          "so'raganda). target='candidate' — nomzodga (faqat ish vaqtida): tizimdagi nomzod uchun candidate_id; "
          "tizimda yo'q odam uchun candidate_id=null va contact (@username, t.me/username yoki +998... telefon) — "
          "agent uni Telegramdan topadi va yangi nomzod yozuvini yaratadi. target='owner' — shu rahbarning o'ziga. "
          "when — mahalliy vaqt: 'hozir', 'bugun 15:30', 'ertaga 10:00', 'juma 11:00', '16.12.2026 10:00'. "
          "purpose — qo'ng'iroq maqsadi (agent suhbatni shundan boshlaydi).",
          {"target": {"type": "string", "enum": ["candidate", "owner"]},
           "candidate_id": {"type": ["integer", "null"], "description": "tizimdagi nomzod id (aks holda null)"},
           "contact": {"type": ["string", "null"],
                       "description": "tizimda yo'q odam: @username, t.me/username yoki +998901234567 (aks holda null)"},
           "name": {"type": ["string", "null"], "description": "yangi odamning ismi, rahbar aytgan bo'lsa"},
           "when": {"type": "string"}, "purpose": {"type": "string"}}),
    _tool("list_scheduled_calls", "Rejalashtirilgan qo'ng'iroqlar: kutilayotganlar va oxirgi natijalar.", {}),
    _tool("cancel_scheduled_call", "Kutilayotgan rejalashtirilgan qo'ng'iroqni bekor qilish.",
          {"call_id": {"type": "integer"}}),
    _tool("shortlist_report", "Vakansiya bo'yicha eng mos nomzodlar va moslik mezonlari. with_files=true bo'lsa "
          "Excel va Word hisobot fayllari ham yuboriladi.",
          {"vacancy": {"type": "string"}, "top_n": {"type": "integer"}, "with_files": {"type": "boolean"}}),
    _tool("set_stage", "Nomzod bosqichini o'zgartirish (masalan: hired, rejected, reserve).",
          {"candidate_id": {"type": "integer"}, "stage": {"type": "string", "enum": list(STAGES)},
           "note": {"type": "string"}}),
    _tool("invite_to_interview", "Nomzodni yuzma-yuz suhbatga taklif qilish: nomzodga xabar yuboriladi va bosqich "
          "'Suhbat belgilangan' bo'ladi.",
          {"candidate_id": {"type": "integer"}, "when": {"type": "string", "description": "sana va vaqt, masalan "
                                                                                          "'11-dekabr, 15:00'"},
           "extra": {"type": "string", "description": "qo'shimcha ma'lumot yoki bo'sh qator"}}),
    _tool("message_candidate", "Nomzodga HR nomidan aniq xabar yuborish. voice=true — Telegramda ovozli xabar qilib "
          "yuboriladi (matni ostida yoziladi); rahbar 'ovozli yubor' desa true.",
          {"candidate_id": {"type": "integer"}, "text": {"type": "string"},
           "voice": {"type": "boolean", "description": "true — ovozli xabar, false — oddiy matn"}}),
    _tool("send_form", "Sozlamalarda yuklangan ishga qabul anketasi faylini nomzod(lar)ga hozir yuborish (anketa xabari "
          "bilan). Agent keyin to'ldirilgan anketani kutadi. Rahbar 'anketa yubor' desa ishlat.",
          {"candidate_ids": {"type": "array", "items": {"type": "integer"}, "description": "nomzodlar id si (1–50)"}}),
    _tool("set_ai_paused", "Shu nomzod bilan AI suhbatini to'xtatish (paused=true) yoki qayta yoqish (false).",
          {"candidate_id": {"type": "integer"}, "paused": {"type": "boolean"}}),
    _tool("reevaluate", "Nomzodni qayta baholash (yozishma o'zgargan bo'lsa).", {"candidate_id": {"type": "integer"}}),
    _tool("vacancy_post", "Vakansiya uchun Telegram e'lon matnini tayyorlash.", {"vacancy": {"type": "string"}}),
    _tool("approve_outreach", "Kanallardan topilgan nomzodlarga (Topilgan bosqichi) agent yozishini tasdiqlash.",
          {"vacancy": {**NULL_STR, "description": "vakansiya yoki null (hammasi)"},
           "limit": {"type": "integer"}}),
    _tool("reject_candidate", "Nomzodni rad etish: bosqich 'Rad etilgan' bo'ladi va nomzodga muloyim javob "
          "yuboriladi (sabab va ball aytilmaydi).", {"candidate_id": {"type": "integer"}}),
    _tool("create_hiring_task", "HR rahbari topshirig'i: N ta xodim, dedlayn bilan. Agent shu vakansiya bo'yicha "
          "nomzod qidiradi, suhbatlashadi, saralaydi va tayyor ro'yxatni topshiradi.",
          {"vacancy": {"type": "string", "description": "vakansiya slug'i (mavjudlaridan)"},
           "headcount": {"type": "integer"}, "deadline": {"type": "string", "description": "YYYY-MM-DD"},
           "note": {"type": "string", "description": "qo'shimcha talab yoki bo'sh qator"}}),
    _tool("create_plan", "Rahbar ko'p bosqichli HR topshirig'i berdi (bir nechta amal, kutish yoki natija yig'ish "
          "kerak): agent topshiriqni qayta aytadi, bosqichma-bosqich reja tuzadi va uni o'zi bajaradi. Natija — "
          "rahbarga ko'rsatiladigan reja matni.",
          {"instruction": {"type": "string", "description": "rahbar topshirig'i, uning so'zlariga yaqin, to'liq"}}),
    _tool("revise_plan", "Mavjud rejaga rahbar javobi/o'zgarishi: savollarga javob berdi yoki rejani o'zgartirmoqchi.",
          {"plan_id": {"type": "integer"}, "extra": {"type": "string", "description": "rahbar aytgan qo'shimcha"}}),
    _tool("approve_plan", "Rahbar rejani tasdiqladi ('ha', 'boshla', 'tasdiqlayman') — bajarish boshlanadi. FAQAT "
          "rahbar aniq tasdiqlagandan keyin.", {"plan_id": {"type": "integer"}}),
    _tool("cancel_plan", "Rejani bekor qilish.", {"plan_id": {"type": "integer"}}),
    _tool("pause_plan", "Bajarilayotgan rejani pauza qilish.", {"plan_id": {"type": "integer"}}),
    _tool("resume_plan", "To'xtagan yoki pauzadagi rejani davom ettirish (xato qadam qayta uriniladi).",
          {"plan_id": {"type": "integer"}}),
    _tool("list_plans", "Rahbar topshiriqlari bo'yicha rejalar va ularning qadamlari holati.", {}),
    _tool("plan_details", "Bitta reja: qadamlar va natijalar.", {"plan_id": {"type": "integer"}}),
    _tool("propose_config_change", "Sozlamani o'zgartirish taklifini tayyorlash (saqlamaydi): yangi vakansiya, maosh, "
          "talablar, testlar, ish tartibi, FAQ, vakansiyani yopish va h.k. Rahbar yuborgan fayllar ham hisobga "
          "olinadi. Natijani rahbarga ko'rsatib, tasdiq so'ra.",
          {"instruction": {"type": "string", "description": "rahbar ko'rsatmasi, uning so'zlariga yaqin"}}),
    _tool("apply_config_change", "Tayyorlangan sozlama taklifini saqlash (confirm=true) yoki bekor qilish (false). "
          "FAQAT rahbar aniq tasdiqlagandan keyin.", {"confirm": {"type": "boolean"}}),
    _tool("ask_claude", "Ishni Claude'ga topshirish (3.1.0): rahbar «Claude uchun prompt yoz», «buni Claude'ga ber» "
          "desa yoki katta yozma/tahliliy ishni Claude'da bajarishni so'rasa. Sen topshiriqni tushunib, Claude uchun "
          "MUSTAQIL to'liq prompt yozasan: kontekst (kompaniya, vaziyat), aniq vazifa, natija formati va hajmi, "
          "cheklovlar, javob tili. Claude bu suhbatni ko'rmaydi — kerakli ma'lumotni promptga yoz "
          "(vositalardan olib); shaxsiy ma'lumot (telefon, manzil) faqat ish uchun zarur bo'lsa. Prompt navbatga tushadi; rahbar Claude "
          "Desktop'da «HR-Agent topshiriqlarini ol» desa, Claude bajaradi va javob rahbarga keladi.",
          {"title": {"type": "string", "description": "qisqa nom (5–10 so'z)"},
           "prompt": {"type": "string", "description": "Claude uchun to'liq prompt matni"}}),
    _tool("claude_answers", "Claude'ga berilgan topshiriqlar va ularning javoblari. task_id berilsa — shu "
          "topshiriqning to'liq javobi (rahbar «Claude javobi #3» desa yoki javob asosida ish davom etsa).",
          {"task_id": {"type": ["integer", "null"], "description": "topshiriq raqami yoki null (oxirgilari)"},
           "limit": {"type": "integer", "description": "nechta (1–20), task_id null bo'lsa"}}),
    _tool("voice_reply", "Rahbar javobni, hisobotni yoki xabarnomalarni O'ZIGA ovozli xabar qilib yuborishni "
          "so'raganda chaqir (nomzodlarga emas). Javobing ovozli xabar bo'lib, matni ostida yuboriladi — shuning "
          "uchun 'ovoz yubora olmayman' dema. mode: 'once' — faqat shu javob; 'always' — bundan keyin barcha javob va "
          "xabarnomalar ovozli; 'mirror' — rahbar ovoz yuborganda ovoz bilan; 'never' — ovozli xabarni o'chirish.",
          {"mode": {"type": "string", "enum": ["once", "always", "mirror", "never"]}}),
]

# Rahbar "ovozli yubor / голосом / voice" deb so'radimi (AI vositani chaqirmasa ham ovoz ketadi)
_VOICE_WORD = r"(?:ovoz\w*|овоз\w*|голос\w*|voice|audio\w*|аудио\w*)"
_VOICE_VERB = (r"(?:yubor|jo['ʻ’`]?nat|ayt|gapir|javob|o['ʻ’`]?qi|tashla|eshit|qil|send|reply|tell|read|say|speak|"
               r"record|юбор|жўнат|жонат|айт|гапир|жавоб|ўқи|ташла|эшит|отправ|пришл|скаж|ответ|расскаж|прочит|"
               r"озвуч|запиш)")
_VOICE_ASK = re.compile(rf"{_VOICE_WORD}\W+(?:\w+\W+){{0,3}}?{_VOICE_VERB}|"
                        rf"{_VOICE_VERB}\w*\W+(?:\w+\W+){{0,3}}?{_VOICE_WORD}|\bозвуч\w*", re.I)
# "ovozli yuborma", "ovozni o'chir", "не присылай голосом", "no voice" — ovoz so'ralmayapti, aksincha
_VOICE_OFF = re.compile(r"(?:yubor|jo['ʻ’`]?nat|gapir|ayt|юбор|жўнат|гапир|айт)ma(?:ng|y|gin)?\b|o['ʻ’`]?chir|ўчир|"
                        r"kerak\s*emas|kerakmas|керак\s*эмас|to['ʻ’`]?xtat|faqat\s+matn|matn\s+bilan|"
                        r"не\s+(?:надо|нужно|присыл|отправ)|отключ|выключ|без\s+голос|только\s+текст|"
                        r"\bdon['’]?t\b|\bno\s+voice|turn\s+off|disable|text\s+only", re.I)
_ABOUT_CANDIDATE = re.compile(r"nomzod|candidate|кандидат|номзод|#\d|\b\d+-", re.I)
# Eski versiya (ovoz yuborish imkoni yo'q edi) tarixda "ovozli xabar yubora olmayman" deb qoldirgan javoblar.
# Ular tarixda qolsa, AI o'z oldingi gapini takrorlab, yana rad etadi — shuning uchun tarixdan olib tashlanadi.
_VOICE_REFUSAL = re.compile(
    r"(?:ovoz\w*|овоз\w*|голос\w*|voice|audio)\W+(?:\w+\W+){0,4}?"
    r"(?:yubor\w*|jo['ʻ’`]?nat\w*|yarat\w*|юбор\w*|жўнат\w*)\s+(?:ol|ола|олм)\w*ma|"
    r"(?:imkon\w*|имкон\w*)\s+(?:yo['ʻ’`]?q|йўқ)\W+(?:\w+\W+){0,6}?(?:ovoz|овоз)|"
    r"(?:ovoz\w*|овоз\w*)\W+(?:\w+\W+){0,6}?(?:imkon\w*|имкон\w*)\s+(?:yo['ʻ’`]?q|йўқ)|"
    r"не\s+(?:могу|умею)\W+(?:\w+\W+){0,4}?голос|"
    r"can(?:not|['’]t)\W+(?:\w+\W+){0,4}?(?:voice|audio)", re.I)


def asks_for_voice(text: str) -> bool:
    """Rahbar javobni o'ziga ovozli xabar qilib so'rayaptimi (nomzodga ovoz yuborish so'rovi emas)."""
    t = text or ""
    return bool(_VOICE_ASK.search(t)) and not _ABOUT_CANDIDATE.search(t) and not _VOICE_OFF.search(t)


VOICE_FAILED = ("⚠️ Ovozli xabar yaratilmadi — javob matn bilan yuborildi. Sabab odatda: Gemini kaliti yoki "
                "ovoz modeli (Sozlamalar → Ovoz → «Tinglab ko'rish» bilan tekshiring).")
# 2.6.5: umumiy pauza — rahbarga AI'siz javoblar
PAUSED_REPLY = ("⏸ AI hozir pauzada, shuning uchun oddiy gaplarni tushunmayman va ishlatmayman. Pauzada nomzodlarga "
                "javob, eslatmalar, qo'ng'iroqlar va e'lon kanallari ham to'xtagan; kelgan xabarlar saqlanadi.\n"
                "AI'siz buyruqlar ishlaydi: /holat, /saralangan, /excel, /suhbatlar, /kanallar va boshqalar (/yordam).\n"
                "Davom ettirish: panelda «AIni yoqish» tugmasi.")
PAUSED_VOICE = ("⏸ AI pauzada — ovozli xabarni matnga o'girmadim. Buyruqni yozib yuboring (/yordam) yoki panelda "
                "«AIni yoqish» tugmasini bosing.")


def owner_wants_voice(mode: str, *, asked: bool, spoke: bool) -> bool:
    """Rahbarga javob ovozli ketadimi. Rahbar aniq so'rasa — sozlama "never" bo'lsa ham ovoz (bir martalik);
    aks holda: "always" — har doim, "mirror" — rahbar ovoz yuborganda, "never" — yo'q."""
    return asked or (mode != "never" and (mode == "always" or spoke))


def without_voice_refusals(history: list[dict]) -> list[dict]:
    """Tarixdan "ovozli xabar yubora olmayman" degan javoblarni (va ularga sabab bo'lgan so'rovni) olib tashlaydi."""
    out: list[dict] = []
    for m in history:
        if m.get("role") == "assistant" and _VOICE_REFUSAL.search(str(m.get("content") or "")):
            if out and out[-1].get("role") == "user":
                out.pop()
            continue
        out.append(m)
    return out


def candidate_details(rec: "Recruiter", cid: int, n_messages: int = 30, chars: int = 1500) -> dict | None:
    """Nomzod profili, baholash va so'nggi yozishma (admin vositasi va rahbar qo'ng'irog'i uchun)."""
    db = rec.db
    c = db.get_candidate(int(cid))
    if not c:
        return None
    ev = db.latest_evaluation(c["id"])
    msgs = [f"[{str(m['created_at'])[:16]}] {m['role']}: {m['text'][:chars]}"
            for m in db.get_messages(c["id"], limit=n_messages) if m["role"] != "note"]
    return {"id": c["id"], "ism": reports.display_name(c), "telefon": c.get("phone"), "username": c.get("username"),
            "vakansiya": c.get("vacancy"), "bosqich": label(c["stage"]), "manba": c.get("source"),
            "profil": {k: v.get("value") for k, v in (c.get("profile") or {}).items()},
            "baholash": ev and {"ball": ev["total"], "qaror": ev["verdict"], **ev["data"]},
            "ai_paused": c["ai_paused"], "suhbat_vaqti": c.get("interview_at"),
            "songgi_yozishma": msgs}


def conversation(rec: "Recruiter", cid: int, limit: int = 60) -> dict | None:
    c = rec.db.get_candidate(int(cid))
    if not c:
        return None
    limit = max(1, min(200, int(limit or 60)))
    total = rec.db.get_messages(c["id"])
    rows = total[-limit:]
    return {"id": c["id"], "ism": reports.display_name(c), "jami_xabarlar": len(total), "korsatildi": len(rows),
            "xabarlar": [{"vaqt": str(m["created_at"])[:16], "kim": m["role"], "turi": m.get("kind"),
                          "matn": m["text"]} for m in rows]}


def find_candidates(rec: "Recruiter", query: str = "", limit: int = 10) -> list[dict]:
    """Ism / username / telefon / id bo'yicha qidiruv (bo'sh so'rov — oxirgi yangilanganlar)."""
    q = (query or "").lower().strip().lstrip("@#")
    if q.isdigit():
        c = rec.db.get_candidate(int(q))
        if c:
            return [{"id": c["id"], "ism": reports.display_name(c), "vakansiya": c.get("vacancy"),
                     "bosqich": label(c["stage"]), "ball": c.get("score")}]
    rows = rec.db.list_candidates(limit=1000, order="updated")
    if q:
        rows = [c for c in rows if q in " ".join(str(c.get(k) or "") for k in
                                                  ("full_name", "username", "phone")).lower()]
    return [{"id": c["id"], "ism": reports.display_name(c), "vakansiya": c.get("vacancy"),
             "bosqich": label(c["stage"]), "ball": c.get("score")} for c in rows[:max(1, min(30, limit))]]


NO_CONTACT_STAGES = ("rejected",)   # agent bu odamlarga o'zi yozmaydi, taklif yubormaydi, qo'ng'iroq qilmaydi


def contact_blocked(db, cid: int) -> str | None:
    c = db.get_candidate(cid)
    if c and c.get("stage") in NO_CONTACT_STAGES:
        return (f"Nomzod #{cid} rad etilgan — agent unga o'zi yozmaydi va qo'ng'iroq qilmaydi. Kerak bo'lsa avval "
                "bosqichini o'zgartiring.")
    return None


PLAN_ADMIN_TOOLS = {"create_plan", "revise_plan", "approve_plan", "cancel_plan", "pause_plan", "resume_plan",
                    "list_plans", "plan_details"}


@dataclass
class AdminReply:
    text: str
    files: list[Path] = field(default_factory=list)
    voice: bool = False   # rahbarga ovozli xabar qilib yuborilsin (matni ostida)


class AdminAgent:
    def __init__(self, rec: "Recruiter"):
        self.rec = rec
        self.files: dict[str, list[tuple[str, Path]]] = {}   # rahbar yuborgan fayllar (sozlash uchun)
        self._owner = ""

    @property
    def system(self) -> str:
        """Har so'rovda joriy sozlamalardan quriladi (jonli qo'ng'iroq yoqildi/o'chirildi va h.k. darhol ko'rinadi)."""
        return self.rec.admin_prompt(chat=True)

    def settings_note(self, owner_key: str, history: list[dict]) -> str:
        """Rahbar bilan oxirgi suhbatdan keyin panel sozlamalari o'zgargan bo'lsa — modelga eslatma
        (tarixdagi eski qiymatlarni takrorlamasin). Holat kv'da saqlanadi."""
        rev = getattr(self.rec, "cfg_rev", "") or ""
        key = f"admin_cfg_rev:{owner_key}"
        seen = self.rec.db.kv_get(key, "") or ""
        if rev and rev != seen:
            self.rec.db.kv_set(key, rev)
            if history and seen:
                return ("[Tizim eslatmasi: oldingi suhbatimizdan keyin panel sozlamalari o'zgargan. Javobda faqat "
                        "tizim matnidagi JORIY sozlamalarga tayan; tarixdagi eski qiymatlar endi amal qilmaydi.]\n")
        return ""

    def add_file(self, owner_key: str, name: str, path: Path) -> None:
        lst = self.files.setdefault(owner_key, [])
        lst.append((name, path))
        del lst[:-5]

    # -------------------------------------------------------------- tezkor
    def quick(self, text: str) -> AdminReply | None:
        """LLM'siz tezkor buyruqlar (self._owner handle() da o'rnatiladi)."""
        rec = self.rec
        t = text.strip()
        cmd, _, arg = t.partition(" ")
        cmd = cmd.lower().split("@")[0]
        if cmd in ("/start", "/yordam", "/help"):
            return AdminReply("AI-Recruiter buyruqlari:\n"
                              "/holat — umumiy hisobot\n"
                              "/saralangan <vakansiya> — eng mos nomzodlar (fayllar bilan)\n"
                              "/excel — barcha nomzodlar Excel'da\n"
                              "/ai_on <id> · /ai_off <id> — nomzod bilan AI suhbatini yoqish/to'xtatish\n"
                              "/tasdiq · /bekor — tayyorlangan sozlama taklifini saqlash yoki bekor qilish\n"
                              "/qongiroqlar — rejalashtirilgan qo'ng'iroqlar · /qongiroq_bekor <id> — bekor qilish\n"
                              "/rejalar — topshiriq rejalari · /reja <id> — batafsil · /reja_ok <id> — tasdiqlash · "
                              "/reja_bekor <id> · /reja_davom <id>\n"
                              "/tozalash — keraksiz chatlar ro'yxatini tasdiqlab tozalash\n"
                              "/suhbat <id> <vaqt> — oflayn suhbatni belgilash (masalan: /suhbat 12 ertaga 15:00) · "
                              "/suhbatlar — yaqin suhbatlar\n"
                              "/kanallar — e'lon kanallari · /kanal_qidir · /kanal_ok <id> · /tolandi <id> · "
                              "/reklama — kanallar samaradorligi va tavsiyalar\n"
                              "Vakansiyalar: " + (", ".join(rec.cfg.vacancies) or "hali yo'q") + "\n\n"
                              "Yoki oddiy so'z bilan yozing: \"eng mos 3 ta nomzodni ko'rsat\", "
                              "\"12-nomzodni ertaga 15:00 ga suhbatga chaqir\", \"12-nomzodga ertaga 10:00 da "
                              "qo'ng'iroq qil\", \"2 ta pechatnik kerak, 25-dekabrgacha: e'lon tayyorla, saralanganlarga suhbat "
                              "belgila va natijani menga yubor\" (reja tuzib, bosqichma-bosqich bajaraman), "
                              "\"@ali_valiyev ga bugun 15:00 da qo'ng'iroq qil, vakansiya "
                              "haqida gaplash\", \"menga hozir qo'ng'iroq qil\", \"yangi vakansiya qo'sh: buxgalter, "
                              "6 mln, 1C bilishi shart\". Vakansiya faylini (PDF/Word) ham yuborishingiz mumkin.")
        if cmd == "/tasdiq":
            try:
                return AdminReply(rec.apply_config(self._key()))
            except ValueError as e:
                return AdminReply(str(e))
        if cmd == "/bekor":
            rec.discard_config(self._key())
            return AdminReply("Sozlama taklifi bekor qilindi.")
        if cmd == "/holat":
            return AdminReply(reports.pipeline_text(rec.cfg, rec.db))
        if cmd == "/saralangan":
            if not rec.cfg.vacancies:
                return AdminReply("Hali vakansiyalar yo'q. Vakansiyani oddiy so'z bilan tasvirlab yozing — sozlab beraman.")
            slug = arg.strip() or next(iter(rec.cfg.vacancies))
            if slug not in rec.cfg.vacancies:
                return AdminReply(f"Vakansiya topilmadi. Mavjud: {', '.join(rec.cfg.vacancies)}")
            files = [reports.export_xlsx(rec.cfg, rec.db, rec.settings.reports_dir, slug),
                     reports.export_docx(rec.cfg, rec.db, rec.settings.reports_dir, slug)]
            return AdminReply(reports.shortlist_text(rec.cfg, rec.db, slug, 5), files)
        if cmd in ("/qongiroqlar", "/calls"):
            return AdminReply(self._calls_tool("list_scheduled_calls", {}))
        if cmd in ("/qongiroq_bekor", "/cancel_call") and arg.strip().lstrip("#").isdigit():
            return AdminReply(self._calls_tool("cancel_scheduled_call", {"call_id": int(arg.strip().lstrip("#"))}))
        if cmd in ("/rejalar", "/plans"):
            from . import planner
            plans = rec.db.list_plans(planner.ACTIVE, limit=10)
            return AdminReply("\n\n".join(planner.format_plan(p) for p in plans) if plans else
                              "Faol rejalar yo'q. Topshiriqni oddiy so'z bilan yozing — reja tuzib, bajaraman.")
        if cmd in ("/reja", "/reja_ok", "/reja_bekor", "/reja_davom", "/reja_pauza") and arg.strip().lstrip("#").isdigit():
            from . import planner
            pid = int(arg.strip().lstrip("#"))
            try:
                if cmd == "/reja":
                    plan = rec.db.get_plan(pid)
                    if not plan:
                        return AdminReply(f"Reja #{pid} topilmadi")
                    return AdminReply(planner.format_plan(plan, with_results=True))
                fn = {"/reja_ok": planner.approve, "/reja_bekor": planner.cancel, "/reja_davom": planner.resume,
                      "/reja_pauza": planner.pause}[cmd]
                before = (rec.db.get_plan(pid) or {}).get("status")
                plan = fn(rec, pid)
            except ValueError as e:
                return AdminReply(str(e))
            if cmd == "/reja_ok" and before == "waiting_owner":
                return AdminReply(f"Reja #{pid}: qadamingiz qabul qilindi — keyingi qadamlarni davom ettiryapman.")
            msg = {"/reja_ok": "tasdiqlandi — bajarishni boshladim. Har bir natijani yozib boraman.",
                   "/reja_bekor": "bekor qilindi.", "/reja_davom": "davom ettirilmoqda.",
                   "/reja_pauza": "pauza qilindi."}[cmd]
            return AdminReply(f"Reja #{pid} {msg}")
        if cmd == "/excel":
            return AdminReply("Barcha nomzodlar:", [reports.export_xlsx(rec.cfg, rec.db, rec.settings.reports_dir)])
        if cmd in ("/ai_on", "/ai_off") and arg.strip().isdigit():
            cid = int(arg.strip())
            if not rec.db.get_candidate(cid):
                return AdminReply(f"#{cid} topilmadi")
            on = cmd == "/ai_on"
            rec.db.update_candidate(cid, ai_paused=not on, **({"needs_human": None} if on else {}))
            rec.db.log(cid, "ai_paused", "off" if on else "on")
            return AdminReply(f"#{cid}: AI suhbati {'yoqildi' if on else 'to`xtatildi'}.")
        return None

    def _key(self) -> str:
        return f"admin:{self._owner}"

    # ------------------------------------------------------------------ LLM
    async def call_tool(self, owner_key: str, name: str, args: dict) -> tuple[str, list[Path]]:
        """Rahbarning jonli qo'ng'irog'idan to'g'ridan-to'g'ri amal (Telegramdagi rahbar chati bilan bir xil)."""
        self._owner = owner_key
        if name in PLAN_ADMIN_TOOLS:
            out, shown = await self._plan_tool(name, args)
            return (shown or out), []
        return await self._run_tool(name, args)

    async def handle(self, owner_key: str, text: str) -> AdminReply:
        self._owner = owner_key
        if text.strip().split(" ")[0].lower().split("@")[0] in ("/tozalash", "/cleanup"):
            from . import cleanup
            return AdminReply(await cleanup.confirm(self.rec))
        if text.strip().lower().startswith("/suhbat"):   # 2.6.0: /suhbat <id> <vaqt> · /suhbatlar (AI'siz)
            from . import interviews
            out = await interviews.command(self.rec, text, by="owner")
            if out is not None:
                return AdminReply(out)
        if text.strip().lower().split(" ")[0].split("@")[0] in ("/kanallar", "/kanal_qidir", "/kanal_ok", "/kanal_yoq",
                                                                 "/tolandi", "/tolamaymiz", "/reklama"):
            from . import adplace
            out = await adplace.command(self.rec, text, by="owner")
            if out is not None:
                return AdminReply(out)
        q = self.quick(text)
        if q is not None:
            q.voice = (q.voice or asks_for_voice(text)) and not self.rec.paused
            return q
        if self.rec.paused:   # 2.6.5: AI pauzada — erkin matn AI'ga yuborilmaydi, buyruqlar ishlaydi
            return AdminReply(PAUSED_REPLY)
        files: list[Path] = []
        plan_texts: list[str] = []
        voice = [asks_for_voice(text)]
        hist_key = f"admin_history:{owner_key}"
        history: list[dict] = without_voice_refusals(self.rec.db.kv_get(hist_key, []))
        messages = [*history, {"role": "user", "content": self.settings_note(owner_key, history) + text}]

        async def handler(name: str, args: dict) -> str:
            if name == "voice_reply":
                mode = str(args.get("mode") or "once")
                voice[0] = mode != "never"
                if mode != "once":
                    self.rec.set_owner_voice(mode)
                return ("Javobing ovozli xabar bo'lib yuboriladi (matni ostida). Uni og'zaki uslubda, qisqa yoz."
                        if voice[0] else "Ovozli xabar o'chirildi — faqat matn yuboriladi.")
            if name in PLAN_ADMIN_TOOLS:
                out, shown = await self._plan_tool(name, args)
                if shown:
                    plan_texts.append(shown)
                return out
            out, new_files = await self._run_tool(name, args)
            files.extend(new_files)
            return out

        try:
            answer = await self.rec.llm.run_tools(system=self.system, messages=messages, tools=TOOLS,
                                                  handler=handler, purpose="admin", effort="medium")
        except LLMError as e:
            return AdminReply(f"Kechirasiz, so'rovni bajarib bo'lmadi: {e}")
        if plan_texts:   # reja matni o'zgarishsiz ko'rsatiladi (AI qayta aytib, qadamni tushirib qoldirmasin)
            answer = "\n\n".join(plan_texts)
        history = [*history, {"role": "user", "content": text},
                   {"role": "assistant", "content": (answer or "—")[:3000]}]
        self.rec.db.kv_set(hist_key, history[-2 * HISTORY_TURNS:])
        return AdminReply(answer or "Bajarildi.", files, voice=voice[0])

    async def _plan_tool(self, name: str, a: dict) -> tuple[str, str]:
        """(AI uchun natija, rahbarga o'zgarishsiz ko'rsatiladigan reja matni yoki "")."""
        from . import planner
        rec = self.rec
        source = "panel" if self._owner.startswith("panel:") else "telegram"
        try:
            if name == "create_plan":
                plan = await planner.create_plan(rec, a.get("instruction", ""), source=source, created_by=self._owner)
                text = planner.format_plan(plan)
                return f"Reja #{plan['id']} tuzildi ({plan['status']}). Rahbarga ko'rsatildi:\n{text}", text
            if name == "revise_plan":
                plan = await planner.revise_plan(rec, int(a["plan_id"]), a.get("extra", ""))
                text = planner.format_plan(plan)
                return f"Reja #{plan['id']} yangilandi ({plan['status']}):\n{text}", text
            if name in ("approve_plan", "cancel_plan", "pause_plan", "resume_plan"):
                fn = {"approve_plan": planner.approve, "cancel_plan": planner.cancel, "pause_plan": planner.pause,
                      "resume_plan": planner.resume}[name]
                plan = fn(rec, int(a["plan_id"]))
                return f"Reja #{plan['id']}: {planner.STATUS_LABEL.get(plan['status'], plan['status'])}.", ""
            if name == "list_plans":
                return planner.summary_json(rec), ""
            if name == "plan_details":
                plan = rec.db.get_plan(int(a["plan_id"]))
                return (planner.format_plan(plan, with_results=True) if plan else "Reja topilmadi"), ""
        except ValueError as e:
            return str(e), ""
        except LLMError as e:
            return f"Reja tuzib bo'lmadi: {e}", ""
        return f"Noma'lum vosita: {name}", ""

    async def _send_form(self, ids: list) -> str:
        rec = self.rec
        if rec.interviewer.form_file is None and not rec.form_online():
            return ("Anketa fayli yuklanmagan va onlayn anketa ishlamayapti (ochiq manzil yo'q) — yuborib bo'lmaydi. Sozlamalar → Nomzod bilan ishlash → Anketa bo'limida "
                    "faylni yuklang.")
        ids = list(dict.fromkeys(int(i) for i in ids))[:50]
        if not ids:
            return "Qaysi nomzodga yuborish kerak? candidate_ids bering (list_candidates bilan toping)."
        out = []
        for cid in ids:
            cand = rec.db.get_candidate(cid)
            if not cand:
                out.append(f"#{cid}: nomzod topilmadi")
                continue
            blocked = contact_blocked(rec.db, cid)
            if blocked:
                out.append(f"#{cid}: rad etilgan — yuborilmadi")
                continue
            online = rec.interviewer.online_ok(cand["channel"])
            if not online and not rec.can_send_file(cand["channel"]):
                out.append(f"#{cid}: bu kanal ({cand['channel']}) fayl qabul qilmaydi — yuborilmadi")
                continue
            if not online and cand["channel"] not in rec.file_senders and cand["channel"] != "simulator":
                out.append(f"#{cid}: {cand['channel']} kanali ulanmagan — yuborilmadi")
                continue
            res = await rec.send_form(cid)
            out.append(f"#{cid} {reports.display_name(cand)}: " + {"sent": "anketa yuborildi",
                                                                   "failed": "yuborishda xato",
                                                                   "no_file_channel": "bu kanal fayl qabul qilmaydi"}.get(res, res))
        return "\n".join(out)

    def _owner_tg_id(self) -> int | None:
        """Telegramdagi rahbar (owner_key = Telegram ID). Paneldan yozilsa — birinchi rahbar ID si."""
        owners = list(self.rec.settings.tg_owner_ids or [])
        if self._owner.isdigit() and int(self._owner) in owners:
            return int(self._owner)
        return owners[0] if owners else None

    def _calls_tool(self, name: str, a: dict) -> str:
        from . import callsched
        rec = self.rec
        if name == "list_scheduled_calls":
            rows = rec.db.list_scheduled_calls(include_past=10)
            return json.dumps([callsched.describe(rec, r) for r in rows], ensure_ascii=False) if rows else \
                "Rejalashtirilgan qo'ng'iroqlar yo'q."
        if name == "cancel_scheduled_call":
            cid = int(a["call_id"])
            return (f"Qo'ng'iroq #{cid} bekor qilindi." if rec.db.cancel_scheduled_call(cid, "rahbar bekor qildi")
                    else f"#{cid} topilmadi yoki allaqachon bajarilgan.")
        target = a.get("target")
        try:
            if target == "owner":
                row = callsched.schedule(rec, target="owner", when=a.get("when", ""), purpose=a.get("purpose", ""),
                                         tg_user_id=self._owner_tg_id(), created_by=self._owner)
            else:
                cid, contact = a.get("candidate_id"), (a.get("contact") or "").strip()
                if cid is None and not contact:
                    return ("Kimga qo'ng'iroq qilish kerak? Tizimdagi nomzod bo'lsa — candidate_id (list_candidates "
                            "bilan toping); tizimda yo'q bo'lsa — rahbardan @username yoki telefon raqamini so'rang.")
                row = callsched.schedule(rec, target="candidate", when=a.get("when", ""),
                                         purpose=a.get("purpose", ""),
                                         candidate_id=int(cid) if cid is not None else None,
                                         contact=contact or None, name=a.get("name"), created_by=self._owner)
        except ValueError as e:
            return str(e)
        from .settings import live_settings
        note = "" if live_settings(rec.settings.workspace)["live_calls"] else (
            " DIQQAT: jonli qo'ng'iroqlar o'chiq — Sozlamalar → AI bo'limida «Jonli qo'ng'iroqlar»ni yoqing, "
            "aks holda qo'ng'iroq qilinmaydi.")
        who = ""
        if row.get("new_candidate"):
            who = (f" Tizimda yo'q edi — yangi nomzod #{row['candidate_id']} yaratildi; Telegram akkaunti qo'ng'iroq "
                   "paytida topiladi. Agent o'zini AI yordamchi deb tanishtiradi.")
        elif row["target"] == "candidate":
            who = f" Nomzod #{row['candidate_id']}."
        return f"Qo'ng'iroq #{row['id']} rejalashtirildi: {callsched.local_str(rec, row['due_at'])}.{who}{note}"

    async def _run_tool(self, name: str, a: dict) -> tuple[str, list[Path]]:
        rec, db, cfg = self.rec, self.rec.db, self.rec.cfg
        if name == "propose_config_change":
            files = self.files.pop(self._owner, [])
            prop = await rec.propose_config(self._key(), a.get("instruction", ""), files)
            return ("TAKLIF (hali saqlanmagan — rahbar tasdiqlashi kerak; tasdiqlash: /tasdiq yoki 'ha'):\n\n"
                    + prop.text), []
        if name == "apply_config_change":
            if not a.get("confirm"):
                rec.discard_config(self._key())
                return "Taklif bekor qilindi.", []
            try:
                return rec.apply_config(self._key()), []
            except ValueError as e:
                return str(e), []
        if name == "create_hiring_task":
            from datetime import date
            if a.get("vacancy") not in cfg.vacancies:
                return (f"Vakansiya topilmadi. Mavjud: {', '.join(cfg.vacancies) or 'yo`q'}. Avval vakansiyani "
                        "yaratish kerak (propose_config_change).", [])
            try:
                date.fromisoformat(a["deadline"])
            except ValueError:
                return "Dedlayn sanasi noto'g'ri (YYYY-MM-DD kerak).", []
            t = db.add_task(a["vacancy"], int(a.get("headcount") or 1), a["deadline"], note=a.get("note", ""),
                            created_by=self._owner)
            from . import hiring
            left = (date.fromisoformat(t["deadline"]) - hiring._today(rec)).days
            warn = (f" DIQQAT: dedlaynga {max(left, 0)} kun — yangi nomzodlarni topish, javob olish va saralash odatda "
                    "2–3 kun oladi. Rahbarga buni ochiq ayt va ko'proq muddat so'ra; natija yo'q bo'lsa «bajarildi» "
                    "dema.") if left < 2 else ""
            return f"Topshiriq #{t['id']} yaratildi: {a['vacancy']} ×{t['headcount']}, dedlayn {t['deadline']}.{warn}", []
        if name == "reject_candidate":
            cid = int(a["candidate_id"])
            if not db.get_candidate(cid):
                return "Nomzod topilmadi", []
            db.set_stage(cid, "rejected", "HR: rad etildi")
            reply = await rec.send_rejection(cid)
            return f"#{cid} rad etildi." + (f" Nomzodga yuborildi: {reply}" if reply else " (Oldin javob yuborilgan.)"), []
        if name == "ask_claude":
            from . import claude_bridge
            return claude_bridge.tool_ask(db, a.get("title") or "", a.get("prompt") or "", self._owner), []
        if name == "claude_answers":
            from . import claude_bridge
            return claude_bridge.tool_answers(db, a.get("task_id"), int(a.get("limit") or 5)), []
        if name == "pipeline_overview":
            return reports.pipeline_text(cfg, db), []
        if name == "list_candidates":
            vac = a.get("vacancy") if a.get("vacancy") in cfg.vacancies else None
            stage = a.get("stage") if a.get("stage") in STAGES else None
            limit = max(1, min(50, int(a.get("limit") or 10)))
            rows = db.list_candidates(vacancy=vac, stages=[stage] if stage else None, limit=1000)
            q = (a.get("name_query") or "").lower().strip().lstrip("@")
            if q:
                rows = [c for c in rows if q in " ".join(str(c.get(k) or "") for k in
                                                          ("full_name", "username", "phone")).lower()]
            out = [{"id": c["id"], "ism": reports.display_name(c), "vakansiya": c.get("vacancy"),
                    "bosqich": label(c["stage"]), "ball": c.get("score"), "telefon": c.get("phone"),
                    "username": c.get("username"), "ai_paused": c["ai_paused"]} for c in rows[:limit]]
            return json.dumps({"jami": len(rows), "nomzodlar": out}, ensure_ascii=False), []
        if name == "candidate_details":
            d = candidate_details(rec, int(a["candidate_id"]), n_messages=30, chars=1500)
            return (json.dumps(d, ensure_ascii=False) if d else "Nomzod topilmadi"), []
        if name == "candidate_conversation":
            d = conversation(rec, int(a["candidate_id"]), int(a.get("limit") or 60))
            return (json.dumps(d, ensure_ascii=False) if d else "Nomzod topilmadi"), []
        if name == "list_hiring_tasks":
            from .hiring import tasks_with_progress
            tasks = tasks_with_progress(rec, ("active", "ready"))
            return json.dumps([{k: t.get(k) for k in ("id", "vacancy", "vacancy_title", "headcount", "deadline",
                                                      "status", "note")} | {"jarayon": t.get("progress")}
                               for t in tasks], ensure_ascii=False, default=str) or "[]", []
        if name in ("schedule_call", "list_scheduled_calls", "cancel_scheduled_call"):
            return self._calls_tool(name, a), []
        if name == "shortlist_report":
            slug = a["vacancy"]
            if slug not in cfg.vacancies:
                return f"Vakansiya topilmadi. Mavjud: {', '.join(cfg.vacancies)}", []
            text = reports.shortlist_text(cfg, db, slug, max(1, min(20, int(a.get("top_n") or 5))))
            files = []
            if a.get("with_files"):
                files = [reports.export_xlsx(cfg, db, rec.settings.reports_dir, slug),
                         reports.export_docx(cfg, db, rec.settings.reports_dir, slug)]
            return text, files
        if name == "set_stage":
            cid = int(a["candidate_id"])
            if not db.get_candidate(cid):
                return "Nomzod topilmadi", []
            db.set_stage(cid, a["stage"], f"HR: {a.get('note', '')}")
            return f"#{cid} bosqichi: {label(a['stage'])}", []
        if name in ("invite_to_interview", "message_candidate"):
            blocked = contact_blocked(db, int(a["candidate_id"]))
            if blocked:
                return blocked, []
        if name == "invite_to_interview":
            cid = int(a["candidate_id"])
            text = await rec.invite_to_interview(cid, a["when"], a.get("extra", ""), by="owner")
            iv = ((db.get_candidate(cid) or {}).get("progress") or {}).get("interview") or {}
            if iv.get("remind_at"):
                rem = f"Suhbat: {iv.get('label')}. Suhbatdan oldin nomzodga va bosh HR'ga eslatma yuboriladi."
            elif iv:
                rem = f"Suhbat: {iv.get('label')}. Suhbatgacha vaqt oz — eslatma yuborilmaydi."
            else:
                rem = ("Vaqt aniq tushunilmadi — eslatma rejalashtirilmadi. Aniq sana/vaqt bilan qayta belgilang "
                       f"(masalan: /suhbat {cid} ertaga 15:00).")
            return f"Taklif yuborildi. Matn: {text}\n{rem}", []
        if name == "message_candidate":
            cid = int(a["candidate_id"])
            if not db.get_candidate(cid):
                return "Nomzod topilmadi", []
            want = bool(a.get("voice"))
            spoke = await rec.send_from_hr(cid, a["text"], voice=want)
            if not want:
                return "Yuborildi.", []
            return ("Ovozli xabar yuborildi." if spoke else
                    f"#{cid}: ovoz yaratilmadi (Gemini ovozi ishlamadi) — xabar matn bo'lib yuborildi."), []
        if name == "send_form":
            return await self._send_form(a.get("candidate_ids") or ([a["candidate_id"]] if a.get("candidate_id") else [])), []
        if name == "set_ai_paused":
            cid = int(a["candidate_id"])
            db.update_candidate(cid, ai_paused=bool(a["paused"]), **({} if a["paused"] else {"needs_human": None}))
            return f"#{cid}: AI {'to`xtatildi' if a['paused'] else 'yoqildi'}", []
        if name == "reevaluate":
            res = await rec.evaluate_and_notify(int(a["candidate_id"]))
            return json.dumps(res or {"xato": "baholab bo'lmadi"}, ensure_ascii=False)[:3000], []
        if name == "vacancy_post":
            return await rec.generate_vacancy_post(a["vacancy"]), []
        if name == "approve_outreach":
            vac = a.get("vacancy") if a.get("vacancy") in cfg.vacancies else None
            leads = [c for c in db.list_candidates(vacancy=vac, stages=["lead"], limit=500) if not c["outreach_approved"]]
            n = max(1, min(100, int(a.get("limit") or 10)))
            for c in leads[:n]:
                db.update_candidate(c["id"], outreach_approved=True)
            return (f"{min(n, len(leads))} ta topilgan nomzodga yozish tasdiqlandi (kunlik limit: "
                    f"{cfg.sources.daily_outreach_limit}).", [])
        return f"Noma'lum vosita: {name}", []
