"""Bitta jarayonda bir nechta agent: har panel foydalanuvchisining o'z agenti (workspace) bor —
o'z Telegram akkaunti, o'z bazasi, o'z vakansiyalari. Panel sozlamani o'zgartirsa agent qayta ishga tushadi."""
from __future__ import annotations

import asyncio
import logging

from .core import Recruiter
from .scheduler import Scheduler
from .settings import load_settings

log = logging.getLogger("recruiter.runtime")


class Agent:
    def __init__(self, workspace: str):
        self.workspace = workspace
        self.rec = Recruiter.create(load_settings(workspace))
        self.rec.paused = bool(self.rec.settings.extra.get("ai_paused"))
        self.telegram = None
        self.tg_state = "off"           # off | connecting | on | error
        self.tg_error = ""
        self.tg_me: dict = {}
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ hayot sikli
    async def start(self) -> None:
        if self.rec.settings.telegram_enabled:
            await self._start_telegram()
        sched = Scheduler(self.rec, self.telegram)
        self._tasks.append(asyncio.create_task(sched.run(), name=f"sched:{self.workspace}"))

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

    async def stop(self) -> None:
        # Telegram birinchi: tg vazifasini bekor qilish Telethonni uzadi (run_until_disconnected), faol jonli
        # qo'ng'iroq esa undan OLDIN yopilishi kerak — TelegramAgent.stop() shuni bajaradi.
        if self.telegram is not None:
            try:
                await self.telegram.stop()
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
        return {"ai": bool(s.gemini_api_key), "ai_blocked": self.rec.llm.blocked(), "paused": self.rec.paused,
                "telegram": self.tg_state, "telegram_error": self.tg_error, "telegram_me": self.tg_me,
                "model": s.model, "chat_model": s.fast_model}


class Runtime:
    """Agentlarni kerak bo'lganda yaratadi (panel so'rovi) va kerak bo'lsa qayta ishga tushiradi."""

    def __init__(self, autostart: bool = True):
        self.agents: dict[str, Agent] = {}
        self.autostart = autostart
        self._lock = asyncio.Lock()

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

    def call_active(self) -> bool:
        """Biror agentda jonli Telegram qo'ng'iroq davom etyaptimi."""
        for a in list(self.agents.values()):
            calls = getattr(a.telegram, "calls", None)
            if calls is not None and calls.busy:
                return True
        return False

    async def stop_all(self) -> None:
        for a in list(self.agents.values()):
            await a.stop()
        self.agents.clear()
