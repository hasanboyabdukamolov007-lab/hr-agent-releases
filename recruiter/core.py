"""Asosiy servis: kanallar (Telegram, simulyator), AI modullari va sozlash ustasini bog'laydi."""
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from pathlib import Path
from typing import Awaitable, Callable

from . import anketa, configio, discipline, greet_orders, greetings, interviews, prompts, reports, screening
from .address import render as render_address
from .agent import RoleAgent
from .config import AppConfig, load_config
from .db import DB, now_iso
from .evaluator import Evaluator
from .intake import Intake, Proposal
from .interviewer import Interviewer
from .llm import AIPausedError, LLM, LLMError, LLMQuotaError, LLMSetupError
from .playbooks import load_skills
from .roles import RoleBook
from .roles.chats import RoleChats
from .router import Router
from .settings import Settings, load_settings
from .computer.deliver import DesignDelivery
from .connectors import ConnectorBook
from .skillpacks import SkillBook
from .skillpacks.video import VideoJobs
from .skillpacks.runs import SkillRuns, TemplateDialog
from .sourcer import Sourcer
from .stages import EVALUATED

log = logging.getLogger("recruiter.core")
# 2.11.0: hujjat yubora oladigan kanal turlari (channels.base.FILE_KINDS + Telegram akkaunt va simulyator)
FILE_CHANNELS = frozenset({"simulator", "telegram", "tgbot", "whatsapp", "messenger", "email"})

# Kanal yuboruvchisi: sender(nomzod, matn) → tashqi xabar ID si (yoki None);
# ovozli kanal: sender(nomzod, matn, voice=True) → (ID, ovoz bilan yuborildimi)
Sender = Callable[..., Awaitable]
Notifier = Callable[[str, list[Path]], Awaitable[None]]
MAX_FAILS = 3

REJECTION_STEP = ("HR qarori: nomzod bu safar tanlanmadi. Nomzodga qisqa (2–3 gap), hurmatli xabar yoz: vaqti va "
                  "qiziqishi uchun minnatdorchilik bildir, bu safar boshqa nomzodlar tanlanganini ayt (sabab, ball va "
                  "mezonlarni AYTMA), ma'lumotlari saqlanishi va mos vakansiya chiqsa bog'lanilishi mumkinligini ayt. "
                  "Yangi savol berma. status=continue.")


def config_revision(config_dir: Path) -> str:
    """Sozlamalar papkasining "versiyasi" — fayllarning eng so'nggi o'zgarish vaqti (ISO, UTC).
    Suhbat tarixida sozlama o'zgarishidan oldingi gaplar qolganini aniqlash uchun."""
    from datetime import datetime, timezone
    latest = 0.0
    try:
        for p in Path(config_dir).rglob("*"):
            if p.is_file() and p.suffix.lower() in (".yaml", ".yml", ".md", ".txt"):
                latest = max(latest, p.stat().st_mtime)
    except OSError:
        pass
    if not latest:
        return ""
    return datetime.fromtimestamp(latest, tz=timezone.utc).isoformat(timespec="microseconds")



# 3.10.0: Tabrikchi rahbarni yoki u aytgan odamni tabriklaganda — faqat tabrik, begona mavzusiz
GREET_OWNER_RULE = (
    " Rahbar o'zini yoki boshqa odamni tabriklashni so'rasa yoki sinab ko'rsa — tirik odamdek shaxsiy, iliq tabrik "
    "yoz (2–5 gap). Tabrikka kompaniya, uning xizmatlari, mijozlari, banklar, reklama yoki bazadagi boshqa "
    "ma'lumotlarni qo'shma; faqat rahbar aytgan narsaga tayan.")

class Recruiter:
    def __init__(self, settings: Settings, cfg: AppConfig, db: DB, llm: LLM):
        self.settings = settings
        self.cfg = cfg
        self.db = db
        self.llm = llm
        self.senders: dict[str, Sender] = {}
        self.chat_cleaners: dict[str, Callable[[dict], Awaitable[None]]] = {}  # kanal -> chatni o'chirish (cleanup)
        # kanal -> fayl yuborish: file_sender(nomzod, yo'l, izoh) → tashqi xabar ID si (anketa)
        self.file_senders: dict[str, Callable[..., Awaitable]] = {}
        self.voice_channels: set[str] = {"simulator"}   # Telegram ulanganda qo'shiladi
        self.notifiers: list[Notifier] = []
        # 2.6.0: bosh HR menejeriga yuborish (Telegram ulanganda o'rnatiladi) → yetkazildimi
        self.head_hr_sender: Callable[[str], Awaitable[bool]] | None = None
        self.ad_tg = None   # 2.6.0: e'lon kanallari uchun Telegram (search_chats, chat_info, send_admin, apply_link)
        self.pending: dict[str, Proposal] = {}       # tasdiq kutayotgan sozlama takliflari
        self.reload_hooks: list[Callable[[], Awaitable[None]]] = []  # masalan, Telegram kanallarini qayta topish
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        # 2.8.0: rollar (savdo, kotib, nazoratchi …). HR — mavjud oqim; qolganlari RoleAgent orqali.
        self.roles = RoleBook(db)
        self.role_chats = RoleChats(db)
        self.router = Router(self.roles, db, llm)
        self.role_agent = RoleAgent(self)
        # 2.9.0: skillar (Claude uslubidagi SKILL.md + APIsiz shablonlar) va shablon natijalari
        self.skillpacks = SkillBook(db, settings.workspace_dir)
        self.video_jobs = VideoJobs(db, settings.workspace_dir)   # 2.10.0: videodan skill
        self.skillpacks_runs = SkillRuns(db, settings.workspace_dir)
        self.template_dialog = TemplateDialog(self)
        self.connectors = ConnectorBook(db, settings.workspace_dir)   # 2.10.0: MCP konnektorlar
        # kanal -> rol suhbatiga yuborish: sender(tashqi_id, matn) → yetkazildimi
        self.role_senders: dict[str, Callable[[str, str], Awaitable[bool]]] = {}
        # 3.9.1: kanal -> rol suhbatiga fayl: sender(tashqi_id, yo'l, izoh) → yetkazildimi (maketni mijozga yuborish)
        self.role_file_senders: dict[str, Callable[..., Awaitable[bool]]] = {}
        self.design_delivery = DesignDelivery(self)
        self._role_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.forms = anketa.FormStore(db)   # 3.6.0: onlayn anketa kalitlari va javoblari
        # 3.9.0: «Tabrikchi» — kontaktlar, bayramlar va tabriklar; Telegram ulanganda resolver beriladi
        self.greet = greetings.GreetBook(db)
        self.greeter = greetings.Greeter(self)
        self.greet_orders = greet_orders.GreetOrders(self)   # Telegram bot orqali buyurtma → telefon tabrigi
        self.greet_resolver: Callable[[str, str], Awaitable[tuple[int, str] | None]] | None = None
        self.paused = False   # panel: "0" tugmasi — AI vaqtincha to'xtaydi (xabarlar saqlanadi, keyin javob beriladi)
        self._build()

    def _build(self) -> None:
        """Sozlama o'zgarganda barcha modullarni yangi sozlama bilan qayta quradi."""
        from .admin import AdminAgent  # aylanma import'dan qochish
        self.skills = load_skills(self.settings.skills_dir)
        # Modelga boradigan nusxa: {address} -> joriy manzil, bo'sh joylar -> manzil (har reload_config'da yangilanadi)
        self.view = render_address(self.cfg)
        self.cfg_rev = config_revision(self.settings.config_dir)
        self.interviewer = Interviewer(self.view, self.db, self.llm, self.skills)
        self.interviewer.form_file = screening.form_path(self.cfg, self.settings.config_dir)
        self.interviewer.cfg_rev = self.cfg_rev
        self.interviewer.file_ok = self.can_send_file   # 2.11.0: kanal fayl yubora oladimi (Instagram, veb-chat — yo'q)
        self.interviewer.form_online = self.form_online
        self.interviewer.form_link = self.form_link
        if self.interviewer.form_file is None:
            noform = prompts.interviewer_system(self.view, self.skills, form_ready=False)
            if self.form_configured():
                # 3.6.0: onlayn anketa tanlangan — ochiq manzil bor paytda anketa bosqichi bor, yo'q paytda yo'q
                self.interviewer.system_noform = noform
            else:                         # anketa fayli ham, onlayn anketa ham yo'q — agent uni so'ramasin
                self.interviewer.system = noform
        self.evaluator = Evaluator(self.view, self.db, self.llm, self.skills, lang=self.settings.report_lang)
        self.sourcer = Sourcer(self.view, self.db, self.llm)
        self.intake = Intake(self.llm, self.skills)
        self.admin = AdminAgent(self)

    @classmethod
    def create(cls, settings: Settings | None = None) -> "Recruiter":
        settings = settings or load_settings()
        cfg = load_config(settings.config_dir, allow_empty=True)
        db = DB(settings.db_path)
        llm = LLM(settings.model, settings.fast_model, db, gemini_key=settings.gemini_api_key,
                  gemini_rpm=settings.gemini_rpm, key_loader=settings.refresh_gemini_key,
                  daily_budget=settings.daily_budget_usd, key_lookup=settings.provider_key,
                  base_urls=settings.base_urls, max_task_usd=settings.max_task_usd)
        return cls(settings, cfg, db, llm)

    def set_report_lang(self, lang: str) -> None:
        """Panel tili o'zgarganda hisobot/baholash tili darhol (qayta ishga tushirmasdan) yangilanadi."""
        if lang and lang != self.settings.report_lang:
            self.settings.report_lang = lang
            self._build()

    def live_calls_on(self) -> bool | None:
        try:
            from .settings import live_settings
            return bool(live_settings(self.settings.workspace).get("live_calls"))
        except Exception:  # noqa: BLE001
            return None

    def admin_prompt(self, chat: bool = False) -> str:
        """Rahbar agentining tizim matni — har chaqiruvda JORIY sozlamalardan (manzil render qilingan nusxa)."""
        return prompts.admin_system(self.view, self.settings.report_lang, chat=chat,
                                    form_ready=self.form_configured(), form_online=bool(self.form_online()),
                                    live_calls=self.live_calls_on(), identity=self.owner_identity())

    def main_role(self):
        """3.2.0: agentning asosiy roli — yagona yoqilgan rol yoki sozlamadagi asosiy rol."""
        enabled = list(self.roles.enabled().values())
        if len(enabled) == 1:
            return enabled[0]
        return self.roles.get(self.router.default_role(enabled))

    def owner_identity(self) -> str:
        """Rahbar bilan suhbatda agent o'zini kim deb biladi. HR bo'lsa — bo'sh (odatdagi HR matni)."""
        role = self.main_role()
        if role is None or role.hr:
            return ""
        name = self.cfg.company.name or "kompaniya"
        goal = " ".join((role.goal or "").split())[:600]
        return (f"Sen — «{name}» kompaniyasining AI-xodimisan, asosiy roling: «{role.title()}». "
                + (f"Vazifang: {goal} " if goal else "")
                + "Hozir rahbar (egang) bilan gaplashyapsan, mijoz bilan emas. O'zingni HR yoki rekruter deb "
                  "tanishtirma. Rahbarga rolingga oid ishlarda aniq, qisqa yordam ber; quyidagi nomzodlar bazasi "
                  "vositalari ham bor, lekin ularni faqat rahbar so'rasa ishlat."
                + (GREET_OWNER_RULE if role.slug == "tabrikchi" else ""))

    def routes_new(self) -> bool:
        """3.2.0: yangi suhbat rolga yo'naltiriladimi. Bir nechta rol yoqilgan bo'lsa yoki yagona rol HR
        bo'lmasa — ha (avval yagona rol HR bo'lmasa ham hammasi HR oqimiga tushardi)."""
        slugs = [r.slug for r in self.router.routable()]   # 3.9.0: Tabrikchi begonalarni qabul qilmaydi
        return len(slugs) > 1 or (len(slugs) == 1 and not self.is_hr_role(slugs[0]))

    def accepts_new(self) -> bool:
        """3.9.0: begona odamning birinchi xabarini kimdir oladimi. Faqat Tabrikchi yoqilgan agent begonalarga
        javob bermaydi (u faqat o'zi tabriklagan kontaktlar bilan gaplashadi)."""
        return bool(self.router.routable()) or not self.roles.enabled_slugs()

    def reload_config(self) -> None:
        self.cfg = load_config(self.settings.config_dir, allow_empty=True)
        self._build()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        for hook in self.reload_hooks:
            loop.create_task(hook())

    # ------------------------------------------------------------ rollar (2.8.0)
    async def route_new(self, channel: str, text: str) -> str:
        """Yangi suhbat uchun rol slug'i (HR yoki boshqa rol)."""
        slug, how = await self.router.route(channel, text)
        log.info("Yangi suhbat (%s) → %s [%s]", channel, slug, how)
        return slug

    def is_hr_role(self, slug: str) -> bool:
        role = self.roles.get(slug)
        return role is None or role.hr

    # 3.9.0: tezroq javob — kutish va «yozmoqda…» vaqti qisqartirildi (sozlamadagi qiymat yuqori chegara bo'lib qoladi)
    FAST_DEBOUNCE = 4.0          # nomzod ketma-ket yozsa shuncha kutib, bitta javob
    FAST_ROLE_DEBOUNCE = 2.0     # rol suhbatlari (savdo, buyurtma …)
    FAST_TYPING_MAX = 4.0

    def reply_delay(self, *, role: bool = False) -> float:
        d = float(self.cfg.company.reply_timing.debounce_seconds)
        return max(0.0, min(d, self.FAST_ROLE_DEBOUNCE if role else self.FAST_DEBOUNCE))

    def typing_delay(self, text: str) -> float:
        t = self.cfg.company.reply_timing
        top = min(float(t.typing_max_seconds), self.FAST_TYPING_MAX)
        return max(0.0, min(top, max(min(float(t.typing_min_seconds), 1.0), len(text or "") / 40)))

    async def role_process(self, chat_id: int) -> str | None:
        """Rol suhbatiga javob (bir suhbatga bir vaqtda bitta javob). Vakansiya shart emas — faqat HR uchun."""
        async with self._role_locks[chat_id]:
            return await self.role_agent.respond(chat_id)

    async def role_send_manual(self, chat_id: int, text: str) -> bool:
        """Rahbar paneldan rol suhbatiga o'zi yozadi. Telegram'dagidek: rahbar aralashdi — AI shu suhbatda to'xtaydi
        (ikki javob bir-biriga qarshi chiqmasin); paneldagi «AI'ni yoqish» tugmasi bilan qaytariladi."""
        chat = self.role_chats.get(chat_id)
        text = text.strip()
        if not chat or not text:
            return False
        if not await self.role_agent.send(chat, text):
            return False
        self.role_chats.add_message(chat_id, "manager", text)
        if not chat["ai_paused"]:
            self.role_chats.update(chat_id, ai_paused=True)
        return True

    # ------------------------------------------------------------ xabarnoma
    async def notify(self, text: str, files: list[Path] | None = None) -> None:
        log.info("XABARNOMA: %s", text.splitlines()[0] if text else "")
        for n in self.notifiers:
            try:
                await n(text, files or [])
            except Exception:  # noqa: BLE001
                log.exception("Xabarnoma yuborilmadi")

    async def notify_head_hr(self, text: str) -> bool:
        """Bosh HR'ga xabar (Sozlamalar → Saralash). Kontakt yo'q yoki yetkazilmasa — rahbar(lar)ga yuboriladi.
        → bosh HR'ning o'ziga yetkazildimi."""
        if interviews.head_hr_set(self.cfg) and self.head_hr_sender is not None:
            try:
                if await self.head_hr_sender(text):
                    return True
            except Exception:  # noqa: BLE001
                log.exception("Bosh HR'ga xabar yuborilmadi")
            await self.notify("⚠️ Bosh HR'ga xabar yetkazilmadi (kontaktni Sozlamalar → Saralash'da tekshiring). "
                              "Xabar matni:\n\n" + text)
            return False
        await self.notify(text)
        return False

    # --------------------------------------------------------- kiruvchi xabar
    def ingest(self, channel: str, external_id: str | int, text: str, *, kind: str = "text",
               username: str | None = None, full_name: str | None = None, ext_id: str | int | None = None,
               source: str | None = None, vacancy: str | None = None) -> dict:
        """Nomzod xabarini bazaga yozadi (javobni process() tayyorlaydi)."""
        cand = self.db.find_candidate(channel, external_id)
        if cand is None and username:
            cand = self.db.find_candidate(channel, f"@{username.lower()}")
            if cand:
                self.db.update_external_id(cand["id"], external_id)
        if cand is None:
            cand = self.db.create_candidate(channel, external_id, username=username, full_name=full_name,
                                            stage="new", source=source or "inbound")
            if vacancy and self.cfg.vacancy(vacancy):
                self.db.update_candidate(cand["id"], vacancy=vacancy)
        else:
            upd = {}
            if username and username != cand.get("username"):
                upd["username"] = username
            if full_name and not cand.get("full_name"):
                upd["full_name"] = full_name
            if upd:
                self.db.update_candidate(cand["id"], **upd)
        self.db.add_message(cand["id"], "candidate", text, kind=kind, ext_id=ext_id)
        if cand["stage"] in ("lead", "unresponsive"):
            self.db.set_stage(cand["id"], "screening", "nomzod javob yozdi")
        elif cand["stage"] == "declined":
            self.db.set_stage(cand["id"], "screening", "nomzod qayta yozdi")
            self.db.update_candidate(cand["id"], opted_out=False)
        return self.db.get_candidate(cand["id"])  # type: ignore[return-value]

    async def apply_ref(self, cand: dict, pid: int) -> dict:
        """2.6.3: nomzod e'lon havolasidagi kod (#P<id>) bilan yozdi — vakansiya shu kod bo'yicha aniq belgilanadi
        (yangi nomzod ham, avval boshqa vakansiya bo'yicha yozgan nomzod ham). Kod hech bir vakansiyaga mos kelmasa —
        vakansiya taxmin qilinmaydi: agent nomzoddan qaysi vakansiya qiziqtirishini so'raydi, rahbarga xabar beriladi."""
        cid = cand["id"]
        post = self.db.get_post(pid)
        slug = post["vacancy"] if post and self.cfg.vacancy(post["vacancy"]) else None
        prog = dict(cand.get("progress") or {})
        prog.pop("vacancy_guess", None)
        if slug is None:
            prog.update(vacancy_ask=f"#P{pid}", vacancy_confirmed=False)
            prog.pop("vacancy_ref", None)
            self.db.log(cid, "vacancy_ref", f"#P{pid}: kod hech bir vakansiyaga mos emas — vakansiya so'raladi")
            cand = self.db.update_candidate(cid, progress=prog)
            key = f"ref_unknown_{pid}"
            if not self.db.kv_get(key):
                self.db.kv_set(key, "1")
                why = (f"e'lon #{pid} \"{post['vacancy']}\" vakansiyasiga bog'langan, bu vakansiya esa sozlamalarda yo'q"
                       if post else f"#{pid} raqamli e'lon bazada yo'q")
                await self.notify(f"⚠️ Nomzod e'lon havolasi (#P{pid}) orqali yozdi, lekin {why}. Agent nomzoddan "
                                  "qaysi vakansiya qiziqtirishini so'raydi. E'lon qaysi vakansiyaga tegishli ekanini Panel → Tasdiqlash → E'lonlar'da, vakansiyani esa Vakansiyalar bo'limida tekshiring.")
            return cand
        prog.pop("vacancy_ask", None)
        prog.update(vacancy_ref=slug, vacancy_confirmed=True)
        upd: dict = {}
        if cand.get("source") in (None, "", "inbound"):
            chats = [c for c, r in (post.get("result") or {}).items() if r == "ok"] or post["chats"]
            upd["source"] = f"post:{chats[0] if chats else post['id']}"
        old = cand.get("vacancy")
        if old != slug:
            if cand["stage"] in ("interview", "hired"):
                prog.pop("vacancy_ref", None)
                self.db.log(cid, "vacancy_ref", f"#P{pid} ({slug}) — nomzod {old} bo'yicha {cand['stage']} "
                                                "bosqichida, vakansiya o'zgartirilmadi")
                return self.db.update_candidate(cid, progress=prog, **upd)
            upd["vacancy"] = slug
            prog["test_asked"], prog["test_answers"] = [], {}
            if old:
                prog["agent_turns"] = 0
            self.db.log(cid, "vacancy", f"{old} → {slug} (e'lon #P{pid})")
            if cand["stage"] in EVALUATED:
                self.db.set_stage(cid, "screening", f"yangi e'lon (#P{pid}) orqali boshqa vakansiyaga yozdi")
        return self.db.update_candidate(cid, progress=prog, **upd)

    @property
    def paused(self) -> bool:
        """2.6.5: umumiy pauza (paneldagi tugma). Pauzada agent o'zi hech narsa qilmaydi: nomzodlarga javob, eslatma,
        qo'ng'iroq, e'lon kanallari va AI (matn, ovozni matnga o'girish, ovoz yaratish) to'xtaydi. Xabarlar saqlanadi
        va pauza tugagach javob beriladi. Rahbarning AI'siz buyruqlari (/holat, tugmalar) ishlayveradi."""
        return self._paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self._paused = bool(value)
        try:
            self.db.ai_paused = self._paused   # LLM va media shu bayroqni tekshiradi (llm_errors.owner_paused)
        except AttributeError:
            pass

    def should_reply(self, cand: dict) -> bool:
        return (self.has_config() and not self.paused and not cand["ai_paused"]
                and cand["stage"] not in ("not_candidate", "hired") and not screening.ignored(self.cfg, cand))

    def ignored(self, cand: dict | None) -> bool:
        """Mos bo'lmagan nomzod (Sozlamalar → Saralash): xabari o'qilmaydi, fayllari ochilmaydi, javob yo'q."""
        return cand is not None and screening.ignored(self.cfg, cand)

    def file_mode(self, cand: dict | None) -> str:
        """Nomzod fayli bilan nima qilinadi: "skip" — ochilmaydi; "store" — faqat saqlanadi (anketa: AI'ga
        yuborilmaydi); "digest" — AI o'qiydi (rezyume, test natijasi skrinshoti)."""
        if cand is None:
            return "digest"
        if self.ignored(cand):
            return "skip"
        prog = cand.get("progress") or {}
        if prog.get("form") == "sent" and (prog.get("form_manual") or self.interviewer.plan(cand).phase == "form"):
            return "store"
        return "digest"

    def has_unanswered(self, cid: int, cand: dict | None = None) -> bool:
        """Nomzodning oxirgi xabari javobsizmi. AI javobsiz qoldirishni tanlagan xabar (handled_msg) — javobsiz
        hisoblanmaydi: aks holda fon vazifasi uni har daqiqada qayta AI'ga yuborib, kreditni behuda sarflaydi."""
        last = self.db.last_message(cid)
        if not (last and last["role"] == "candidate"):
            return False
        cand = cand if cand is not None else self.db.get_candidate(cid)
        handled = (cand or {}).get("progress") or {}
        return int(handled.get("handled_msg") or 0) != int(last["id"])

    def wants_voice(self, cand: dict) -> bool:
        """Ovozli javob kerakmi: kompaniya sozlamasi (mirror — nomzod ovoz yuborgan bo'lsa; always; never)."""
        mode = self.cfg.company.voice.replies
        if mode == "never" or cand["channel"] not in self.voice_channels:
            return False
        if not screening.voice_allowed(self.cfg, cand):
            return False        # API tejash: dastlabki saralash faqat matnda
        if mode == "always":
            return True
        last = self.db.last_message(cand["id"])
        return bool(last and last["role"] == "candidate" and last.get("kind") == "voice")

    # --------------------------------------------------------------- javob
    async def process(self, cid: int, *, voice: bool | None = None) -> str | None:
        """Nomzodning javobsiz xabarlariga javob beradi. Yuborilgan matnni qaytaradi.
        voice — ovozli javob (None: kompaniya sozlamasiga ko'ra; simulyatorning ovozli rejimi True beradi)."""
        if self.llm.blocked():   # AI limiti tugagan yoki kalit yo'q — xabar saqlangan, keyin javob beriladi
            return None
        async with self._locks[cid]:
            cand = self.db.get_candidate(cid)
            if not cand or not self.should_reply(cand) or not self.has_unanswered(cid):
                return None
            if voice is None:
                voice = self.wants_voice(cand)
            answering = self.db.last_message(cid)
            pend = (cand.get("progress") or {}).get("pending_reply")
            if pend and answering and int(pend.get("msg") or 0) == int(answering["id"]) and pend.get("text"):
                # 2.5.0: javob tayyor bo'lgan, lekin yuborilmay qolgan (tarmoq) — AI'ni qayta chaqirmay, o'shani yuboramiz
                await self._deliver_pending(cand, pend["text"], bool(pend.get("voice")))
                if pend.get("attach"):
                    await self.send_file(cand, Path(pend["attach"]))
                if pend.get("finished"):
                    await self.evaluate_and_notify(cid)
                return pend["text"]
            try:
                result = await self.interviewer.respond(cand, voice=voice)
            except AIPausedError:
                return None      # 2.6.5: shu orada pauza bosildi — xabar javobsiz qoladi, pauzadan keyin javob beriladi
            except LLMQuotaError as e:
                await self.quota_notice(e)
                return None
            except LLMError as e:
                await self._on_failure(cand, e)
                return None
            prog = dict(self.db.get_candidate(cid)["progress"])  # type: ignore[index]
            changed = bool(prog.get("fails"))
            prog["fails"] = 0
            if not result.reply and answering:
                prog["handled_msg"] = int(answering["id"])   # AI javob bermaslikni tanladi — qayta so'ralmaydi
                changed = True
            if result.reply and answering:
                prog["pending_reply"] = {"msg": int(answering["id"]), "text": result.reply, "voice": bool(voice),
                                         "finished": bool(result.finished),
                                         "attach": str(result.attach) if result.attach is not None else None}
                changed = True
            if changed:
                self.db.update_candidate(cid, progress=prog)
            if result.reply:
                await self._deliver_pending(cand, result.reply, voice)
            await self.check_duplicate(cid)
            if result.attach is not None:
                await self.send_file(cand, result.attach)
            if result.alert in ("interview_confirmed", "interview_reschedule"):
                c2 = self.db.get_candidate(cid) or cand
                iv = (c2.get("progress") or {}).get("interview") or {}
                await self.notify_head_hr(interviews.answer_message(self.cfg, c2, iv))
            if result.alert == "offtopic":
                await self.notify(f"⚠️ {reports.display_name(cand)} (#{cid}) suhbatda qayta-qayta vakansiyaga aloqasiz "
                                  "mavzularga o'tmoqda (jiddiy ogohlantirilgan). Rad etish kerak bo'lsa: panel → "
                                  "nomzod kartochkasi → Rad etish.")
            if result.status == "not_candidate":
                last = self.db.last_message(cid)
                await self.notify(f"📨 Nomzod bo'lmagan xabar ({reports.display_name(cand)}, #{cid}) — AI javob bermadi:\n"
                                  f"{(last or {}).get('text', '')[:500]}")
            elif result.status == "needs_human":
                c2 = self.db.get_candidate(cid)
                await self.notify(f"🔔 HR aralashuvi kerak: {reports.display_name(cand)} (#{cid})\n"
                                  f"Sabab: {(c2 or {}).get('needs_human')}\n"
                                  f"AI bu chatda to'xtatildi. Qayta yoqish: /ai_on {cid}")
        if result.finished:
            await self.evaluate_and_notify(cid)
        return result.reply or None

    async def check_duplicate(self, cid: int) -> dict | None:
        """2.5.0: shu telefon raqamli nomzod bazada avvaldan bormi (boshqa akkaunt yoki kanal). Topilsa — bir marta
        belgilanadi, kartochkaga izoh yoziladi va rahbarga xabar beriladi. AI chaqirilmaydi."""
        cand = self.db.get_candidate(cid)
        if not cand:
            return None
        phone = (cand.get("phone") or "").strip()
        prog = dict(cand.get("progress") or {})
        if len(re.sub(r"\D", "", phone)) < 9 or prog.get("duplicate_of"):
            return None
        others = self.db.find_by_phone(phone, exclude=cid)
        if not others:
            return None
        first = min(others, key=lambda c: c["id"])
        prog["duplicate_of"] = int(first["id"])
        self.db.update_candidate(cid, progress=prog)
        self.db.log(cid, "duplicate", f"telefon {phone} — #{first['id']} bilan bir xil")
        self.db.add_message(cid, "note", f"[Takror] Shu telefon raqami #{first['id']} "
                                         f"({reports.display_name(first)}) nomzodida ham bor.", kind="note")
        await self.notify(f"👥 Takroriy nomzod: {reports.display_name(cand)} (#{cid}) — telefon {phone} "
                          f"#{first['id']} ({reports.display_name(first)}, bosqich: {first['stage']}) bilan bir xil.")
        return first

    async def _deliver_pending(self, cand: dict, text: str, voice: bool) -> None:
        """Javobni yuboradi va «yuborilmagan javob» belgisini olib tashlaydi. Yuborishda xato bo'lsa belgi qoladi:
        keyingi urinishda (fon vazifasi) AI qayta chaqirilmaydi — tayyor javob yuboriladi."""
        await self.deliver(cand, text, voice=voice)
        c = self.db.get_candidate(cand["id"])
        prog = dict((c or {}).get("progress") or {})
        if prog.pop("pending_reply", None) is not None:
            self.db.update_candidate(cand["id"], progress=prog)

    async def quota_notice(self, err: LLMQuotaError) -> None:
        """AI to'xtab qolganda (limit yoki kalit muammosi) rahbarga kuniga bir martadan ko'p bo'lmagan xabar."""
        from datetime import date
        setup = isinstance(err, LLMSetupError)
        key = "setup_notice_day" if setup else "quota_notice_day"
        today = date.today().isoformat()
        if self.db.kv_get(key) == today:
            return
        self.db.kv_set(key, today)
        self.db.log(None, "ai_setup" if setup else "ai_quota", str(err))
        then = "muammo tuzatilgach" if setup else "limit tiklangach"
        await self.notify(f"⏸ {err}\nNomzodlarning xabarlari saqlanmoqda — {then} agent ularga o'zi javob beradi.")

    async def _on_failure(self, cand: dict, err: Exception) -> None:
        log.error("Nomzod #%s: AI javob bera olmadi: %s", cand["id"], err)
        prog = dict(cand.get("progress") or {})
        prog["fails"] = int(prog.get("fails", 0)) + 1
        self.db.update_candidate(cand["id"], progress=prog)
        self.db.log(cand["id"], "ai_error", str(err)[:500])
        if prog["fails"] >= MAX_FAILS:
            self.db.update_candidate(cand["id"], ai_paused=True, needs_human=f"AI xatosi: {err}"[:300])
            await self.notify(f"⚠️ {reports.display_name(cand)} (#{cand['id']}) bilan suhbatda AI {MAX_FAILS} marta "
                              f"xato berdi va to'xtatildi: {err}")

    async def deliver(self, cand: dict, text: str, *, role: str = "agent", kind: str = "text",
                      voice: bool = False) -> bool:
        """voice=True — kanal ovozli xabar yuboradi (ovoz yaratilmasa — matn). Bazaga matn yoziladi.
        → ovoz bilan ketdimi (voice=False bo'lsa doim False)."""
        sender = self.senders.get(cand["channel"])
        ext_id = None
        if sender is not None:
            if voice:
                ext_id, voice = await sender(cand, text, voice=True)
            else:
                ext_id = await sender(cand, text)
        self.db.add_message(cand["id"], role, text, kind="voice" if voice and kind == "text" else kind, ext_id=ext_id)
        return bool(voice)

    # --------------------------------------------------------- 3.6.0: onlayn anketa
    def form_configured(self) -> bool:
        """Anketa bosqichi umuman sozlanganmi: fayl yuklangan yoki onlayn anketa tanlangan."""
        s = self.cfg.company.screening
        return self.interviewer.form_file is not None or (s.form_enabled and s.form_mode == "online")

    def form_online(self) -> str:
        """Onlayn anketa hozir ishlaydimi → ochiq manzil (bo'lmasa ""). Tunnel o'chiq bo'lsa — fayl usuli."""
        s = self.cfg.company.screening
        if not (s.form_enabled and s.form_mode == "online"):
            return ""
        from .channels.tunnel import TUNNEL
        return TUNNEL.public_base() or ""

    def form_link(self, cid: int, prog: dict | None = None) -> str:
        """Nomzodning shaxsiy anketa havolasi. prog berilsa — kalit shu lug'atga yoziladi (chaqiruvchi saqlaydi)."""
        base = self.form_online()
        if not base:
            return ""
        return f"{base}/f/{self.settings.workspace}/{self.forms.token(cid, prog)}"

    async def anketa_submitted(self, cid: int) -> dict | None:
        """Nomzod onlayn anketani yubordi: Word hujjat, baho, profil, HR'ga xabar va agentning keyingi qadami."""
        cand = self.db.get_candidate(cid)
        d = self.forms.get(cid)
        if not cand or not d.get("submitted_at"):
            return None
        s = self.cfg.company.screening
        off = s.form_sections_off
        answers, meta, lang = d.get("answers") or {}, d.get("meta") or {}, d.get("lang") or "uz"
        v = self.cfg.vacancy(cand.get("vacancy"))
        ev = anketa.evaluate(answers, meta, v, off)
        d["eval"] = ev
        path = None
        try:
            data = anketa.build_docx(answers, company=self.cfg.company.name, lang=lang, off=off,
                                     signed_name=d.get("signed_name", ""), submitted_at=d.get("submitted_at", ""),
                                     vacancy=v.title if v else "")
            folder = self.settings.files_dir / str(cid)
            folder.mkdir(parents=True, exist_ok=True)
            name = f"anketa-{cid}.docx"
            path = folder / name
            path.write_bytes(data)
            if not d.get("file_id"):
                d["file_id"] = self.db.add_file(cid, "document", name, str(path.relative_to(self.settings.files_dir)),
                                                len(data))
        except Exception as e:  # noqa: BLE001 — hujjat chiqmasa ham javoblar va baho saqlanadi
            log.error("Anketa hujjati tuzilmadi #%s: %s", cid, e)
            path = None
        self.forms.set(cid, d)
        ts = now_iso()
        prof = dict(cand.get("profile") or {})
        for k, val in anketa.profile_facts(answers).items():
            prof[k] = {"value": val, "evidence": "onlayn anketa", "at": ts}
        prog = dict(cand.get("progress") or {})
        first = prog.get("form") != "received"
        prog.update(form="received", form_mode="online", anketa_score=ev["score"])
        discipline.complete(prog, "form")
        upd: dict = {"profile": prof, "progress": prog}
        if answers.get("full_name") and not cand.get("full_name"):
            upd["full_name"] = answers["full_name"][:120]
        if answers.get("phone") and not cand.get("phone"):
            from .textutil import normalize_phone
            upd["phone"] = normalize_phone(answers["phone"], self.cfg.company.phone_country_code) or answers["phone"]
        self.db.update_candidate(cid, **upd)
        self.db.log(cid, "form_received", f"onlayn anketa, ball {ev['score']}/100")
        if not first:
            return ev
        self.db.add_message(cid, "candidate", "[Nomzod onlayn anketani to'ldirib yubordi]", kind="form")
        await self.notify(f"📝 {reports.display_name(cand)} (#{cid}) onlayn anketani to'ldirdi.\n\n"
                          + anketa.summary_text(ev) + "\n\nBaho faqat ishga aloqador javoblardan (AI'siz) hisoblandi; "
                          "yakuniy qarorni siz qilasiz.", files=[path] if path else None)
        try:
            await self.process(cid)   # agent minnatdorchilik bildirib, keyingi bosqichga o'tadi
        except Exception as e:  # noqa: BLE001
            log.warning("Anketadan keyingi javob #%s: %s", cid, e)
        return ev

    async def send_form(self, cid: int) -> str:
        """Rahbar buyrug'i bilan anketani nomzodga yuborish (avtomatik bosqichni kutmasdan).
        → "sent" | "no_file" | "no_candidate" | "failed"."""
        cand = self.db.get_candidate(cid)
        if not cand:
            return "no_candidate"
        if self.interviewer.online_ok(cand["channel"]):   # 3.6.0: onlayn havola
            prog = dict(cand.get("progress") or {})
            link = self.form_link(cid, prog)
            prog.update(form="sent", form_mode="online", form_sent_at=now_iso(), form_turns=0, form_manual=True)
            discipline.open_item(prog, "form", self.cfg)
            self.db.update_candidate(cid, progress=prog)
            msg = self.cfg.company.screening.form_message.strip()
            lang = cand.get("language") or "uz"
            await self.deliver(cand, (msg + "\n\n" if msg else "") + anketa.link_line(lang, link))
            return "sent"
        path = self.interviewer.form_file
        if path is None:
            return "no_file"
        if not self.can_send_file(cand["channel"]):
            return "no_file_channel"      # 2.11.0: bu kanal orqali fayl yuborib bo'lmaydi — yozuv soxta "yuborildi" bo'lmasin
        prog = dict(cand.get("progress") or {})
        prog.update(form="sent", form_sent_at=now_iso(), form_turns=0, form_manual=True)
        discipline.open_item(prog, "form", self.cfg)   # 2.6.0: muddat (standart, nomzod keyin aniqlashtiradi)
        self.db.update_candidate(cid, progress=prog)
        msg = self.cfg.company.screening.form_message.strip()
        if msg:
            await self.deliver(cand, msg)
        return "sent" if await self.send_file(cand, path) else "failed"

    async def send_file(self, cand: dict, path: Path, caption: str = "") -> bool:
        """Nomzodga fayl (anketa). Kanal fayl yubora olmasa — faqat bazaga yoziladi (simulyator)."""
        sender = self.file_senders.get(cand["channel"])
        ext_id = None
        if not self.can_send_file(cand["channel"]):
            # 2.11.0: kanal fayl yubora olmaydi — "yuborildi" deb yozmaymiz, qayta urinish halqasi ham bo'lmasin
            self._form_unsent(cand, "kanal fayl yubora olmaydi")
            return False
        if sender is None and cand["channel"] != "simulator":
            log.warning("Fayl yuborilmadi #%s: %s kanali ulanmagan", cand["id"], cand["channel"])
            prog = dict((self.db.get_candidate(cand["id"]) or {}).get("progress") or {})
            prog.pop("form", None)            # kanal qayta ulanganda yuboriladi
            self.db.update_candidate(cand["id"], progress=prog)
            return False
        try:
            if sender is not None:
                ext_id = await sender(cand, path, caption)
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", "")
            if code in ("not_supported", "file_too_large"):
                self._form_unsent(cand, str(e) or code)
                return False
            log.exception("Fayl yuborilmadi #%s: %s", cand["id"], path)
            prog = dict((self.db.get_candidate(cand["id"]) or {}).get("progress") or {})
            prog.pop("form", None)            # keyingi navbatda qayta urinamiz
            self.db.update_candidate(cand["id"], progress=prog)
            return False
        self.db.add_message(cand["id"], "agent", f"[Fayl yuborildi: {path.name}]", kind="file", ext_id=ext_id)
        self.db.log(cand["id"], "form_sent", path.name)
        return True

    @staticmethod
    def can_send_file(channel: str) -> bool:
        """Shu turdagi kanal nomzodga fayl (anketa) yubora oladimi (ulanganligidan qat'i nazar).
        Instagram Direct, veb-chat va YouTube izohlari hujjat qabul qilmaydi."""
        return channel in FILE_CHANNELS

    def _form_unsent(self, cand: dict, why: str) -> None:
        """Anketa bu kanal orqali yetib bormaydi: "o'tkazib yuborildi" deb belgilanadi (har navbatda qayta urinmaydi)."""
        log.warning("Anketa yuborilmadi #%s (%s): %s", cand["id"], cand["channel"], why)
        prog = dict((self.db.get_candidate(cand["id"]) or {}).get("progress") or {})
        prog["form"] = "skipped"
        prog["form_unsent"] = why[:200]
        prog.pop("form_manual", None)
        self.db.update_candidate(cand["id"], progress=prog)
        self.db.log(cand["id"], "form_unsent", why[:200])

    # ------------------------------------------------------------ baholash
    def _set_eval_pending(self, cid: int, pending: bool) -> None:
        cand = self.db.get_candidate(cid)
        if not cand:
            return
        prog = dict(cand.get("progress") or {})
        if pending:  # har bir muvaffaqiyatsiz urinish sanaladi — cheksiz qayta urinish bo'lmasin
            prog["eval_pending"] = True
            prog["eval_attempts"] = int(prog.get("eval_attempts", 0)) + 1
        elif prog.get("eval_pending") or prog.get("eval_attempts"):
            prog.pop("eval_pending", None)
            prog.pop("eval_attempts", None)
        else:
            return
        self.db.update_candidate(cid, progress=prog)

    async def evaluate_and_notify(self, cid: int) -> dict | None:
        try:
            res = await self.evaluator.evaluate(cid)
        except LLMError as e:
            log.error("Baholash xatosi #%s: %s", cid, e)
            self.db.log(cid, "eval_error", str(e)[:500])
            self._set_eval_pending(cid, True)   # fon vazifasi keyinroq qayta uriniladi
            if isinstance(e, LLMQuotaError):
                await self.quota_notice(e)
            return None
        self._set_eval_pending(cid, False)
        if res["verdict"] == "shortlisted":
            cand = self.db.get_candidate(cid)
            ev = self.db.latest_evaluation(cid)
            v = self.cfg.vacancy(res["vacancy"])
            card = reports.candidate_card(self.cfg, cand, ev)  # type: ignore[arg-type]
            await self.notify(f"✅ Yangi mos nomzod — {v.title if v else res['vacancy']}\n\n" + card
                              + f"\n\nOflayn suhbatga taklif: /suhbat {cid} ertaga 15:00")
            prog = dict((cand or {}).get("progress") or {})
            if interviews.head_hr_set(self.cfg) and not prog.get("head_hr_sent"):
                prog["head_hr_sent"] = now_iso()   # bir marta (qayta baholashda takrorlanmaydi)
                self.db.update_candidate(cid, progress=prog)
                await self.notify_head_hr(interviews.shortlist_message(self.cfg, cand, ev, card))  # type: ignore[arg-type]
        return res

    # --------------------------------------------------------- HR amallari
    async def invite_to_interview(self, cid: int, when: str, extra: str = "", *, by: str = "") -> str:
        cand = self.db.get_candidate(cid)
        if not cand:
            return f"Nomzod #{cid} topilmadi"
        # 2.6.0: vaqt aniq bo'lsa — saqlanadi va 1 kun oldin ikkala tomonga eslatma rejalashtiriladi
        prog = dict(cand.get("progress") or {})
        try:
            at = interviews.parse(self.cfg, when)
        except ValueError:
            prog.pop("interview", None)
            log.info("Suhbat vaqti aniq emas (%r) — eslatma rejalashtirilmadi #%s", when, cid)
        else:
            when = interviews.set_interview(self.cfg, prog, at, by=by)["label"]
        self.db.update_candidate(cid, interview_at=when, progress=prog)
        self.db.set_stage(cid, "interview", when)
        cand = self.db.get_candidate(cid)
        i = self.view.company.interview
        step = (f"HR mutaxassisi nomzodni yuzma-yuz suhbatga taklif qildi: {when}. Joy: {i.place or 'HR aytadi'}. "
                f"O'zi bilan olib kelsin: {i.what_to_bring or '—'}. {extra} Nomzodga shu haqda qisqa, iliq xabar yoz "
                "va vaqt to'g'ri kelishini tasdiqlashni so'ra. status=continue.")
        try:
            text = (await self.interviewer.respond(cand, next_step=step)).reply  # type: ignore[arg-type]
        except LLMError:
            text = ""
        if not text:
            text = (f"Assalomu alaykum! Sizni {when} da yuzma-yuz suhbatga taklif qilamiz. Manzil: {i.place}. "
                    f"O'zingiz bilan: {i.what_to_bring}. Vaqt to'g'ri keladimi?")
        await self.deliver(cand, text)  # type: ignore[arg-type]
        return text

    async def send_rejection(self, cid: int) -> str | None:
        """Rad etilgan nomzodga muloyim javob (company.notify_rejected yoki rahbar buyrug'i bilan)."""
        cand = self.db.get_candidate(cid)
        if not cand or cand["opted_out"] or (cand.get("progress") or {}).get("rejection_sent"):
            return None
        # Bayroq oldindan: xato bo'lsa ham qayta-qayta urinib nomzodga ikki marta yozmaslik va API sarflamaslik uchun
        prog = dict(cand.get("progress") or {})
        prog["rejection_sent"] = True
        cand = self.db.update_candidate(cid, progress=prog)
        res = await self.interviewer.respond(cand, next_step=REJECTION_STEP)
        if res.reply:
            await self.deliver(cand, res.reply, kind="rejection")
        self.db.log(cid, "rejection_sent", "")
        return res.reply

    async def send_from_hr(self, cid: int, text: str, *, voice: bool = False) -> bool:
        """HR nomidan xabar. voice=True — ovozli xabar (matni ostida). → ovoz bilan ketdimi."""
        cand = self.db.get_candidate(cid)
        if not cand:
            return False
        return await self.deliver(cand, text, role="hr", voice=voice)

    async def generate_vacancy_post(self, slug: str) -> str:
        from . import prompts
        v = self.view.vacancy(slug)
        if v is None:
            raise LLMError(f"'{slug}' vakansiyasi topilmadi")
        return await self.llm.text(system=prompts.vacancy_post_system(self.view),
                                   messages=[{"role": "user", "content": prompts.vacancy_card(self.view, v)}],
                                   purpose="vacancy_post", effort="low", max_tokens=3000)

    # ------------------------------------------------------- sozlash ustasi
    def has_config(self) -> bool:
        return bool(self.cfg.vacancies)

    async def propose_config(self, key: str, instruction: str, files: list[tuple[str, Path]] | None = None) -> Proposal:
        """Rahbar ko'rsatmasidan sozlama taklifini tayyorlaydi (saqlamaydi)."""
        # Hali vakansiyasi yo'q kompaniya — "yangi" sifatida (model kompaniya bo'limini to'liq tuzishi uchun)
        base = self.pending[key].config if key in self.pending else (self.cfg if self.has_config() else None)
        docs = self.pending[key].docs if key in self.pending else configio.knowledge_docs(self.settings.config_dir)
        prop = await self.intake.propose(instruction, base, docs, files, company_name=self.cfg.company.name)
        if key in self.pending:  # aniqlashtirish: oldingi o'zgarishlar ham saqlanadi
            prop.changes = list(dict.fromkeys(self.pending[key].changes + prop.changes))
        self.pending[key] = prop
        return prop

    def load_pack(self, key: str, text: str) -> Proposal:
        """Sozlama paketi (YAML) → saqlangan sozlama ustidan taklif (saqlamaydi; oldingi taklif o'rniga)."""
        from . import pack
        base = self.cfg if self.has_config() else None
        prop = pack.build(base, configio.knowledge_docs(self.settings.config_dir), pack.parse(text),
                          fallback_name=self.cfg.company.name)
        self.pending[key] = prop
        return prop

    def apply_config(self, key: str) -> str:
        prop = self.pending.pop(key, None)
        if prop is None:
            raise ValueError("Tasdiq kutayotgan sozlama taklifi yo'q")
        configio.write_config(self.settings.config_dir, self.settings.history_dir, prop.config, prop.docs,
                              label="sozlash")
        self.reload_config()
        self.db.log(None, "config_applied", "; ".join(prop.changes)[:500])
        return f"Saqlandi: {'; '.join(prop.changes) or 'o`zgarishlar'}. Agent yangi sozlama bilan ishlayapti."

    def set_owner_voice(self, mode: str) -> None:
        """Rahbar "bundan keyin ovozli yubor" desa — sozlama saqlanadi (panel → Ovoz bo'limida ham ko'rinadi)."""
        if mode not in ("mirror", "always", "never") or self.cfg.company.voice.owner == mode:
            return
        cfg = self.cfg.model_copy(deep=True)
        cfg.company.voice.owner = mode  # type: ignore[assignment]
        configio.write_config(self.settings.config_dir, self.settings.history_dir, cfg,
                              configio.knowledge_docs(self.settings.config_dir), label="rahbarga ovoz")
        self.reload_config()

    def discard_config(self, key: str) -> None:
        self.pending.pop(key, None)
