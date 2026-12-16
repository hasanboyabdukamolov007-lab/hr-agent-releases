"""AI qatlami — faqat Google Gemini (REST API, recruiter/gemini.py).

Ichki xabar formati: {"role": "user"|"assistant", "content": str | [bloklar]}; bloklar: text / image / document
(base64). gemini.py ularni Gemini formatiga o'giradi. Limit tugasa — agent vaqtincha to'xtab turadi."""
from __future__ import annotations

import logging
import time
from typing import Awaitable, Callable, TypeVar

from pydantic import BaseModel

from .budget import Budget, seconds_to_reset
from .db import DB
from .gemini import GeminiBackend
from .llm_errors import AIPausedError, LLMError, LLMQuotaError, LLMSetupError, owner_paused  # noqa: F401 — boshqa modullar shu yerdan import qiladi
from .pricing import PRICES, cost  # noqa: F401 — narxlar recruiter/pricing.py da

log = logging.getLogger("recruiter.llm")
T = TypeVar("T", bound=BaseModel)


def is_gemini(model: str) -> bool:
    return model.startswith("gemini")


def estimate_cost(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0, *,
                  audio_in: int = 0, audio_out: int = 0, purpose: str = "", day: str | None = None) -> float:
    """Taxminiy narx (USD) — pullik tarif narxlari bilan (recruiter/pricing.py). Noma'lum model — 0."""
    return cost(model, inp, out, cache_read, audio_in=audio_in, audio_out=audio_out, purpose=purpose, day=day)


class LLM:
    def __init__(self, model: str, fast_model: str, db: DB | None = None, *,
                 gemini_key: str | None = None, gemini_rpm: int = 8,
                 key_loader: Callable[[], str | None] | None = None, daily_budget: float = 0.0):
        for m in (model, fast_model):
            if not is_gemini(m):
                raise LLMError(f"'{m}' — qo'llab-quvvatlanmaydi. Agent faqat Gemini modellari bilan ishlaydi "
                               "(masalan, RECRUITER_MODEL=gemini-flash-latest).")
        self.model = model
        self.fast_model = fast_model
        self.db = db
        self.gemini = GeminiBackend(gemini_key, rpm=gemini_rpm, record=self._record, key_loader=key_loader)
        self.blocked_until = 0.0     # limit tugaganda (monotonic vaqt)
        self.block_reason = ""       # panelda ko'rsatish uchun: nega AI to'xtab turibdi
        self.provider = "gemini"
        self.budget = Budget(db, daily_budget)   # kunlik xarajat chegarasi (0 — yo'q)

    # ------------------------------------------------------------------ holat
    def blocked(self) -> bool:
        return time.monotonic() < self.blocked_until

    def status(self) -> dict:
        """Panel uchun: AI ishlayaptimi, yo'q bo'lsa — sababi va turi (setup — sozlash, quota — limit)."""
        if self.blocked():
            kind = "setup" if self.block_reason.startswith("setup:") else "quota"
            return {"ok": False, "kind": kind, "reason": self.block_reason.split(":", 1)[1]}
        if not self.gemini.has_key():
            from .settings import missing_key_message
            return {"ok": False, "kind": "setup", "reason": missing_key_message()}
        return {"ok": True, "kind": "", "reason": ""}

    def _record(self, model: str, purpose: str, inp: int, out: int, cache_read: int, *,
                audio_in: int = 0, audio_out: int = 0) -> None:
        if self.db:
            try:
                self.db.add_usage(model, purpose, inp, out, cache_read, 0, audio_in=audio_in, audio_out=audio_out)
            except Exception:  # noqa: BLE001 — hisob yozilmasa ham ish to'xtamasin
                log.exception("usage yozilmadi")
        self.budget.add(estimate_cost(model, inp, out, cache_read, audio_in=audio_in, audio_out=audio_out,
                                      purpose=purpose))

    def over_budget(self) -> bool:
        """Kunlik chegara to'ldimi (to'lgan bo'lsa AI ertangi kungacha to'xtatiladi)."""
        if not self.budget.exceeded():
            return False
        if not self.blocked():
            self.blocked_until = time.monotonic() + seconds_to_reset()
            self.block_reason = "quota:" + self.budget.message()
            log.warning("AI to'xtatildi: kunlik chegara ($%.2f) to'ldi", self.budget.limit)
        return True

    async def _guard(self, coro):
        if owner_paused(self.db):    # 2.6.5: panelda AI pauzada — hech qanday so'rov yuborilmaydi
            coro.close()
            raise AIPausedError()
        try:
            if self.over_budget():
                coro.close()          # so'rov yuborilmaydi
                raise LLMQuotaError(self.budget.message(), retry_after=seconds_to_reset(), daily=True)
            return await coro
        except LLMQuotaError as e:
            self.blocked_until = time.monotonic() + e.retry_after
            self.block_reason = ("setup:" if isinstance(e, LLMSetupError) else "quota:") + str(e)
            log.warning("AI to'xtab turibdi: %s — %.0f daqiqadan keyin qayta uriniladi", e, e.retry_after / 60)
            raise

    @staticmethod
    def add_system_note(messages: list[dict], text: str, model: str | None = None) -> list[dict]:
        """Operator (tizim) holatini oxirgi nomzod xabariga teg bilan qo'shadi (Gemini'da suhbat o'rtasida
        alohida tizim roli yo'q). Oxirgi xabar 'user' bo'lishi shart."""
        msgs = list(messages)
        last = dict(msgs[-1])
        content = last["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
        blocks.append({"type": "text", "text": f"<tizim_holati>\n{text}\n</tizim_holati>"})
        last["content"] = blocks
        msgs[-1] = last
        return msgs

    # --------------------------------------------------------------- so'rovlar
    def _route(self, fast: bool, effort: str) -> tuple[str, str | None]:
        """(model, zaxira). Shoshilinch so'rov (effort != high) asosiy model band bo'lsa tezkor modelga o'tadi —
        nomzod bir daqiqa kutib qolmasin. Baholash va sozlash (high) sifat uchun asosiy modelni kutadi."""
        if fast:   # tezkor model band bo'lsa — asosiy model (shoshilinch so'rovda)
            return self.fast_model, (self.model if effort != "high" else None)
        return self.model, (self.fast_model if effort != "high" else None)

    async def parse(self, *, system: str, messages: list[dict], schema: type[T], purpose: str,
                    effort: str = "medium", max_tokens: int = 8000, fast: bool = False,
                    hedge: float | None = None) -> T:
        """hedge — asosiy model shuncha soniyada javob bermasa tezkor modelga o'tish (ovozli suhbatda qisqaroq)."""
        model, fallback = self._route(fast, effort)
        return await self._guard(self.gemini.parse(model=model, system=system, messages=messages, schema=schema,
                                                   purpose=purpose, max_tokens=max_tokens, effort=effort,
                                                   fallback=fallback, hedge=hedge))

    async def parse_long(self, *, system: str, messages: list[dict], schema: type[T], purpose: str,
                         effort: str = "high", max_tokens: int = 64000) -> T:
        return await self._guard(self.gemini.parse(model=self.model, system=system, messages=messages, schema=schema,
                                                   purpose=purpose, max_tokens=max_tokens, effort=effort))

    async def text(self, *, system: str, messages: list[dict], purpose: str,
                   effort: str = "low", max_tokens: int = 4000, fast: bool = False) -> str:
        model, fallback = self._route(fast, effort)
        return await self._guard(self.gemini.text(model=model, system=system, messages=messages, purpose=purpose,
                                                  max_tokens=max_tokens, effort=effort, fallback=fallback))

    async def run_tools(self, *, system: str, messages: list[dict], tools: list[dict],
                        handler: Callable[[str, dict], Awaitable[str]], purpose: str,
                        effort: str = "medium", max_iterations: int = 10) -> str:
        return await self._guard(self.gemini.run_tools(model=self.model, system=system, messages=messages,
                                                       tools=tools, handler=handler, purpose=purpose,
                                                       max_iterations=max_iterations, effort=effort))
