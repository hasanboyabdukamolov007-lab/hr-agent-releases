"""Suhbat dvigateli: kod suhbat rejasini boshqaradi (skrining → talablar → test → yakun),
AI (Gemini) esa har navbatda tabiiy javob yozadi va faktlarni tuzilmali ajratib beradi."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import anketa, discipline, integrity, prompts
from .config import AppConfig, Vacancy
from .db import DB, now_iso
from .llm import LLM
from .schemas import InterviewTurn
from .screening import PHASE_TURN_LIMIT
from .stages import EVALUATED, label
from .textutil import human_now, match_vacancy, normalize_phone, short, to_latin

log = logging.getLogger("recruiter.interviewer")
VOICE_ONLY = {"phone", "call", "voice"}   # 3.6.0: ovozli kanallarda havola berilmaydi
PAPER_KINDS = {"photo", "resume", "document", "file"}

ROLE_MAP = {"candidate": "user", "agent": "assistant", "hr": "assistant"}
CALL_END = "[Telefon qo'ng'irog'i yakunlandi"
CAND_FILE_KINDS = ("file", "photo", "resume", "document")
# 2.6.4: eslatmada bazada yo'q voqeani aytmaslik uchun tekshiruv (lotinga o'girilgan matnda)
CLAIM_FORM = re.compile(r"anket")
CLAIM_TEST = re.compile(r"\btest")
CLAIM_CALL = re.compile(r"qo'ng'iroq|qongiroq|telefonda gaplash|zvon")
CLAIM_SENT = re.compile(r"(yubor|jo'nat)(gan ?(edingiz|ekansiz|siz)|dingiz|ibsiz)|vy (uzhe )?(otpravili|prislali)")
# 2.5.0: AI'ga yuboriladigan suhbat tarixi — oxirgi shuncha xabar. Undan oldingi faktlar, test javoblari va bosqich
# [HOLAT] da baribir bor; uzun suhbatda har navbatda butun tarixni qayta yuborish tokenlarni behuda sarflaydi.
HISTORY_WINDOW = 50

VOICE_STYLE = ("BU JAVOB OVOZLI XABAR BO'LIB O'QILADI. Og'zaki nutqqa mos yoz: raqamlangan ro'yxat, punktlar, emoji "
               "va qavs ishlatma; qisqa, sodda jumlalar; bitta xabarda ko'pi bilan 1–2 savol; jami 2–5 gap. "
               "Imlo odatdagidek to'g'ri bo'lsin: o', g' dagi apostrof, vergul, nuqta va so'roq belgisi albatta qolsin "
               "(matn nomzodga ovoz ostida yozuv sifatida ham ko'rinadi).")


@dataclass
class Plan:
    vacancy: Vacancy | None
    phase: str                      # identify | form | ext_tests | screening | testing | closing | after
    remaining_musts: list = field(default_factory=list)
    remaining_topics: list = field(default_factory=list)
    awaiting_test: object = None    # berilgan, lekin javob olinmagan test savoli
    next_test: object = None        # hali berilmagan keyingi test savoli
    tests_done: int = 0
    ext_pending: list = field(default_factory=list)   # natijasi hali kelmagan onlayn testlar


@dataclass
class TurnResult:
    reply: str
    status: str
    stage: str
    finished: bool                  # baholashga tayyor
    turn: InterviewTurn | None = None
    attach: Path | None = None      # javobdan keyin nomzodga yuboriladigan fayl (anketa)
    alert: str = ""                 # rahbarga xabarnoma (masalan, mavzudan qayta-qayta chetga chiqish)


class Interviewer:
    def __init__(self, cfg: AppConfig, db: DB, llm: LLM, skills: dict | None = None):
        self.cfg = cfg
        self.db = db
        self.llm = llm
        self.system = prompts.interviewer_system(cfg, skills or {})
        self.system_noform = ""     # 3.6.0: anketa bosqichi hozir yo'q bo'lsa ishlatiladigan matn (core o'rnatadi)
        self.greeting = prompts.default_greeting(cfg)
        self.aliases = {v.slug: [v.title, *v.aliases] for v in cfg.open_vacancies()}
        self.all_aliases = {v.slug: [v.title, *v.aliases] for v in cfg.vacancies.values()}
        self.form_file: Path | None = None   # yuklangan anketa (Recruiter._build o'rnatadi)
        self.cfg_rev: str = ""                # sozlamalar oxirgi o'zgargan vaqt (Recruiter._build o'rnatadi)
        self.file_ok = lambda channel: True   # 2.11.0: kanal fayl yubora oladimi (Recruiter._build o'rnatadi)
        # 3.6.0: onlayn anketa — ochiq manzil bormi va nomzod havolasi (Recruiter._build o'rnatadi)
        self.form_online = lambda: False
        self.form_link = lambda cid, prog=None: ""

    # ------------------------------------------------------------------ reja
    @staticmethod
    def new_flow(prog: dict) -> bool:
        """Anketa va onlayn testlar: yangi suhbatlar va hali amaliy testgacha yetmagan eski suhbatlar ham
        (2.4.0 gacha boshlangan suhbatlarga sozlamada yoqilgan anketa/testlar umuman yuborilmay qolardi).
        Amaliy test savollari boshlangan eski suhbat buzilmaydi."""
        return bool(prog.get("flow2") or not prog.get("agent_turns") or not prog.get("test_asked"))

    def online_ok(self, channel: str | None = None) -> bool:
        """3.6.0: anketa onlayn havola bilan beriladimi (sozlama + ochiq manzil; ovozli qo'ng'iroqda — yo'q)."""
        return bool(self.form_online()) and (channel or "") not in VOICE_ONLY

    def _paper_form(self, cid: int) -> bool:
        """Nomzod so'nggi xabarlarida fayl yoki rasm yubordimi (qog'ozda to'ldirilgan anketa bo'lishi mumkin)."""
        msgs = self.db.get_messages(cid)[-6:]
        return any(m["role"] == "candidate" and m.get("kind") in PAPER_KINDS for m in msgs)

    def form_ready(self, channel: str | None = None) -> bool:
        """Anketani shu kanal orqali berib bo'ladimi: onlayn havola yoki fayl (kanal fayl yubora olsa)."""
        if self.online_ok(channel):
            return True
        return self.form_file is not None and (channel is None or self.file_ok(channel))

    def active_system(self, channel: str | None = None) -> str:
        """3.6.0: shu kanal uchun hozirgi tizim matni (anketa bosqichi hozir yo'q bo'lsa — anketasiz nusxa)."""
        return self.system_noform if self.system_noform and not self.form_ready(channel) else self.system

    def form_due(self, prog: dict, channel: str | None = None) -> bool:
        s = self.cfg.company.screening
        if prog.get("form_manual") and prog.get("form") == "sent":   # rahbar o'zi yubordi — javobini kutamiz
            return ((self.form_file is not None or prog.get("form_mode") == "online")
                    and int(prog.get("form_turns", 0)) < PHASE_TURN_LIMIT)
        if prog.get("form") == "sent" and prog.get("form_mode") == "online":   # havola berilgan — javobini kutamiz
            return s.form_enabled and int(prog.get("form_turns", 0)) < PHASE_TURN_LIMIT
        if not self.form_ready(channel):   # 2.11.0: kanal fayl yubora olmaydi va onlayn havola yo'q — bosqich yo'q
            return False
        return (self.new_flow(prog) and s.form_enabled
                and prog.get("form") not in ("received", "refused", "skipped")
                and int(prog.get("form_turns", 0)) < PHASE_TURN_LIMIT)

    def ext_pending(self, prog: dict) -> list:
        s = self.cfg.company.screening
        if not (self.new_flow(prog) and s.tests_enabled and s.tests):
            return []
        if int(prog.get("ext_turns", 0)) >= PHASE_TURN_LIMIT + 1:
            return []
        done = set((prog.get("ext_results") or {}).keys())
        return [t for t in s.tests if t.id not in done]

    def filters_first(self) -> bool:
        """Sozlama: avval birlamchi savollar (majburiy talablar), keyin onlayn testlar, keyin anketa."""
        return self.cfg.company.screening.order == "filters_first"

    def plan(self, cand: dict) -> Plan:
        v = self.cfg.vacancy(cand.get("vacancy"))
        if cand["stage"] in EVALUATED or cand["stage"] in ("interview", "hired"):
            return Plan(vacancy=v, phase="after")
        prog = cand.get("progress") or {}
        if v is None or prog.get("vacancy_ask"):   # 2.6.3: e'lon kodi noma'lum — vakansiya nomzoddan so'raladi
            return Plan(vacancy=None, phase="identify")
        known = set(prog.get("covered") or []) | set((cand.get("profile") or {}).keys())
        musts = [m for m in self.cfg.must_haves(v) if m.id not in known]
        topics = [t for t in self.cfg.topics(v) if t.id not in known]
        screening = Plan(vacancy=v, phase="screening", remaining_musts=musts, remaining_topics=topics)
        if self.filters_first():
            # birlamchi savollar → onlayn testlar (IQ, shaxsiyat) → anketa → amaliy test savollari
            if musts or topics:
                return screening
            pend = self.ext_pending(prog)
            if pend:
                return Plan(vacancy=v, phase="ext_tests", ext_pending=pend)
            if self.form_due(prog, str(cand.get("channel") or "")):
                return Plan(vacancy=v, phase="form")
        else:
            if self.form_due(prog, str(cand.get("channel") or "")):
                return Plan(vacancy=v, phase="form")
            pend = self.ext_pending(prog)
            if pend:
                return Plan(vacancy=v, phase="ext_tests", ext_pending=pend)
            if musts or topics:
                return screening
        asked = list(prog.get("test_asked") or [])
        answered = set((prog.get("test_answers") or {}).keys())
        pending = [t for t in v.test if t.id not in answered]
        if pending:
            awaiting = next((t for t in pending if t.id in asked), None)
            nxt = next((t for t in pending if t.id not in asked and t is not awaiting), None)
            return Plan(vacancy=v, phase="testing", awaiting_test=awaiting, next_test=nxt,
                        tests_done=len(answered))
        return Plan(vacancy=v, phase="closing", tests_done=len(answered))

    def _recent_candidate_text(self, cid: int) -> str:
        """Agentning oxirgi javobidan keyingi nomzod xabarlari (bir matn)."""
        out: list[str] = []
        for m in reversed(self.db.get_messages(cid)):
            if m["role"] != "candidate":
                break
            out.append(m["text"] or "")
        return " ".join(reversed(out))

    def contacted_before(self, cand: dict) -> bool:
        """Agent yoki HR bu odamga oldin yozgan/qo'ng'iroq qilganmi — unda o'zini qayta tanishtirmaydi."""
        if cand.get("id") is None:
            return False
        return any(m["role"] in ("agent", "hr") for m in self.db.get_messages(cand["id"]))

    def _next_after(self, cand: dict, **prog_override) -> str:
        """Joriy bosqich shu xabarda tugasa — keyingi bosqich ko'rsatmasi (bir xabarda davom etish uchun)."""
        prog = {**(cand.get("progress") or {}), **prog_override, "agent_turns": 1, "flow2": True}
        nxt = {**cand, "progress": prog}
        return self._instruction(nxt, self.plan(nxt), first=False)

    def _form_send_text(self, online: bool = False) -> str:
        s = self.cfg.company.screening
        honest = (" Ma'lumotlar to'g'ri va haqqoniy bo'lishi kerakligini, ular suhbatda tekshirilishini bir gapda, "
                  "do'stona eslat." if s.honesty_check else "")
        if online:
            return ("Anketa ONLAYN to'ldiriladi: nomzodning shaxsiy havolasi SHU xabaringning oxiriga avtomatik qo'shiladi "
                    "(havolani o'zing yozma va uydirma). Nomzoddan havolani ochib, savollarga birma-bir javob berishini va "
                    "oxirida «Anketani yuborish» tugmasini bosishini so'ra; javoblar avtomatik saqlanishini, telefonda "
                    "10–15 daqiqa olishini ayt. Nima uchun kerakligini samimiy, chiroyli tushuntir. Ma'no shu: \""
                    + s.form_message.strip() + "\"." + honest + discipline.ask_text(self.cfg, "form")
                    + " Bu xabarda boshqa savol berma.")
        return ("Ishga qabul anketasi fayli SHU xabaringdan keyin avtomatik ilova qilinadi (o'zing fayl yubora olmaysan, "
                "havola berma). Nomzoddan anketani to'ldirib, fayl yoki aniq rasm ko'rinishida yuborishini so'ra va "
                f"nima uchun kerakligini samimiy, chiroyli tushuntir. Ma'no shu: \"{s.form_message.strip()}\"."
                + honest + discipline.ask_text(self.cfg, "form") + " Bu xabarda boshqa savol berma.")

    def _honesty_text(self) -> str:
        s = self.cfg.company.screening
        if not s.honesty_check or not s.honesty_message.strip():
            return ""
        return (" HALOLLIK: samimiy va hurmat bilan (ayblovsiz) tushuntir, ma'no shu: \""
                + s.honesty_message.strip() + "\".")

    def _instruction(self, cand: dict, plan: Plan, *, first: bool | None = None) -> str:
        c = self.cfg.company
        s = c.screening
        prog = cand.get("progress") or {}
        turns = prog.get("agent_turns", 0)
        if first is None:
            first = turns == 0 and not self.contacted_before(cand)
        if plan.phase == "identify":
            opener = (f"Bu suhbatdagi birinchi javobing: salomlash va o'zingni tanishtir: \"{self.greeting}\". "
                      if first else "")
            ask = (opener + "Nomzodni qaysi vakansiya qiziqtirishini aniqla: ochiq vakansiyalarni (nomi va maoshi) "
                   "qisqa sanab, qaysi biri qiziqtirishini so'ra. ")
            if prog.get("vacancy_ask"):
                ask += ("Nomzod e'lon havolasi orqali yozdi, lekin havoladagi kod hech bir vakansiyaga mos kelmadi. "
                        "Vakansiyani TAXMIN QILMA va o'zing birortasini nomlab tabriklama: nomzod qaysi vakansiyani "
                        "aytmaguncha vacancy=null. ")
            if self.filters_first():
                pass   # vakansiya aniqlangach — darhol birlamchi savollar (pastdagi umumiy ko'rsatma)
            elif self.form_due(prog, str(cand.get("channel") or "")):
                return ask + ("Agar nomzod xabaridan vakansiya allaqachon aniq bo'lsa — vacancy ni belgila, vakansiyani "
                              "1–2 gapda tanishtir va anketa bosqichini boshla: "
                              + self._form_send_text(self.online_ok(str(cand.get("channel") or ""))))
            elif self.ext_pending(prog):
                return ask + ("Agar nomzod xabaridan vakansiya allaqachon aniq bo'lsa — vacancy ni belgila, "
                              "vakansiyani 1–2 gapda tanishtir va keyingi qadamni bajar: "
                              + self._instruction(cand, Plan(vacancy=None, phase="ext_tests",
                                                             ext_pending=self.ext_pending(prog)), first=False))
            return ask + ("Agar nomzod xabaridan vakansiya allaqachon aniq bo'lsa — vacancy ni belgila va darhol "
                          "skriningni boshla (vakansiyani 1–2 gapda tanishtirib, birinchi savollarni ber).")
        if plan.phase == "form":
            if prog.get("form") != "sent":
                head = (f"Birinchi javobing — avval qisqa salomlash va tanishtirish: \"{self.greeting}\". "
                        if first else "")
                step = "Endi anketa bosqichi. " if self.filters_first() else "Vakansiya aniqlandi. Endi anketa bosqichi. "
                return head + step + self._form_send_text(self.online_ok(str(cand.get("channel") or "")))
            nxt = self._next_after(cand, form="received")
            if prog.get("form_mode") == "online":
                link = self.form_link(cand["id"]) if cand.get("id") is not None else ""
                return ("Nomzodga onlayn anketa havolasi berilgan" + (f" ({link})" if link else "") + ". Nomzod anketani "
                        "yuborsa, tizim buni o'zi qayd etadi va sen bu haqda alohida xabar olasan. Shuning uchun "
                        "form_status=received QO'YMA — faqat nomzod anketani qog'ozda to'ldirib, fayl yoki rasm yuborgan "
                        "bo'lsa qo'y (shunda qisqa minnatdorchilik bildir va SHU xabarda keyingi qadamni bajar: " + nxt + "). "
                        "Nomzod «to'ldirdim» desa-yu, tizimda hali qayd yo'q — havoladagi oxirgi sahifada «Anketani "
                        "yuborish» tugmasini bosishini muloyim so'ra. Havola ochilmasa yoki savol bo'lsa — qisqa yordam ber "
                        "(havolani aynan shu ko'rinishda qayta berishing mumkin). Anketani to'ldirishdan aniq bosh tortsa — "
                        "majburlama: form_status=refused, hr_note ga yoz va keyingi qadamga o't. Anketadagi shaxsiy "
                        "ma'lumotlarni (millati, sog'lig'i, sudlanganlik, oila a'zolari) muhokama qilma va facts ga yozma.")
            return ("Nomzoddan to'ldirilgan anketani kutyapmiz (anketa fayli unga avval yuborilgan). Oxirgi xabar(lar)da "
                    "to'ldirilgan anketa bo'lsa (fayl yoki rasm, yoki barcha bandlarga matnli javob) — form_status="
                    "received, qisqa minnatdorchilik bildir va SHU xabarning o'zida keyingi qadamni bajar: " + nxt +
                    " Nomzod savol bersa — qisqa javob ber va anketani muloyim eslat. Anketani to'ldirishdan aniq bosh "
                    "tortsa — majburlama: form_status=refused, hr_note ga yoz va keyingi qadamga o't. Anketadagi shaxsiy "
                    "ma'lumotlarni (millati, sog'lig'i, sudlanganlik, oila a'zolari) muhokama qilma va facts ga yozma.")
        if plan.phase == "ext_tests":
            pend = plan.ext_pending
            links = "\n".join(f"  {i}. {t.title} — {t.url}  (test_id: {t.id})" for i, t in enumerate(pend, 1))
            if not prog.get("ext_asked"):
                return ("Endi onlayn testlar bosqichi. Nomzoddan quyidagi testlardan o'tib, natija sahifasining skrinshotini "
                        "yoki havolasini yuborishini so'ra. Nima uchun kerakligini chiroyli, samimiy tushuntir (ma'no "
                        f"shu: \"{s.tests_message.strip()}\"). Havolalarni aynan shunday, raqamlangan ro'yxat qilib ber:\n"
                        + links + "\n" + self._honesty_text() + discipline.ask_text(self.cfg, "tests")
                        + " Bu xabarda boshqa savol berma.")
            nxt = self._next_after(cand, ext_results={**(prog.get("ext_results") or {}),
                                                      **{t.id: "-" for t in pend}})
            return ("Onlayn test natijalarini kutyapmiz. Hali kelmaganlari:\n" + links + "\n"
                    "Oxirgi xabar(lar)da natija bo'lsa (skrinshot tavsifi yoki havola) — ext_results ga yoz: test_id va "
                    "qisqa natija (IQ uchun ball, 16Personalities uchun tur, masalan ENTJ-A). Natijani baholama va "
                    "izohlama. Rasm tavsifida natija ko'rinmasa — aniqroq skrinshot so'ra. Kelmagan testni havolasi bilan "
                    "muloyim eslat. Nomzod testni topshirishdan aniq bosh tortsa — majburlama, ext_results ga \"bermadi\" "
                    "deb yoz. Hamma natija kelgan bo'lsa — rahmat ayt va SHU xabarda keyingi qadamni bajar: " + nxt)
        if plan.phase == "screening":
            items = [f"[{m.id}] (MAJBURIY) {m.ask or m.text}" for m in plan.remaining_musts]
            items += [f"[{t.id}] {t.ask}" for t in plan.remaining_topics]
            asked_before = (sum(1 for m in self.db.get_messages(cand["id"]) if m["role"] == "agent")
                            if cand.get("id") is not None else 0)
            if prog.get("flow2") and (prog.get("form") or prog.get("ext_asked")) and not prog.get("screen_started"):
                asked_before = 0      # anketa/testlardan keyingi birinchi skrining xabari
            head = ""
            if first:
                head = f"Birinchi javobing — avval qisqa salomlash va tanishtirish: \"{self.greeting}\". "
            if asked_before <= 1:
                head += ("Vakansiyani 1–2 gapda tanishtir (maosh, grafik, joy) va quyidagi ro'yxatdan eng "
                         "muhim 3–5 tasini raqamlangan qisqa ro'yxat qilib so'ra. ")
            else:
                head += "Quyidagi ro'yxatdan keyingi 1–2 tasini so'ra (avval MAJBURIY talablarni). "
            out = head + "Qolgan mavzular:\n" + "\n".join(f"  {i}" for i in items)
            if self.filters_first():
                done = [m.id for m in plan.remaining_musts] + [t.id for t in plan.remaining_topics]
                nxt = self._next_after(cand, covered=sorted(set(prog.get("covered") or []) | set(done)))
                out += ("\nAgar nomzodning oxirgi xabar(lar)ida shu ro'yxatdagi HAMMA mavzuga javob bo'lsa — ularni covered "
                        "ga yoz va SHU xabarda keyingi qadamni bajar: " + nxt)
            return out
        if plan.phase == "testing":
            parts = []
            if plan.awaiting_test is not None:
                a = plan.awaiting_test
                parts.append(f"Nomzod [{a.id}] test savoliga javob berishi kerak edi: \"{a.question}\". "
                             f"Oxirgi xabari shu savolga javob bo'lsa — test_answers ga yoz. Javob umuman "
                             f"bo'lmasa yoki juda noaniq bo'lsa — savolni muloyim qayta so'ra (bir marta). "
                             f"Nomzod javob berishdan bosh tortsa yoki ikkinchi marta ham javob bermasa — "
                             f"test_answers ga \"javob bermadi\" deb yoz va davom et.")
                if plan.next_test is not None:
                    n = plan.next_test
                    parts.append(f"Javob olingan bo'lsa — shu xabarning o'zida keyingi savolni ber: [{n.id}] "
                                 f"\"{n.question}\" (test_asked=[\"{n.id}\"]).")
                else:
                    parts.append("Javob olingan bo'lsa — bu oxirgi test savoli edi: nomzodga rahmat ayt, "
                                 f"ma'lumotlari HR mutaxassisiga yuborilganini va natija {c.response_sla} ichida "
                                 "ma'lum qilinishini ayt, status=finished.")
            elif plan.next_test is not None:
                n = plan.next_test
                if plan.tests_done == 0:
                    own = (" — javobni o'zingiz, tashqi yordam yoki AI'siz yozing" if s.honesty_check else "")
                    parts.append("Skrining tugadi. Endi 1 gapda bir nechta qisqa amaliy savol berishingni ayt "
                                 f"(to'g'ri-noto'g'ri yo'q, o'z tajribangizdan javob bering{own}) va birinchi savolni ber: ")
                else:
                    parts.append("Keyingi test savolini ber: ")
                parts[-1] += f"[{n.id}] \"{n.question}\" (test_asked=[\"{n.id}\"])."
            return " ".join(parts)
        if plan.phase == "closing":
            return ("Barcha ma'lumot yig'ildi. Nomzodga rahmat ayt, ma'lumotlari HR mutaxassisiga yuborilganini va "
                    f"natija {c.response_sla} ichida ma'lum qilinishini ayt. status=finished.")
        # after
        stage = cand["stage"]
        extra = ""
        if stage == "interview" and cand.get("interview_at"):
            extra = (f" Nomzod yuzma-yuz suhbatga taklif qilingan: {cand['interview_at']}, joy: {c.interview.place}. "
                     f"O'zi bilan olib kelsin: {c.interview.what_to_bring}.")
            iv = prog.get("interview") or {}
            if iv.get("at"):
                now_st = {"confirmed": "nomzod tasdiqlagan", "reschedule": "nomzod boshqa vaqt so'ragan"}.get(
                    iv.get("cand"), "javob kutilmoqda")
                extra += (" Nomzod vaqtni tasdiqlasa — interview_answer=confirmed. Boshqa vaqt so'rasa yoki kela "
                          "olmasligini aytsa — interview_answer=reschedule, interview_alt ga u taklif qilgan vaqt/sababni "
                          "yoz va HR mutaxassisi yangi vaqtni tasdiqlab xabar berishini ayt (vaqtni o'zing belgilama). "
                          f"Hozirgi holat: {now_st}.")
        return ("Suhbat yakunlangan, ma'lumotlar HR'da (natijani nomzodga AYTMA)." + extra +
                " Nomzod savoliga qisqa javob ber; yangi ma'lumot bersa — facts ga yoz. Ortiqcha savol berma. "
                "status=continue.")

    def state_message(self, cand: dict, plan: Plan, next_step: str = "") -> str:
        c = self.cfg.company
        prof = cand.get("profile") or {}
        prog = cand.get("progress") or {}
        facts = "\n".join(f"  - {k}: {f.get('value')}" for k, f in prof.items()) or "  —"
        v = plan.vacancy
        vac_line = f"{v.slug} — {v.title}" if v else "ANIQLANMAGAN"
        if v and prog.get("vacancy_ref") == v.slug:
            vac_line += " (nomzod shu vakansiya e'loni havolasi orqali yozdi — aynan shu vakansiya haqida gaplash)"
        if v and prog.get("vacancy_guess") and not prog.get("vacancy_confirmed"):
            vac_line += " (kalit so'z bo'yicha taxmin — nomzod boshqasini nazarda tutsa, to'g'rila)"
        src = cand.get("source") or "inbound"
        src_line = "nomzod o'zi yozdi" if src == "inbound" else f"{src}"
        lines = [
            "[HOLAT — tizim xabari, nomzodga ko'rinmaydi]",
            f"Hozir: {human_now(c.utc_offset_hours)} (mahalliy vaqt)",
            f"Nomzod: {cand.get('full_name') or '—'} @{cand.get('username') or '—'}; manba: {src_line}; "
            f"bosqich: {label(cand['stage'])}",
            f"Vakansiya: {vac_line}",
            f"Yig'ilgan faktlar:\n{facts}",
        ]
        if v and v.status != "open":
            # ochiq vakansiyalar ro'yxatida (tizim matnida) yo'q — tavsifini shu yerda beramiz
            lines.append(f"Vakansiya tavsifi (holati: {v.status}):\n{prompts.vacancy_card(self.cfg, v)}")
            if v.status == "closed":
                lines.append("Bu vakansiya yopilgan: nomzodga buni muloyim ayt va ochiq vakansiyalardan mosini taklif qil.")
        lines.append("Bazada qayd etilgan (o'tgan voqea sifatida faqat shularni ayt): " + self.recorded_events(cand))
        if cand.get("source_text"):
            lines.append(f"Nomzod e'loni (biz uni shu orqali topganmiz): \"{short(cand['source_text'], 600)}\"")
        if v and v.test:
            answered = list((prog.get("test_answers") or {}).keys())
            lines.append(f"Test: javob olingan — {', '.join(answered) or 'yo`q'}; jami {len(v.test)} ta")
        lines.append(f"Agent xabarlari: {prog.get('agent_turns', 0)} / {c.max_agent_turns}")
        if prog.get("form"):
            lines.append("Anketa: " + {"sent": "yuborilgan, to'ldirilganini kutyapmiz", "received": "olindi (HR'da)",
                                       "refused": "nomzod to'ldirmadi", "skipped": "—"}.get(prog["form"], prog["form"]))
        ext = prog.get("ext_results") or {}
        if ext:
            lines.append("Onlayn testlar: " + "; ".join(f"{k}: {v}" for k, v in ext.items()))
        lines.extend(discipline.state_lines(self.cfg, prog))
        if plan.phase != "after" and integrity.needs_verification(prog):
            lines.append(integrity.verify_instruction(self.cfg, prog))
        lim = c.screening.offtopic_limit
        n = int(prog.get("offtopic", 0))
        if n:
            lines.append(f"Mavzudan chetga chiqish: {n} marta (muloyim qaytarish chegarasi: {lim})")
        if n > lim:
            lines.append("DIQQAT: nomzod mavzudan chetga chiqmaslik haqida jiddiy ogohlantirilgan. Yana chetga chiqsa — "
                         "qisqa, xotirjam javob ber va vakansiyaga qaytar (off_topic=true); HR xabardor qilinadi.")
        elif n >= lim:
            lines.append(f"DIQQAT: nomzod {n} marta vakansiyaga aloqasiz mavzuga o'tdi. Oxirgi xabari ham aloqasiz bo'lsa — "
                         "hurmat bilan, lekin jiddiy ogohlantir: bu suhbat faqat vakansiya bo'yicha; mavzuga qaytmasa "
                         "arizasi rad etilishi mumkin (off_topic=true).")
        changed = self._settings_changed_since(cand)
        if changed:
            lines.append("DIQQAT: shu nomzod bilan oxirgi yozishmadan keyin rahbar panelda sozlamalarni o'zgartirgan. "
                         "Tizim matnidagi JORIY qiymatlarga tayan (maosh, grafik, manzil, ish vaqti, talablar, anketa, "
                         "testlar, ish tartibi). Agar oldin nomzodga boshqacha qiymat aytgan bo'lsang va u hozirgi "
                         "mavzuga tegishli bo'lsa — yangilanganini bir gapda ayt; eski qiymatni takrorlama.")
        lines.append(f"KEYINGI QADAM: {next_step or self._instruction(cand, plan)}")
        return "\n".join(lines)

    def _settings_changed_since(self, cand: dict) -> bool:
        if not self.cfg_rev or cand.get("id") is None:
            return False
        last = next((m for m in reversed(self.db.get_messages(cand["id"], limit=40)) if m["role"] in ("agent", "hr")),
                    None)
        return bool(last and str(last.get("created_at") or "") < self.cfg_rev)

    # ------------------------------------------------------------- xabarlar
    def history(self, cid: int, window: int | None = None) -> list[dict]:
        """window — oxirgi shuncha xabar (None — hammasi). Qisqartirilsa, boshiga izoh qo'yiladi."""
        msgs: list[dict] = []
        rows = self.db.get_messages(cid, limit=window + 1) if window else self.db.get_messages(cid)
        if window and len(rows) > window:
            rows = rows[1:]
            msgs.append({"role": "user", "content": "(Suhbatning oldingi qismi qisqartirildi: undagi faktlar, test "
                                                    "javoblari va bosqich [HOLAT] da yozilgan.)"})
        for m in rows:
            role = ROLE_MAP.get(m["role"])
            if role is None:
                continue
            text = m["text"].strip()
            if not text:
                continue
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n" + text
            else:
                msgs.append({"role": role, "content": text})
        if msgs and msgs[0]["role"] == "assistant":
            msgs.insert(0, {"role": "user", "content": "(Suhbatni kompaniya tomoni boshlagan.)"})
        return msgs

    # ------------------------------------------------------------------ navbat
    async def respond(self, cand: dict, *, extra_instruction: str = "", next_step: str = "",
                      voice: bool = False) -> TurnResult:
        """Nomzodning so'nggi xabarlariga javob tayyorlaydi va profilni yangilaydi.
        next_step — rejadagi keyingi qadam o'rniga (masalan, rad javobi yoki suhbatga taklif).
        voice — javob ovozli xabar bo'lib o'qiladi: og'zaki uslub, tezroq javob."""
        if voice:
            extra_instruction = (VOICE_STYLE + (" " + extra_instruction if extra_instruction else "")).strip()
        cid = cand["id"]
        # 1) Vakansiyani kalit so'z bo'yicha oldindan aniqlash (LLM keyin tasdiqlaydi yoki to'g'rilaydi)
        if not cand.get("vacancy") and not (cand.get("progress") or {}).get("vacancy_ask"):
            text = " ".join(m["text"] for m in self.db.get_messages(cid) if m["role"] == "candidate")
            guess = match_vacancy(text, self.aliases)
            if guess:
                prog = dict(cand.get("progress") or {})
                prog["vacancy_guess"] = guess
                cand = self.db.update_candidate(cid, vacancy=guess, progress=prog)

        # 2.6.0: halollik belgilari (AI uslubi, nusxa ko'chirish tezligi) — kodda, AI chaqiruvisiz
        prog0 = dict(cand.get("progress") or {})
        before = (prog0.get("integ_seen"), len((prog0.get("integrity") or {}).get("flags") or []))
        integrity.check_message(self.cfg, self.db, cid, prog0)
        if (prog0.get("integ_seen"), len((prog0.get("integrity") or {}).get("flags") or [])) != before:
            cand = self.db.update_candidate(cid, progress=prog0)
        plan = self.plan(cand)
        verify = plan.phase != "after" and integrity.needs_verification(cand.get("progress") or {})
        messages = self.history(cid, HISTORY_WINDOW)
        if not messages or messages[-1]["role"] != "user":
            messages.append({"role": "user", "content": "(Nomzoddan yangi xabar yo'q.)"})
        state = self.state_message(cand, plan, next_step)
        if extra_instruction:
            state += f"\nQO'SHIMCHA KO'RSATMA: {extra_instruction}"
        messages = self.llm.add_system_note(messages, state)

        # Suhbat — tezkor "chat" modelida (Sozlamalar → AI): nomzod javobni soniyalarda oladi va arzon.
        # Yakuniy baholash baribir asosiy (kuchliroq) modelda bo'ladi (evaluator).
        turn = await self.llm.parse(system=self.active_system(cand.get("channel")), messages=messages, schema=InterviewTurn,
                                    purpose="interview", effort="medium", max_tokens=6000,
                                    fast=True, hedge=15.0)
        return self.apply(cand, plan, turn, custom=bool(next_step), verify=verify)

    def apply(self, cand: dict, plan: Plan, turn: InterviewTurn, *, custom: bool = False,
              verify: bool = False) -> TurnResult:
        """custom — maxsus qadam (rad javobi, taklif, rahbar topshirig'i): anketa fayli ilova qilinmaydi.
        verify — shu navbatda nomzoddan halollik bo'yicha aniqlashtirish so'ralishi kerak edi."""
        cid = cand["id"]
        prof = dict(cand.get("profile") or {})
        prog = dict(cand.get("progress") or {})
        was_ext_asked = bool(prog.get("ext_asked"))
        open_before = {k for k, d in (prog.get("deadlines") or {}).items() if d.get("status") == "pending"}
        ts = now_iso()
        for f in turn.facts:
            key = f.key.strip()
            if key and f.value.strip():
                prof[key] = {"value": f.value.strip(), "evidence": f.evidence.strip(), "at": ts}

        updates: dict = {"profile": prof, "language": turn.language}
        # Vakansiya
        vac = turn.vacancy if turn.vacancy in self.cfg.vacancies else None
        ref = prog.get("vacancy_ref")
        if vac and ref and ref == cand.get("vacancy") and vac != ref \
                and match_vacancy(self._recent_candidate_text(cid), self.all_aliases) != vac:
            # 2.6.3: vakansiya e'lon kodidan aniq — nomzod o'zi boshqasini nomlamaguncha AI uni almashtirmaydi
            self.db.log(cid, "vacancy_keep", f"AI {vac} ni taklif qildi; e'lon bo'yicha {ref} qoldirildi")
            vac = None
        if vac and vac != cand.get("vacancy"):
            updates["vacancy"] = vac
            prog["test_asked"], prog["test_answers"] = [], {}
            prog.pop("vacancy_ref", None)
            self.db.log(cid, "vacancy", f"{cand.get('vacancy')} → {vac}")
        if vac:
            prog["vacancy_confirmed"] = True
            prog.pop("vacancy_ask", None)

        covered = set(prog.get("covered") or [])
        covered.update(c.strip() for c in turn.covered if c.strip())
        prog["covered"] = sorted(covered)

        # Test savollari
        v = self.cfg.vacancy(updates.get("vacancy") or cand.get("vacancy"))
        valid_tests = {t.id for t in v.test} if v else set()
        answers = dict(prog.get("test_answers") or {})
        for a in turn.test_answers:
            if a.question_id in valid_tests and a.answer.strip():
                prev = answers.get(a.question_id)
                answers[a.question_id] = f"{prev}\n{a.answer.strip()}" if prev else a.answer.strip()
        prog["test_answers"] = answers
        asked = list(prog.get("test_asked") or [])
        newly = [t for t in turn.test_asked if t in valid_tests and t not in asked]
        if not newly and plan.phase == "testing" and plan.next_test is not None and turn.status == "continue" \
                and "vacancy" not in updates and turn.reply.strip():
            awaiting_done = plan.awaiting_test is None or plan.awaiting_test.id in answers
            if awaiting_done:
                newly = [plan.next_test.id]  # ko'rsatma bo'yicha savol berildi deb hisoblaymiz
        prog["test_asked"] = asked + newly

        # 2.4.0 tartibi: anketa, onlayn testlar, mavzudan chetga chiqish
        attach, alert, link_text = None, "", ""
        s = self.cfg.company.screening
        replied = bool(turn.reply.strip())
        if self.new_flow(prog):
            prog["flow2"] = True
        if turn.form_status == "received" and prog.get("form_mode") == "online" and prog.get("form") == "sent" \
                and not self._paper_form(cid):
            turn.form_status = "none"   # 3.6.0: onlayn anketani tizim o'zi qayd etadi — AI "to'ldirdim" so'ziga ishonmaydi
        if turn.form_status in ("received", "refused") and prog.get("form") != "received":
            prog["form"] = turn.form_status
            self.db.log(cid, "form_" + turn.form_status, "")
            discipline.complete(prog, "form", refused=turn.form_status == "refused")
        if not custom and plan.phase == "form" and prog.get("form") == "sent" and replied \
                and turn.form_status == "none":
            prog["form_turns"] = int(prog.get("form_turns", 0)) + 1
            if prog["form_turns"] >= PHASE_TURN_LIMIT:
                self.db.add_message(cid, "note", "[Anketa] Nomzod anketani hali yubormadi — keyingi bosqichga o'tildi.",
                                    kind="note")
        valid_ext = {t.id for t in s.tests}
        ext = dict(prog.get("ext_results") or {})
        new_ext: dict[str, str] = {}
        for r in turn.ext_results:
            tid, val = r.test_id.strip(), r.result.strip()
            if tid in valid_ext and val:
                if ext.get(tid) != val:
                    new_ext[tid] = val
                ext[tid] = val
                prof[tid] = {"value": val, "evidence": "onlayn test natijasi", "at": ts}
        if ext:
            prog["ext_results"] = ext
        if new_ext:
            integrity.check_results(self.cfg, self.db, cid, prog, new_ext)   # juda tez keldimi, dalil bormi
        if valid_ext and all(t in ext for t in valid_ext):
            discipline.complete(prog, "tests", refused=all(ext[t].strip().lower() == "bermadi" for t in valid_ext))
        # "avval birlamchi savollar" tartibi: shu xabarda bosqich tugadimi (keyingi qadam shu xabarda bajarildi)
        ff = self.filters_first()
        screen_done = ff and plan.phase == "screening" and {m.id for m in plan.remaining_musts} | \
            {t.id for t in plan.remaining_topics} <= (covered | set(prof))
        ext_done = ff and plan.phase == "ext_tests" and all(t.id in ext for t in plan.ext_pending)
        if screen_done and turn.status == "continue":
            nxt = self.plan({**cand, "vacancy": v.slug if v else None, "profile": prof, "progress": prog})
            if nxt.phase == "ext_tests" and replied:
                prog["ext_asked"] = True       # birlamchi savollardan keyin shu xabarda testlar so'raldi
            screen_to_form = nxt.phase == "form"
        else:
            screen_to_form = False
        if ff:
            form_step = plan.phase == "form" or ((ext_done or screen_to_form) and turn.status == "continue")
        else:
            form_step = plan.phase == "form" or (plan.phase == "identify" and vac is not None)
        chan = str(cand.get("channel") or "")
        send_form = (not custom and replied and turn.status == "continue" and self.form_ready(chan) and prog.get("form") is None
                     and form_step and self.form_due(prog, str(cand.get("channel") or "")))
        opened: set[str] = set()
        if send_form:
            link = self.form_link(cid, prog) if self.online_ok(chan) else ""
            if link:
                prog["form_mode"] = "online"
                link_text = anketa.link_line(turn.language, link)
            else:
                prog["form_mode"] = "file"
                attach = self.form_file
            prog["form"] = "sent" if (link or attach is not None) else None
            prog["form_sent_at"] = now_iso()
            if prog["form"] and discipline.open_item(prog, "form", self.cfg, agreed=turn.deadline_until, reason=turn.deadline_reason):
                opened.add("form")
        if not custom and replied and s.tests_enabled and s.tests and prog.get("flow2"):
            if plan.phase == "ext_tests":
                if prog.get("ext_asked"):
                    prog["ext_turns"] = int(prog.get("ext_turns", 0)) + 1
                prog["ext_asked"] = True
            elif not ff and plan.phase == "form" and prog.get("form") in ("received", "refused"):
                prog["ext_asked"] = True          # anketadan keyin shu xabarda testlar so'raldi
            elif not ff and plan.phase == "identify" and vac is not None and not send_form and not self.form_due(prog, str(cand.get("channel") or "")):
                prog["ext_asked"] = True
        if prog.get("ext_asked") and not was_ext_asked and replied:
            prog["ext_asked_at"] = now_iso()
            if discipline.open_item(prog, "tests", self.cfg, agreed=turn.deadline_until, reason=turn.deadline_reason):
                opened.add("tests")
        # Nomzod bilan yangi muddat kelishildi (uzaytirish): joriy bosqichdagi ochiq muddat
        if turn.deadline_until.strip() and not opened and open_before:
            item = {"form": "form", "ext_tests": "tests"}.get(plan.phase)
            item = item if item in open_before else sorted(open_before)[0]
            d = discipline.extend(prog, item, self.cfg, turn.deadline_until, turn.deadline_reason)
            if d is not None:
                self.db.log(cid, "deadline", f"{item}: {d.get('due')} ({turn.deadline_reason.strip() or 'sababsiz'})")
        if verify and replied:
            it = dict(prog.get("integrity") or {})
            it["verify_asked"] = now_iso()
            prog["integrity"] = it
        # Yuzma-yuz suhbat taklifiga javob (tasdiqladi / boshqa vaqt so'radi) — bosh HR'ga xabar beriladi
        iv = dict(prog.get("interview") or {})
        if cand["stage"] == "interview" and iv and turn.interview_answer != "none" \
                and (iv.get("cand") != turn.interview_answer or turn.interview_alt.strip() != iv.get("alt", "")):
            iv["cand"] = turn.interview_answer
            iv["alt"] = turn.interview_alt.strip()[:300]
            iv["answered_at"] = now_iso()
            prog["interview"] = iv
            alert = "interview_" + turn.interview_answer
            self.db.log(cid, "interview_" + turn.interview_answer, iv["alt"])
        if plan.phase in ("screening", "testing") and replied:
            prog["screen_started"] = True
        if turn.off_topic:
            prog["offtopic"] = int(prog.get("offtopic", 0)) + 1
            if prog["offtopic"] > s.offtopic_limit + 1 and not prog.get("offtopic_alerted") and not alert:
                prog["offtopic_alerted"] = True
                alert = "offtopic"
                self.db.log(cid, "offtopic", f"{prog['offtopic']} marta mavzudan chetga chiqdi")

        if replied:
            prog["agent_turns"] = int(prog.get("agent_turns", 0)) + 1
        updates["profile"] = prof
        updates["progress"] = prog

        new_keys = {f.key.strip() for f in turn.facts}
        # Nomzod o'zi aytgan ism Telegram profilidagi taxallusdan ustun
        if "full_name" in prof and ("full_name" in new_keys or not cand.get("full_name")):
            updates["full_name"] = prof["full_name"]["value"]
        if "phone" in prof:
            raw = prof["phone"]["value"]
            updates["phone"] = normalize_phone(raw, self.cfg.company.phone_country_code) or raw
        if turn.hr_note.strip():
            self.db.add_message(cid, "note", f"[AI izohi] {turn.hr_note.strip()}", kind="note")

        status = turn.status
        stage = cand["stage"]
        finished = False
        if status == "finished":
            finished = stage not in EVALUATED and stage not in ("interview", "hired")
        elif status == "declined":
            stage = "declined"
        elif status == "opt_out":
            stage = "declined"
            updates["opted_out"] = True
        elif status == "not_candidate":
            stage = "not_candidate"
            updates["ai_paused"] = True
        elif status == "needs_human":
            updates["needs_human"] = turn.hr_note.strip() or "Nomzod HR mutaxassisini so'radi"
            updates["ai_paused"] = True
        if status in ("continue", "needs_human") and stage in ("new", "lead", "screening", "testing"):
            stage = "testing" if prog["test_asked"] else "screening"

        # Juda uzun suhbat — yakunlab baholashga yuboramiz
        if status == "continue" and prog["agent_turns"] >= self.cfg.company.max_agent_turns \
                and stage in ("screening", "testing"):
            finished = True
            self.db.log(cid, "max_turns", "Agent xabarlari limiti — baholashga yuborildi")

        updated = self.db.update_candidate(cid, **updates)
        if stage != cand["stage"]:
            updated = self.db.set_stage(cid, stage, f"AI: {status}")
        # Barcha ma'lumot va test javoblari yig'ilgan bo'lsa — model "continue" desa ham baholashga o'tamiz
        if status == "continue" and not finished and stage in ("screening", "testing") \
                and self.plan(updated).phase == "closing":
            finished = True
        reply = turn.reply.strip()
        if link_text and reply:
            reply += "\n\n" + link_text   # 3.6.0: havola AI matniga emas, tizimga bog'liq — doim to'g'ri va to'liq
        return TurnResult(reply=reply, status=status, stage=stage, finished=finished, turn=turn,
                          attach=attach, alert=alert)

    # ----------------------------------------------------------- maxsus holat
    async def opening(self, cand: dict) -> TurnResult:
        """Topilgan nomzodga (outreach) birinchi xabar."""
        if self.contacted_before(cand):
            note = ("Bu odam bilan oldin yozishgansan (yuqoridagi yozishmaga qara) — o'zingni QAYTA TANISHTIRMA. Qisqa "
                    "salom ber, mos vakansiyani 1–2 gapda taklif qil va qiziqsa bir nechta savol berishga ruxsat so'ra. "
                    "Bu xabarda skrining savollarini HALI BERMA. Bosim o'tkazma, 3–4 gapdan oshmasin.")
            return await self.respond(cand, extra_instruction=note)
        note = ("Bu nomzodga biz BIRINCHI yozyapmiz (u bizga yozmagan). U yuqoridagi e'lonni joylagan. "
                "Qisqa salomlash, o'zingni tanishtir, e'lonini ko'rganingni ayt, mos vakansiyani 1–2 gapda taklif qil "
                "va qiziqsa bir nechta savol berishga ruxsat so'ra. Bu xabarda skrining savollarini HALI BERMA. "
                "Bosim o'tkazma, 3–4 gapdan oshmasin.")
        return await self.respond(cand, extra_instruction=note)

    async def followup(self, cand: dict) -> TurnResult:
        """Javob bermagan nomzodga eslatma. 2.6.4: matn faqat bazadagi holatdan quriladi — anketa, test, qo'ng'iroq
        kabi voqealar bazada bo'lmasa tilga olinmaydi; AI shunday gap yozsa yoki AI ishlamasa — tayyor shablon."""
        h = self.cfg.company.followup.after_hours
        since = f"{h / 24:g} kundan" if h >= 24 and not h % 24 else f"{h:g} soatdan"
        q = self.last_question(cand["id"])
        ask = (f"Oxirgi berilgan savolni qisqa eslat: \"{q}\". " if q else
               "Oldingi savol yoki voqeani tilga olma (bazada eslatiladigan savol yo'q). ")
        note = (f"Nomzod {since} beri javob bermadi. Bitta qisqa, muloyim eslatma yoz: suhbatni davom ettirishga "
                f"qiziqishini so'ra. {ask}Bazada qayd etilmagan voqeani (anketa, test, qo'ng'iroq, nomzod biror narsa "
                "yuborgani) aytma. Bosim o'tkazma, 2–3 gapdan oshmasin. status=continue.")
        if self.llm.blocked():
            return TurnResult(reply=self.followup_template(cand, q), status="continue", stage=cand["stage"],
                              finished=False)
        res = await self.respond(cand, next_step=note)
        bad = self.unsupported_claims(cand, res.reply)
        if bad:
            log.warning("Eslatmada bazada yo'q voqea (%s) — shablon ishlatildi: nomzod #%s", ", ".join(bad), cand["id"])
            self.db.log(cand["id"], "followup_fixed", ", ".join(bad))
            res.reply, res.attach = self.followup_template(cand, q), None
        return res

    # ------------------------------------------------------------------ bazadagi holat (2.6.4)
    def recorded_events(self, cand: dict) -> str:
        """Nomzod bilan bo'lgan voqealar — faqat bazadagi yozuvlardan (AI ularni to'qimasligi uchun)."""
        prog = cand.get("progress") or {}
        msgs = self.db.get_messages(cand["id"]) if cand.get("id") is not None else []
        form = prog.get("form")
        out = [{None: "anketa yuborilmagan", "sent": "anketa nomzodga yuborilgan, hali qaytmagan",
                "received": "nomzod anketani yubordi", "refused": "nomzod anketani to'ldirmadi",
                "skipped": "anketa bosqichi o'tkazib yuborilgan"}.get(form, f"anketa: {form}")]
        ext = prog.get("ext_results") or {}
        if ext:
            out.append("onlayn test natijalari keldi: " + ", ".join(ext))
        else:
            out.append("onlayn testlar so'ralgan, natija yo'q" if prog.get("ext_asked") else
                       "onlayn testlar hali so'ralmagan")
        if prog.get("test_answers"):
            out.append(f"vakansiya test savollariga {len(prog['test_answers'])} ta javob bor")
        calls = [m for m in msgs if m["role"] == "agent" and (m["text"] or "").startswith(CALL_END)]
        out.append(f"telefonda {len(calls)} marta gaplashilgan" if calls else "telefon suhbati bo'lmagan")
        sent = any(m["role"] == "candidate" and m.get("kind") in CAND_FILE_KINDS for m in msgs)
        out.append("nomzod fayl yuborgan" if sent else "nomzod fayl yubormagan")
        return "; ".join(out)

    def last_question(self, cid: int) -> str:
        """Agentning oxirgi yozma xabaridagi savol (bo'lmasa — bo'sh). Qo'ng'iroq yozuvlari hisobga olinmaydi."""
        for m in reversed(self.db.get_messages(cid)):
            if m["role"] == "candidate":
                return ""
            if m["role"] == "agent" and m.get("kind") in ("text", "voice") and "?" in (m["text"] or ""):
                qs = [x for x in re.split(r"(?<=[.!?])\s+", m["text"].strip()) if x.endswith("?")]
                return short(qs[-1], 200) if qs else ""
        return ""

    def unsupported_claims(self, cand: dict, text: str) -> list[str]:
        """Matnda bazada qayd etilmagan voqea tilga olinganmi (anketa, test, qo'ng'iroq, nomzod yuborgani)."""
        lat = to_latin(text or "")
        prog = cand.get("progress") or {}
        msgs = self.db.get_messages(cand["id"])
        bad = []
        if CLAIM_FORM.search(lat) and prog.get("form") not in ("sent", "received", "refused"):
            bad.append("anketa")
        if CLAIM_TEST.search(lat) and not (prog.get("ext_asked") or prog.get("ext_results")
                                           or prog.get("test_asked") or prog.get("test_answers")):
            bad.append("test")
        if CLAIM_CALL.search(lat) and not any(m.get("kind") == "call" for m in msgs):
            bad.append("qo'ng'iroq")
        if CLAIM_SENT.search(lat) and prog.get("form") != "received" and not any(
                m["role"] == "candidate" and m.get("kind") in CAND_FILE_KINDS for m in msgs):
            bad.append("nomzod yuborgan")
        return bad

    def followup_template(self, cand: dict, question: str = "") -> str:
        """AI'siz eslatma: faqat vakansiya nomi va (bo'lsa) oxirgi savol — bazadagi ma'lumotdan."""
        v = self.cfg.vacancy(cand.get("vacancy"))
        lang = cand.get("language") or ""
        if lang == "ru":
            head = "Здравствуйте! " + (f"Продолжим разговор по вакансии «{v.title}»?" if v else "Продолжим наш разговор?")
            return head + (f"\n\nНапомню вопрос: {question}" if question else "")
        if lang == "en":
            head = "Hello! " + (f"Shall we continue our conversation about the {v.title} position?" if v
                                else "Shall we continue our conversation?")
            return head + (f"\n\nMy last question was: {question}" if question else "")
        head = "Assalomu alaykum! " + (f"{v.title} vakansiyasi bo'yicha suhbatimizni davom ettiramizmi?" if v
                                       else "Suhbatimizni davom ettiramizmi?")
        return head + (f"\n\nOxirgi savolimiz: {question}" if question else "")
