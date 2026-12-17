"""AI qatlami (3.0): istalgan provayder — mijozning o'z API kaliti bilan.

Model nomi: "gemini-..." (eski sozlamalar), "provayder:model" (masalan, "openai:gpt-6-luna") yoki "auto" — kaliti
bor provayderlar ichidan vazifaga yetadigan eng arzon model (recruiter/providers/select.py).

Ichki xabar formati: {"role": "user"|"assistant", "content": str | [bloklar]}; bloklar: text / image / document
(base64). Har bir backend (recruiter/gemini.py, recruiter/providers/*) ularni o'z formatiga o'giradi.

Umumiy himoya (`_guard`) hamma provayderga bir xil: panelda AI pauzada bo'lsa so'rov yuborilmaydi, kunlik chegara
to'lsa ertangi kungacha to'xtaydi, limit yoki kalit xatosida agent kutib turadi. Vazifa narxi chegarasi
(`max_task_usd`) — bitta so'rov yoki bitta vositali ish shundan qimmatga tushmasin."""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
import logging
import os
import time
from typing import Awaitable, Callable, Iterator, TypeVar

from pydantic import BaseModel

from . import providers as prov
from .billing.limits import MonthlyQuota, seconds_to_month_end
from .budget import Budget, seconds_to_reset
from .db import DB
from .gemini import GeminiBackend
from .llm_errors import (AIPausedError, LLMError, LLMQuotaError, LLMSetupError, SchemaError,  # noqa: F401
                         owner_paused)   # boshqa modullar shu yerdan import qiladi
from .pricing import PRICES, cost  # noqa: F401 — narxlar recruiter/pricing.py da
from .providers import select
from .providers.common import needs_from

log = logging.getLogger("recruiter.llm")
T = TypeVar("T", bound=BaseModel)

# run_tools davomida shu vazifaga ketgan pul (vositali ish bir necha so'rovdan iborat)
_task_spent: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar("task_spent", default=None)


@contextmanager
def spend_meter() -> Iterator[list[float]]:
    """Shu blok ichidagi AI so'rovlari narxini hisoblaydi (taxminiy, $): `with spend_meter() as spent: ...; spent[0]`."""
    token = _task_spent.set([0.0])
    try:
        yield _task_spent.get()  # type: ignore[misc]
    finally:
        _task_spent.reset(token)

CAP_REACHED_NOTE = ("Vazifa narxi chegarasiga yetildi. Boshqa vosita chaqirmang — shu paytgacha bilganlaringiz "
                    "asosida ishni yakunlang va natijani qisqa yozing.")


def is_gemini(model: str) -> bool:
    return model.startswith("gemini")


def valid_model(model: str) -> bool:
    """"auto", "gemini-...", yoki katalogdagi provayder prefiksi bilan "provayder:model"."""
    m = (model or "").strip()
    if m == prov.AUTO:
        return True
    pid, name = prov.split_model(m)
    return bool(name) and (pid != "gemini" or is_gemini(name))


def estimate_cost(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0, *,
                  audio_in: int = 0, audio_out: int = 0, purpose: str = "", day: str | None = None) -> float:
    """Taxminiy narx (USD) — pullik tarif narxlari bilan (recruiter/pricing.py). Noma'lum model — 0."""
    return cost(model, inp, out, cache_read, audio_in=audio_in, audio_out=audio_out, purpose=purpose, day=day)


def env_key(provider_id: str) -> str | None:
    """Kalit muhit o'zgaruvchisidan (masalan, OPENAI_API_KEY). Panel sozlamasi bo'lmaganda ishlatiladi."""
    return os.environ.get(prov.PROVIDERS[provider_id].env) or None


class LLM:
    def __init__(self, model: str, fast_model: str, db: DB | None = None, *,
                 gemini_key: str | None = None, gemini_rpm: int = 8,
                 key_loader: Callable[[], str | None] | None = None, daily_budget: float = 0.0,
                 key_lookup: Callable[[str], str | None] | None = None,
                 base_urls: dict[str, str] | None = None, max_task_usd: float = 0.0):
        """key_lookup(provayder) — Gemini'dan boshqa provayderlar kaliti (panel sozlamasi yoki muhit o'zgaruvchisi);
        base_urls — "custom" (o'z serveringiz) kabi provayderlar manzili; max_task_usd — bitta vazifa chegarasi."""
        for m in (model, fast_model):
            if not valid_model(m):
                raise LLMError(f"'{m}' — noma'lum model. Masalan: auto, gemini-3.8-flash, openai:gpt-6-luna, "
                               "anthropic:claude-haiku-5-5 (Sozlamalar → AI).")
        self.model = model.strip()
        self.fast_model = fast_model.strip()
        self.db = db
        self.gemini = GeminiBackend(gemini_key, rpm=gemini_rpm, record=self._record, key_loader=key_loader)
        self.key_lookup = key_lookup or env_key
        self.base_urls = dict(base_urls or {})
        self.max_task_usd = max(0.0, float(max_task_usd or 0))
        self._backends: dict[str, object] = {}
        self.blocked_until = 0.0     # limit tugaganda (monotonic vaqt)
        self.block_reason = ""       # panelda ko'rsatish uchun: nega AI to'xtab turibdi
        self.budget = Budget(db, daily_budget)   # kunlik xarajat chegarasi (0 — yo'q)
        self.quota = MonthlyQuota(db)            # 2.14.0: tarifdagi oylik AI so'rovlari (litsenziya bo'lmasa — cheksiz)

    # -------------------------------------------------------------- provayderlar
    @property
    def provider(self) -> str:
        """Asosiy model provayderi ("auto" — hozir tanlanadigani; kalit bo'lmasa "auto")."""
        if self.model == prov.AUTO:
            m = select.cheapest(self.available(), "main")
            return m.provider if m else prov.AUTO
        return prov.split_model(self.model)[0]

    def backend(self, provider_id: str):
        if provider_id == "gemini":
            return self.gemini           # testlar va eski kod shu atributni almashtiradi
        if provider_id not in self._backends:
            def loader(pid: str = provider_id) -> str | None:
                return self.key_lookup(pid)
            p = prov.PROVIDERS[provider_id]
            self._backends[provider_id] = prov.make_backend(
                provider_id, loader(), record=self._record, key_loader=loader,
                base_url=self.base_urls.get(provider_id) or p.base_url or None)
        return self._backends[provider_id]

    def has_key(self, provider_id: str) -> bool:
        try:
            return bool(self.backend(provider_id).has_key())
        except Exception:  # noqa: BLE001 — bitta provayder sozlamasi buzilsa ham qolganlari ishlasin
            log.warning("%s kaliti tekshirilmadi", provider_id, exc_info=True)
            return False

    def available(self) -> list[str]:
        """Kaliti kiritilgan provayderlar."""
        return [pid for pid in prov.PROVIDERS if self.has_key(pid)]

    def reset_backends(self) -> None:
        """Kalit yoki manzil o'zgarganda (panel) — keyingi so'rovda qaytadan yaratiladi."""
        self._backends.clear()

    # ------------------------------------------------------------------ holat
    def blocked(self) -> bool:
        return time.monotonic() < self.blocked_until

    def status(self) -> dict:
        """Panel uchun: AI ishlayaptimi, yo'q bo'lsa — sababi va turi (setup — sozlash, quota — limit)."""
        if self.blocked():
            kind = "setup" if self.block_reason.startswith("setup:") else "quota"
            return {"ok": False, "kind": kind, "reason": self.block_reason.split(":", 1)[1]}
        for m in dict.fromkeys((self.model, self.fast_model)):
            if m == prov.AUTO:
                if not self.available():
                    return {"ok": False, "kind": "setup", "reason": "Hech bir AI provayder kaliti kiritilmagan — "
                            "Sozlamalar → AI provayderlar bo'limida kamida bittasini kiriting."}
                continue
            pid = prov.split_model(m)[0]
            if not self.has_key(pid):
                if pid == "gemini":
                    from .settings import missing_key_message
                    return {"ok": False, "kind": "setup", "reason": missing_key_message()}
                return {"ok": False, "kind": "setup", "reason": f"{prov.PROVIDERS[pid].name} API kaliti kiritilmagan — "
                        "Sozlamalar → AI provayderlar."}
        return {"ok": True, "kind": "", "reason": ""}

    def _record(self, model: str, purpose: str, inp: int, out: int, cache_read: int, *,
                audio_in: int = 0, audio_out: int = 0) -> None:
        if self.db:
            try:
                self.db.add_usage(model, purpose, inp, out, cache_read, 0, audio_in=audio_in, audio_out=audio_out)
            except Exception:  # noqa: BLE001 — hisob yozilmasa ham ish to'xtamasin
                log.exception("usage yozilmadi")
        usd = estimate_cost(model, inp, out, cache_read, audio_in=audio_in, audio_out=audio_out, purpose=purpose)
        self.budget.add(usd)
        self.quota.add()
        spent = _task_spent.get()
        if spent is not None:
            spent[0] += usd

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
            if self.quota.exceeded():
                coro.close()          # tarifdagi oylik so'rovlar tugagan — keyingi oygacha kutadi
                raise LLMQuotaError(self.quota.message(), retry_after=seconds_to_month_end(), daily=False)
            return await coro
        except LLMQuotaError as e:
            self.blocked_until = time.monotonic() + e.retry_after
            self.block_reason = ("setup:" if isinstance(e, LLMSetupError) else "quota:") + str(e)
            log.warning("AI to'xtab turibdi: %s — %.0f daqiqadan keyin qayta uriniladi", e, e.retry_after / 60)
            raise

    @staticmethod
    def add_system_note(messages: list[dict], text: str, model: str | None = None) -> list[dict]:
        """Operator (tizim) holatini oxirgi nomzod xabariga teg bilan qo'shadi (suhbat o'rtasida alohida tizim roli
        hamma provayderda yo'q). Oxirgi xabar 'user' bo'lishi shart."""
        msgs = list(messages)
        last = dict(msgs[-1])
        content = last["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
        blocks.append({"type": "text", "text": f"<tizim_holati>\n{text}\n</tizim_holati>"})
        last["content"] = blocks
        msgs[-1] = last
        return msgs

    # ------------------------------------------------------------ model tanlash
    def _route(self, fast: bool, effort: str) -> tuple[str, str | None]:
        """(model, zaxira) — sozlamadagi nomlar. Shoshilinch so'rov (effort != high) asosiy model band bo'lsa tezkor
        modelga o'tadi — nomzod bir daqiqa kutib qolmasin. Baholash va sozlash (high) sifat uchun asosiy modelni
        kutadi."""
        if fast:   # tezkor model band bo'lsa — asosiy model (shoshilinch so'rovda)
            return self.fast_model, (self.model if effort != "high" else None)
        return self.model, (self.fast_model if effort != "high" else None)

    def _resolve(self, name: str, role: str, needs: set[str]) -> str:
        if name != prov.AUTO:
            return name
        m = select.cheapest(self.available(), role, needs)
        if m is None:
            raise LLMSetupError("«auto» uchun mos model topilmadi: kaliti kiritilgan provayderlarda bu vazifaga "
                                "yetadigan model yo'q (Sozlamalar → AI provayderlar).")
        return m.id

    def _pick(self, role: str, effort: str, system: str, messages: list[dict], max_tokens: int,
              *, tools: bool = False, fallback_allowed: bool = True) -> tuple[str, str | None, str]:
        """(model, zaxira, provayder). Zaxira faqat o'sha provayderning modeli bo'lsa beriladi (boshqa provayderga
        o'tish — boshqa API). Narx chegarasi shu yerda tekshiriladi."""
        name, other = self._route(role == "fast", effort)
        needs = needs_from(messages) | ({"tools"} if tools else set())
        model = self._resolve(name, role, needs)
        if self.max_task_usd > 0:
            est = select.estimate_usd(model, system, messages, max_tokens)
            if est > self.max_task_usd:
                cheaper = (select.within_cap(self.available(), role, needs, system, messages, max_tokens,
                                             self.max_task_usd) if name == prov.AUTO else None)
                if cheaper is None:
                    raise LLMError(f"So'rov taxminan ${est:.3f} turadi — vazifa chegarasi ${self.max_task_usd:.4g} "
                                   "(Sozlamalar → AI). Chegarani oshiring yoki arzonroq model tanlang.")
                model = cheaper.id
        pid = prov.split_model(model)[0]
        fallback = None
        if fallback_allowed and other:
            try:
                alt = self._resolve(other, "main" if role == "fast" else "fast", needs)
            except LLMSetupError:
                alt = None
            if alt and alt != model and prov.split_model(alt)[0] == pid:
                fallback = self._bare(alt)
        return model, fallback, pid

    @staticmethod
    def _bare(model: str) -> str:
        """Backend'ga beriladigan nom (provayder prefiksisiz)."""
        return prov.split_model(model)[1]

    # --------------------------------------------------------------- so'rovlar
    async def parse(self, *, system: str, messages: list[dict], schema: type[T], purpose: str,
                    effort: str = "medium", max_tokens: int = 8000, fast: bool = False,
                    hedge: float | None = None) -> T:
        """hedge — asosiy model shuncha soniyada javob bermasa tezkor modelga o'tish (ovozli suhbatda qisqaroq)."""
        return await self._guard(self._parse("fast" if fast else "main", effort, system, messages, schema, purpose,
                                             max_tokens, hedge))

    async def parse_long(self, *, system: str, messages: list[dict], schema: type[T], purpose: str,
                         effort: str = "high", max_tokens: int = 64000) -> T:
        return await self._guard(self._parse("main", "high", system, messages, schema, purpose, max_tokens, None,
                                             effort=effort))

    async def _parse(self, role: str, route_effort: str, system: str, messages: list[dict], schema: type[T],
                     purpose: str, max_tokens: int, hedge: float | None, *, effort: str | None = None) -> T:
        model, fallback, pid = self._pick(role, route_effort, system, messages, max_tokens)
        kw = dict(system=system, messages=messages, schema=schema, purpose=purpose, max_tokens=max_tokens,
                  effort=effort or route_effort, fallback=fallback, hedge=hedge)
        try:
            return await self.backend(pid).parse(model=self._bare(model), **kw)
        except SchemaError:
            name = self.fast_model if role == "fast" else self.model
            up = select.escalate(model, self.available(), needs_from(messages)) if name == prov.AUTO else None
            if not up:
                raise
            log.info("Javob sxemaga mos kelmadi (%s) — kuchliroq model: %s", model, up)
            kw["fallback"] = None
            return await self.backend(prov.split_model(up)[0]).parse(model=self._bare(up), **kw)

    async def text(self, *, system: str, messages: list[dict], purpose: str,
                   effort: str = "low", max_tokens: int = 4000, fast: bool = False) -> str:
        async def go() -> str:
            model, fallback, pid = self._pick("fast" if fast else "main", effort, system, messages, max_tokens)
            return await self.backend(pid).text(model=self._bare(model), system=system, messages=messages,
                                                purpose=purpose, max_tokens=max_tokens, effort=effort,
                                                fallback=fallback)
        return await self._guard(go())

    async def run_tools(self, *, system: str, messages: list[dict], tools: list[dict],
                        handler: Callable[[str, dict], Awaitable[str]], purpose: str,
                        effort: str = "medium", max_iterations: int = 10) -> str:
        cap = self.max_task_usd

        async def capped(name: str, args: dict) -> str:
            spent = _task_spent.get()
            if cap > 0 and spent is not None and spent[0] >= cap:
                log.warning("Vazifa chegarasi ($%.2f) to'ldi — model ishni yakunlaydi (%s)", cap, purpose)
                return CAP_REACHED_NOTE
            return await handler(name, args)

        async def go() -> str:
            # vositali ish bir necha so'rov: zaxira modelga o'tilmaydi (fikr imzolari faqat o'z modelida haqiqiy)
            model, _, pid = self._pick("main", "high", system, messages, 16000, tools=True, fallback_allowed=False)
            token = _task_spent.set([0.0])
            try:
                return await self.backend(pid).run_tools(model=self._bare(model), system=system, messages=messages,
                                                         tools=tools, handler=capped, purpose=purpose,
                                                         max_iterations=max_iterations, effort=effort)
            finally:
                _task_spent.reset(token)
        return await self._guard(go())
