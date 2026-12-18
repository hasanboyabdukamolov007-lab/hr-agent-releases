"""Fon vazifalari: javobsiz qolgan xabarlar, eslatmalar, kunlik hisobot, outreach."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from . import (adplace, claude_bridge, cleanup, discipline, hiring, interviews, planner, reports, screening,
               upkeep)
from .db import parse_iso
from .stages import IN_PROGRESS
from .textutil import local_now, within_hours

if TYPE_CHECKING:
    from .core import Recruiter
    from .telegram_agent import TelegramAgent

log = logging.getLogger("recruiter.scheduler")
RECOVER_AFTER = timedelta(minutes=3)
RECOVER_EVERY = timedelta(minutes=30)   # bitta nomzodga fon javobi urinishlari orasidagi eng kam vaqt


class Scheduler:
    hub = None                                           # 2.11.0: kanallar markazi (bo'lmasa — faqat Telegram)

    def __init__(self, rec: "Recruiter", telegram: "TelegramAgent | None" = None, interval: float = 60,
                 hub=None):
        self.rec = rec
        self.telegram = telegram
        self.hub = hub                                   # 2.11.0: boshqa kanallar (WhatsApp, Instagram, bot …)
        self.interval = interval
        self._role_recover_at: dict[int, datetime] = {}   # 2.8.0: rol suhbati → oxirgi fon urinishi
        self._phone_task: asyncio.Task | None = None       # 2.12.0: telefon (ElevenLabs) fon ishi

    def _phone(self) -> None:
        """Telefon ishini fonda boshlaydi: tarmoq sekin bo'lsa ham boshqa rejalashtirilgan ishlar kutib qolmaydi."""
        if self._phone_task is not None and not self._phone_task.done():
            return
        from . import phone

        async def run() -> None:
            try:
                await phone.service(self.rec).tick()
            except Exception:  # noqa: BLE001
                log.exception("Telefon fon ishida xato")

        self._phone_task = asyncio.create_task(run())

    async def run(self) -> None:
        try:
            if n := planner.recover(self.rec):
                log.info("Yarim qolgan %s ta reja qadami qayta navbatga qo'yildi", n)
        except Exception:  # noqa: BLE001
            log.exception("Rejalarni tiklashda xato")
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Scheduler xatosi")
            await asyncio.sleep(self.interval)

    async def tick(self) -> None:
        await self._upkeep()
        await self._claude_answers()        # 3.1.0: AI'siz — pauzada ham Claude javoblari rahbarga yetadi
        self._phone()                       # 2.12.0: pauzani o'zi tekshiradi (raqamni agentdan uzadi)
        if self.rec.paused:   # 2.6.5: umumiy pauza — agent o'zi hech kimga yozmaydi va AI ishlatmaydi
            await self._daily_report()          # rahbarga AI'siz kunlik hisobot qoladi
            return
        await self._interview_reminders()   # 2.6.0: AI'siz — limit tugagan bo'lsa ham ishlaydi
        greeter = getattr(self.rec, "greeter", None)
        if greeter is not None:             # 3.9.0: tabriklar — AI bo'lmasa shablon bilan
            await greeter.tick()
        await self._deadlines()
        if self.rec.llm.blocked():          # AI limiti tugagan — faqat AI'siz hisobotlar
            await self._daily_report()
            return
        await self._retry_evaluations()
        link = self.telegram.apply_link if self.telegram is not None else None
        try:
            await hiring.tick(self.rec, link)
        except Exception:  # noqa: BLE001
            log.exception("Topshiriqlar tekshiruvi xatosi")
        try:
            await planner.tick(self.rec, link)          # rahbar topshiriqlari: rejaning navbatdagi qadami
        except Exception:  # noqa: BLE001
            log.exception("Rejalar bajarilishida xato")
        if self.telegram is not None or self.hub is not None:
            await self._recover_unanswered()
            await self._recover_role_chats()
            c = self.rec.cfg.company
            if within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end):
                await self._followups()
        if self.telegram is not None:
            c = self.rec.cfg.company
            if within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end):
                await self._rejections()
                if getattr(self.telegram, "calls", None) is not None:   # jonli qo'ng'iroqlar yoqilgan bo'lsa
                    try:
                        await screening.reminder_calls(self.rec)  # mos nomzod uzoq javob bermasa — eslatma qo'ng'iroq
                    except Exception:  # noqa: BLE001
                        log.exception("Eslatma qo'ng'iroqlari xatosi")
                await self.telegram.outreach_step()
                try:
                    await adplace.tick(self.rec, self.telegram)   # 2.6.0: e'lon kanallari (AI'siz qidiruv va xabar)
                except Exception:  # noqa: BLE001
                    log.exception("E'lon kanallari vazifasi xatosi")
                try:
                    await cleanup.propose(self.rec)      # yoqilgan bo'lsa: kuniga bir marta ro'yxat, rahbar tasdiqlaydi
                except Exception:  # noqa: BLE001
                    log.exception("Chat tozalash ro'yxati tayyorlanmadi")
        await self._daily_report()

    async def _upkeep(self) -> None:
        """2.5.0: yurak urishi (panel fon vazifasi to'xtab qolganini biladi) va kunlik zaxira nusxa. AI'siz."""
        try:
            upkeep.heartbeat(self.rec.db)
            data_dir = getattr(self.rec.settings, "data_dir", None)
            if data_dir is not None:
                await asyncio.to_thread(upkeep.daily_backup, self.rec.db, data_dir)
        except Exception:  # noqa: BLE001 — xizmat ishi asosiy ishni to'xtatmasin
            log.exception("Xizmat ishlari (yurak urishi / zaxira nusxa) bajarilmadi")

    async def _claude_answers(self) -> None:
        """3.1.0: Claude (MCP orqali) javob bergan topshiriqlar — panel suhbatiga yoki Telegram'ga."""
        try:
            n = await claude_bridge.tick(self.rec)
            if n:
                log.info("Claude javoblari rahbarga yetkazildi: %s", n)
        except Exception:  # noqa: BLE001
            log.exception("Claude javoblarini yetkazishda xato")

    async def _interview_reminders(self) -> None:
        """2.6.0: oflayn suhbatdan 1 kun oldin nomzodga va bosh HR'ga eslatma (shablon, AI'siz)."""
        try:
            n = await interviews.send_reminders(self.rec)
            if n:
                log.info("Suhbat eslatmalari yuborildi: %s", n)
        except Exception:  # noqa: BLE001
            log.exception("Suhbat eslatmalari xatosi")

    async def _deadlines(self, now: datetime | None = None) -> None:
        """2.6.0: kelishilgan muddat o'tgan (anketa/testlar kelmagan) nomzodlar — "va'daga xilof" belgisi (bir marta)
        va ish vaqtida nomzodga muloyim eslatma (shablon, AI'siz). Faqat muddati kelganlar SQL'da tanlanadi."""
        if not discipline.enabled(self.rec.cfg):
            return
        n = now or datetime.now(timezone.utc)
        c = self.rec.cfg.company
        if not within_hours(c.utc_offset_hours, c.working_hours.start, c.working_hours.end, now=n):
            return                         # tunda nomzodga yozilmaydi — ish vaqti boshlanganda belgilanadi
        try:
            due = self.rec.db.candidates_json_due("$.dl_next", n - discipline.GRACE)
        except Exception:  # noqa: BLE001
            log.exception("Muddatlarni o'qib bo'lmadi")
            return
        for cand in due:
            prog = dict(cand.get("progress") or {})
            items = discipline.overdue(prog, n)
            if not items:
                discipline._refresh_next(prog)
                self.rec.db.update_candidate(cand["id"], progress=prog)
                continue
            dues = {i: (prog.get("deadlines") or {}).get(i, {}).get("due", "") for i in items}
            for item in items:
                discipline.mark_missed(prog, item, n)
            self.rec.db.update_candidate(cand["id"], progress=prog)   # oldin yozamiz: ikki marta yuborilmasin
            for item in items:
                self.rec.db.log(cand["id"], "deadline_missed", item)
                if (cand.get("opted_out") or cand.get("ai_paused") or cand.get("stage") not in IN_PROGRESS
                        or not self._reachable(cand)):
                    continue
                try:
                    await self.rec.deliver(cand, discipline.missed_text(self.rec.cfg, item, dues[item],
                                                                        cand.get("language")), kind="followup")
                except Exception:  # noqa: BLE001
                    log.exception("Muddat eslatmasi yuborilmadi #%s", cand["id"])

    async def _retry_evaluations(self) -> None:
        """Xato yoki limit sababli chala qolgan baholashlarni qayta urinish (har biriga ko'pi bilan 5 marta)."""
        for c in self.rec.db.candidates_eval_pending():      # 2.5.0: faqat chala qolganlar (SQL'da saralanadi)
            prog = c.get("progress") or {}
            if prog.get("eval_pending") and int(prog.get("eval_attempts", 0)) < 5 and c.get("vacancy"):
                log.info("Baholash qayta urinilmoqda: nomzod #%s", c["id"])
                await self.rec.evaluate_and_notify(c["id"])
                if self.rec.llm.blocked():
                    return

    async def _rejections(self) -> None:
        """Rad etilganlarga muloyim javob — kompaniya sozlamasida notify_rejected yoqilgan bo'lsa."""
        c = self.rec.cfg.company
        if not c.notify_rejected:
            return
        now = datetime.now(timezone.utc)
        for cand in self.rec.db.list_candidates(channel="telegram", stages=["rejected"], limit=500, order="updated"):
            if cand["ai_paused"] or cand["opted_out"] or (cand.get("progress") or {}).get("rejection_sent"):
                continue
            ev = self.rec.db.latest_evaluation(cand["id"])
            done = parse_iso(ev["created_at"]) if ev else None
            if not done or now - done < timedelta(hours=c.reject_after_hours):
                continue
            try:
                await self.rec.send_rejection(cand["id"])
            except Exception:  # noqa: BLE001
                log.exception("Rad javobi yuborilmadi #%s", cand["id"])

    async def _recover_unanswered(self) -> None:
        """Dastur qayta ishga tushganda yoki xato bo'lganda javobsiz qolgan nomzodlarga javob berish.
        Bitta nomzodga RECOVER_EVERY dan tez-tez qayta urinilmaydi (javob yetkazilmasa ham AI har daqiqada
        qayta chaqirilmasin)."""
        now = datetime.now(timezone.utc)
        # 2.5.0: butun baza emas — faqat oxirgi xabari nomzodniki bo'lishi mumkin bo'lganlar
        for channel, busy in self._channels(role=False):
            for c in self.rec.db.candidates_maybe_unanswered(channel):
                if await self._recover_one(c, busy, now):
                    return

    def _channels(self, *, role: bool) -> list[tuple[str, Any]]:
        """2.11.0: javob berish mumkin bo'lgan kanallar va «hozir javob yozilyaptimi» tekshiruvi."""
        out: list[tuple[str, Any]] = []
        name = "is_role_busy" if role else "is_busy"
        if self.telegram is not None:
            out.append(("telegram", lambda i, t=self.telegram: getattr(t, name)(i)))
        if self.hub is not None:
            for kind in self.hub.active_kinds():
                out.append((kind, lambda i, h=self.hub: getattr(h, name)(i)))
        return out

    def _reachable(self, c: dict) -> bool:
        """2.11.0: o'zimiz boshlaydigan xabar (eslatma, muddat) kanal oynasi ochiq bo'lsagina yuboriladi —
        WhatsApp/Instagram 24 soatdan keyin yozishga ruxsat bermaydi."""
        from .channels.hub import CHAT_KINDS
        ch = c.get("channel") or ""
        if ch not in CHAT_KINDS:
            return True
        return self.hub is not None and self.hub.can_reply(ch, c.get("external_id") or "")

    async def _recover_one(self, c: dict, busy, now: datetime) -> bool:
        """Bitta nomzod. True — AI limiti tugadi, to'xtash kerak."""
        prog = c.get("progress") or {}
        if not self.rec.should_reply(c) or prog.get("fails", 0) >= 3 or prog.get("channel_hold"):
            return False
        last = parse_iso(c.get("last_candidate_at"))
        if not last or now - last < RECOVER_AFTER or busy(c["id"]):
            return False
        tried = parse_iso(prog.get("recover_at"))
        if tried and now - tried < RECOVER_EVERY:
            return False
        if not self.rec.has_unanswered(c["id"], c):
            return False
        log.info("Javobsiz xabar: nomzod #%s", c["id"])
        self.rec.db.update_candidate(c["id"], progress={**prog, "recover_at": now.isoformat(timespec="seconds")})
        try:
            await self.rec.process(c["id"])
        except Exception:  # noqa: BLE001 — bitta nomzod xatosi boshqalarini to'xtatmasin
            log.exception("Javobsiz xabarga javob berilmadi: nomzod #%s", c["id"])
        return self.rec.llm.blocked()

    async def _recover_role_chats(self) -> None:
        """2.8.0: rol suhbatlarida (savdo, kotib …) javobsiz qolgan xabarlar — pauza tugagach yoki xatodan keyin."""
        if self.rec.paused or self.rec.llm.blocked():
            return
        now = datetime.now(timezone.utc)
        for channel, busy in self._channels(role=True):
            for chat in self.rec.role_chats.maybe_unanswered(channel):
                last = parse_iso(chat.get("last_in_at"))
                if not last or now - last < RECOVER_AFTER or busy(chat["id"]):
                    continue
                tried = self._role_recover_at.get(chat["id"])
                if tried and now - tried < RECOVER_EVERY:
                    continue
                self._role_recover_at[chat["id"]] = now
                try:
                    await self.rec.role_process(chat["id"])
                except Exception:  # noqa: BLE001
                    log.exception("Rol suhbati #%s: javobsiz xabarga javob berilmadi", chat["id"])
                if self.rec.llm.blocked():
                    return

    async def _followups(self) -> None:
        f = self.rec.cfg.company.followup
        now = datetime.now(timezone.utc)
        # 2.5.0: faqat eslatma vaqti kelganlar (SQL'da saralanadi, har daqiqada butun baza o'qilmaydi)
        idle_h = min(f.after_hours, f.unresponsive_after_hours)
        for c in self.rec.db.candidates_idle(IN_PROGRESS, now - timedelta(hours=idle_h)):
            if c["ai_paused"] or c["opted_out"] or not self._reachable(c):
                continue
            last_msg = self.rec.db.last_message(c["id"])
            if not last_msg or last_msg["role"] not in ("agent", "hr"):
                continue
            last_agent = parse_iso(c.get("last_agent_at"))
            if not last_agent:
                continue
            idle = now - last_agent
            if c["followups"] < f.max_count and idle >= timedelta(hours=f.after_hours):
                # Hisoblagichni oldin oshiramiz: xato bo'lsa ham nomzodga qayta-qayta yozib yubormaslik uchun
                self.rec.db.update_candidate(c["id"], followups=c["followups"] + 1)
                try:
                    res = await self.rec.interviewer.followup(c)
                    if res.reply:
                        await self.rec.deliver(c, res.reply, kind="followup")
                except Exception:  # noqa: BLE001
                    log.exception("Eslatma yuborilmadi #%s", c["id"])
            elif c["followups"] >= f.max_count and idle >= timedelta(hours=f.unresponsive_after_hours):
                self.rec.db.set_stage(c["id"], "unresponsive", f"{f.unresponsive_after_hours:g} soat javob yo'q")

    async def _daily_report(self) -> None:
        at = (self.rec.cfg.sources.daily_report_time or "").strip()
        if not at or not self.rec.notifiers:
            return
        now = local_now(self.rec.cfg.company.utc_offset_hours)
        try:
            hh, mm = (int(x) for x in at.split(":"))
        except ValueError:
            log.error("sources.yaml: daily_report_time noto'g'ri ('%s'), HH:MM bo'lishi kerak", at)
            return
        today = now.strftime("%Y-%m-%d")
        if (now.hour, now.minute) < (hh, mm) or self.rec.db.kv_get("last_daily_report") == today:
            return
        self.rec.db.kv_set("last_daily_report", today)
        text = reports.pipeline_text(self.rec.cfg, self.rec.db)
        try:
            extra = reports.metrics_text(self.rec.db, 7)
        except Exception:  # noqa: BLE001
            log.warning("Samaradorlik ko'rsatkichlari hisoblanmadi", exc_info=True)
            extra = ""
        if extra:
            text += "\n\n" + extra
        for v in self.rec.cfg.open_vacancies():
            if reports.ranked(self.rec.db, v.slug, ("shortlisted",)):
                text += "\n\n" + reports.shortlist_text(self.rec.cfg, self.rec.db, v.slug, 3)
        xlsx = reports.export_xlsx(self.rec.cfg, self.rec.db, self.rec.settings.reports_dir)
        await self.rec.notify(text, [xlsx])
