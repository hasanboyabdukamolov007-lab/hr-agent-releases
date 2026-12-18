"""Bitta jarayonda bir nechta agent: har panel foydalanuvchisining o'z agenti (workspace) bor —
o'z Telegram akkaunti, o'z bazasi, o'z vakansiyalari. Panel sozlamani o'zgartirsa agent qayta ishga tushadi."""
from __future__ import annotations

import asyncio
import logging
import time

from .core import Recruiter
from .scheduler import Scheduler
from .settings import load_settings

log = logging.getLogger("recruiter.runtime")


class Agent:
    hub = None                          # 2.11.0: kanallar markazi

    def __init__(self, workspace: str):
        self.workspace = workspace
        self.rec = Recruiter.create(load_settings(workspace))
        self.rec.paused = bool(self.rec.settings.extra.get("ai_paused"))
        self.telegram = None
        self.tg_state = "off"           # off | connecting | on | error
        self.tg_error = ""
        self.tg_me: dict = {}
        self._tasks: list[asyncio.Task] = []
        self._stopping = False

    # ------------------------------------------------------------------ hayot sikli
    async def start(self) -> None:
        if self.rec.settings.telegram_enabled:
            await self._start_telegram()
        await self._start_channels()
        sched = Scheduler(self.rec, self.telegram, hub=self.hub)
        self._tasks.append(asyncio.create_task(sched.run(), name=f"sched:{self.workspace}"))

    async def _start_channels(self) -> None:
        """2.11.0: yoqilgan kanallar. Bittasi ulanmasa ham qolganlari va Telegram ishlayveradi."""
        from .channels.hub import ChannelHub
        try:
            if self.hub is None:
                self.hub = ChannelHub(self.rec)
            await self.hub.start()
        except Exception:  # noqa: BLE001
            log.exception("[%s] Kanallar ishga tushmadi", self.workspace)

    async def _start_telegram(self) -> None:
        from .telegram_agent import TelegramAgent
        self.tg_state = "connecting"
        try:
            tg = TelegramAgent(self.rec)
            await asyncio.wait_for(tg.start(), timeout=60)
        except Exception as e:  # noqa: BLE001
            self.tg_state, self.tg_error = "error", str(e)[:300]
            log.error("[%s] Telegram ulanmadi: %s", self.workspace, e)
            return
        self.telegram = tg
        me = tg.me
        self.tg_me = {"id": me.id, "name": " ".join(x for x in (me.first_name, me.last_name) if x),
                      "username": me.username or ""}
        self.tg_state, self.tg_error = "on", ""
        self._tasks.append(asyncio.create_task(self._run_tg(tg), name=f"tg:{self.workspace}"))

    async def _run_tg(self, tg) -> None:
        try:
            await tg.run()
        except Exception as e:  # noqa: BLE001
            self.tg_state, self.tg_error = "error", str(e)[:300]
            log.exception("[%s] Telegram uzildi", self.workspace)
            return
        if not self._stopping:   # run() o'z-o'zidan tugadi → aloqa uzilgan, nazoratchi qayta ulaydi
            self.tg_state, self.tg_error = "error", "disconnected"
            log.warning("[%s] Telegram aloqasi uzildi", self.workspace)

    async def stop(self) -> None:
        # Telegram birinchi: tg vazifasini bekor qilish Telethonni uzadi (run_until_disconnected), faol jonli
        # qo'ng'iroq esa undan OLDIN yopilishi kerak — TelegramAgent.stop() shuni bajaradi.
        self._stopping = True
        if self.telegram is not None:
            try:
                await self.telegram.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.hub is not None:
            try:
                await self.hub.stop()
            except Exception:  # noqa: BLE001
                pass
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks.clear()
        try:
            self.rec.db.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def status(self) -> dict:
        s = self.rec.settings
        from .upkeep import scheduler_state
        try:
            sched = scheduler_state(self.rec.db)
        except Exception:  # noqa: BLE001
            sched = {"ok": None, "last": None}
        # 3.0: "ai" — tanlangan model(lar) provayderining kaliti bor (Gemini bo'lishi shart emas)
        ai = self.rec.llm.status().get("kind") != "setup"
        return {"ai": ai, "ai_blocked": self.rec.llm.blocked(), "paused": self.rec.paused,
                "scheduler_ok": sched["ok"], "scheduler_last": sched["last"],
                "telegram": self.tg_state, "telegram_error": self.tg_error, "telegram_me": self.tg_me,
                "model": s.model, "chat_model": s.fast_model,
                "channels": self.hub.active_kinds() if self.hub is not None else []}


RECONNECT_MINUTES = (1, 2, 5, 10, 15, 30)   # Telegram qayta ulanish oralig'i (oxirgisi takrorlanadi)
WATCH_EVERY = 30                            # soniya


class Runtime:
    """Agentlarni kerak bo'lganda yaratadi (panel so'rovi) va kerak bo'lsa qayta ishga tushiradi."""

    def __init__(self, autostart: bool = True):
        self.agents: dict[str, Agent] = {}
        self.autostart = autostart
        self._lock = asyncio.Lock()
        self._reconnect: dict[str, list] = {}   # workspace → [urinish, keyingi_vaqt]
        self._watch: asyncio.Task | None = None
        self._closing = False

    async def get(self, workspace: str) -> Agent:
        a = self.agents.get(workspace)
        if a is not None:
            return a
        async with self._lock:
            a = self.agents.get(workspace)
            if a is None:
                a = Agent(workspace)
                self.agents[workspace] = a
                if self.autostart:
                    await a.start()
        return a

    async def restart(self, workspace: str) -> Agent:
        async with self._lock:
            old = self.agents.pop(workspace, None)
            if old is not None:
                await old.stop()
        return await self.get(workspace)

    async def drop(self, workspace: str) -> None:
        """3.2.0: agentni to'xtatib, ro'yxatdan chiqaradi (agent o'chirilganda)."""
        async with self._lock:
            old = self.agents.pop(workspace, None)
            self._reconnect.pop(workspace, None)
        if old is not None:
            await old.stop()

    def call_active(self) -> bool:
        """Biror agentda jonli Telegram qo'ng'iroq davom etyaptimi."""
        for a in list(self.agents.values()):
            calls = getattr(a.telegram, "calls", None)
            if calls is not None and calls.busy:
                return True
        return False

    # ------------------------------------------------------------------ 24/7: Telegram nazoratchisi
    async def watchdog_once(self, now: float | None = None) -> list[str]:
        """Telegrami xatoda turgan agentlarni kutish oralig'i bilan qayta ishga tushiradi. Qayta ulanganlarini qaytaradi."""
        now = time.monotonic() if now is None else now
        done: list[str] = []
        for ws, a in list(self.agents.items()):
            if self._closing:
                break
            if a.tg_state != "error" or not a.rec.settings.telegram_enabled:
                if a.tg_state == "on":
                    self._reconnect.pop(ws, None)
                continue
            if self.call_active():      # jonli qo'ng'iroqni uzmaymiz
                break
            st = self._reconnect.setdefault(ws, [0, None])
            if st[1] is None:
                st[1] = now + 60 * RECONNECT_MINUTES[min(st[0], len(RECONNECT_MINUTES) - 1)]
                log.warning("[%s] Telegram xatoda (%s) — %s daqiqadan keyin qayta ulanamiz", ws, a.tg_error,
                            RECONNECT_MINUTES[min(st[0], len(RECONNECT_MINUTES) - 1)])
                continue
            if now < st[1]:
                continue
            st[0] += 1
            st[1] = None
            log.info("[%s] Telegramga qayta ulanish (%s-urinish)", ws, st[0])
            try:
                await self.restart(ws)
            except Exception:  # noqa: BLE001
                log.exception("[%s] Agentni qayta ishga tushirib bo'lmadi", ws)
            done.append(ws)
        return done

    def start_watchdog(self) -> None:
        if self._watch is not None and not self._watch.done():
            return

        async def loop() -> None:
            while not self._closing:
                await asyncio.sleep(WATCH_EVERY)
                try:
                    await self.watchdog_once()
                except Exception:  # noqa: BLE001
                    log.exception("Telegram nazoratchisi xatosi")
        self._watch = asyncio.create_task(loop(), name="tg-watchdog")

    async def stop_all(self) -> None:
        self._closing = True
        if self._watch is not None:
            self._watch.cancel()
            try:
                await self._watch
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._watch = None
        for a in list(self.agents.values()):
            await a.stop()
        self.agents.clear()
