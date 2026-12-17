"""Anthropic (Claude) — rasmiy `anthropic` Python SDK orqali.

GeminiBackend bilan bir xil ommaviy usullar: has_key / parse / text / run_tools.

- Kalit doim aniq beriladi (api_key=...): SDK muhitdagi boshqa hisob ma'lumotlarini olib qo'ymasin.
- Strukturali javob: output_config.format = json_schema; model yoki sxema qabul qilinmasa — sxema tizim
  ko'rsatmasida (rejim model bo'yicha eslab qolinadi).
- Fikrlash: 5.5 modellarida o'zi moslashadi (thinking yuborilmaydi), chuqurligi — output_config.effort.
- Vositalar: tool_choice "auto" (5.5 modellari majburiy tanlovni qabul qilmaydi). Model javobidagi bloklar
  (fikrlash bloklari bilan) keyingi so'rovga o'zgarishsiz qaytariladi.
- Xavfsizlik rad etishi (stop_reason="refusal"): Opus/Sonnet 5.5 uchun server tomonidagi zaxira model yoqilgan
  (fallbacks="default", beta) — rad etilsa Anthropic so'rovni boshqa Claude modeliga o'zi o'tkazadi.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from ..gemini import repair_json
from ..llm_errors import LLMError, LLMQuotaError, LLMSetupError, SchemaError
from .catalog import PROVIDERS
from .common import inline_schema, normalize, schema_instruction

log = logging.getLogger("recruiter.providers.anthropic")
T = TypeVar("T", bound=BaseModel)
PROVIDER = PROVIDERS["anthropic"]
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")    # server tomonidagi zaxira shu modellarda bor
BLOCK_TYPES = {"text", "image", "document"}


def default_client(api_key: str) -> Any:
    try:
        import anthropic
    except ImportError as e:   # pragma: no cover — requirements.txt da bor
        raise LLMSetupError("anthropic paketi o'rnatilmagan (pip install anthropic)", retry_after=3600) from e
    return anthropic.AsyncAnthropic(api_key=api_key, max_retries=2, timeout=300)


def to_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in normalize(messages):
        blocks = [b for b in m["content"] if b.get("type") in BLOCK_TYPES]
        if m["role"] == "assistant":           # yordamchi xabarida faqat matn bo'lishi mumkin
            blocks = [b for b in blocks if b["type"] == "text"]
        if blocks:
            out.append({"role": m["role"], "content": blocks})
    return out or [{"role": "user", "content": [{"type": "text", "text": "(Suhbat boshlanishi.)"}]}]


def tool_specs(tools: list[dict]) -> list[dict]:
    out = []
    for t in tools:
        schema = inline_schema(t.get("input_schema") or {}) or {}
        if schema.get("type") != "object":
            schema = {"type": "object", "properties": {}}
        out.append({"name": t["name"], "description": t.get("description", ""), "input_schema": schema})
    return out


def _status(e: Exception) -> int:
    return int(getattr(e, "status_code", 0) or 0)


def _message(e: Exception) -> str:
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        if err.get("message"):
            return str(err["message"])[:400]
    return str(e)[:400]


def classify(e: Exception) -> tuple[str, str]:
    """SDK xatosi → (kod, matn) — panelda kalit tekshiruvi uchun."""
    import anthropic
    msg = _message(e)
    low = msg.lower()
    if isinstance(e, anthropic.APITimeoutError):
        return "timeout", msg
    if isinstance(e, anthropic.APIConnectionError):
        return "network", msg
    if isinstance(e, anthropic.AuthenticationError):
        return "invalid_key", msg
    if _status(e) == 402 or "credit balance" in low or "spend limit" in low:
        return "no_credit", msg
    if isinstance(e, anthropic.PermissionDeniedError):
        return ("region" if "region" in low or "country" in low else "permission"), msg
    if isinstance(e, anthropic.RateLimitError):
        return "quota", msg
    if isinstance(e, anthropic.NotFoundError):
        return "not_found", msg
    if _status(e) >= 500:
        return "server", msg
    return "unknown", msg


class AnthropicBackend:
    def __init__(self, api_key: str | None, *, record: Callable[..., None] | None = None,
                 client_factory: Callable[[str], Any] = default_client,
                 key_loader: Callable[[], str | None] | None = None):
        self.api_key = (api_key or "").strip()
        self.record = record
        self.client_factory = client_factory
        self.key_loader = key_loader
        self._client: Any = None
        self._client_key = ""
        self._prompt_json: set[str] = set()     # structured output'ni qabul qilmagan modellar

    def _reload_key(self) -> bool:
        if not self.key_loader:
            return False
        try:
            new = (self.key_loader() or "").strip()
        except Exception:  # noqa: BLE001
            log.exception("Anthropic kalitini qayta o'qib bo'lmadi")
            return False
        if new and new != self.api_key:
            self.api_key = new
            return True
        return False

    def has_key(self) -> bool:
        return bool(self.api_key) or self._reload_key()

    def _api(self) -> Any:
        if self._client is None or self._client_key != self.api_key:
            self._client = self.client_factory(self.api_key)
            self._client_key = self.api_key
        return self._client

    @staticmethod
    def qualified(model: str) -> str:
        return f"anthropic:{model}"

    async def _create(self, model: str, purpose: str, fallback: str | None = None, **kw: Any) -> Any:
        import anthropic
        if not self.has_key():
            raise LLMSetupError("Anthropic API kaliti kiritilmagan. Sozlamalar → AI bo'limida kalitni kiriting "
                                f"({PROVIDER.key_url}).", retry_after=60)
        for attempt in range(2):
            try:
                if model in FALLBACK_MODELS:
                    resp = await self._api().beta.messages.create(model=model, betas=[FALLBACK_BETA],
                                                                  fallbacks="default", **kw)
                else:
                    resp = await self._api().messages.create(model=model, **kw)
            except anthropic.AuthenticationError as e:
                if attempt == 0 and self._reload_key():
                    continue
                raise LLMSetupError(f"Anthropic kaliti noto'g'ri: {_message(e)}", retry_after=300) from e
            except anthropic.PermissionDeniedError as e:
                raise LLMSetupError(f"Anthropic ruxsat bermadi: {_message(e)}", retry_after=300) from e
            except anthropic.NotFoundError as e:
                raise LLMSetupError(f"Anthropic: model topilmadi — {model} ({_message(e)})", retry_after=300) from e
            except anthropic.RateLimitError as e:
                raise LLMQuotaError(f"Anthropic limiti: {_message(e)}", retry_after=120, daily=False) from e
            except anthropic.APIStatusError as e:
                code, msg = classify(e)
                if code == "no_credit":
                    raise LLMQuotaError(f"Anthropic hisobida mablag' tugagan yoki xarajat chegarasiga yetildi: {msg}",
                                        retry_after=3600, daily=True) from e
                if _status(e) >= 500 and fallback and fallback != model and attempt == 0:
                    log.warning("%s band (%s) — %s ga o'tamiz", model, _status(e), fallback)
                    model, fallback = fallback, None
                    continue
                raise _ApiError(_status(e), msg) from e
            except anthropic.APIConnectionError as e:
                raise LLMError(f"Anthropic API'ga ulanib bo'lmadi: {_message(e)}") from e
            self._record(resp, model, purpose)
            if getattr(resp, "stop_reason", None) == "refusal":
                raise LLMError("Claude so'rovni xavfsizlik qoidalari bo'yicha rad etdi")
            return resp
        raise LLMError("Anthropic: javob olinmadi")

    def _record(self, resp: Any, model: str, purpose: str) -> None:
        if not self.record:
            return
        u = getattr(resp, "usage", None)
        if u is None:
            return
        cached = int(getattr(u, "cache_read_input_tokens", 0) or 0)
        written = int(getattr(u, "cache_creation_input_tokens", 0) or 0)
        inp = int(getattr(u, "input_tokens", 0) or 0) + cached + written
        self.record(self.qualified(str(getattr(resp, "model", "") or model)), purpose, inp,
                    int(getattr(u, "output_tokens", 0) or 0), cached)

    @staticmethod
    def _text(resp: Any) -> str:
        return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()

    @staticmethod
    def _base(system: str, messages: list[dict], max_tokens: int, effort: str) -> dict:
        return {"system": system, "messages": to_messages(messages), "max_tokens": max_tokens,
                "output_config": {"effort": effort if effort in ("low", "medium", "high") else "medium"}}

    # ---------------------------------------------------------------- ommaviy
    async def parse(self, *, model: str, system: str, messages: list[dict], schema: type[T], purpose: str,
                    max_tokens: int = 8000, effort: str = "high", fallback: str | None = None,
                    hedge: float | None = None) -> T:
        raw = schema.model_json_schema()
        while True:
            prompt_mode = model in self._prompt_json
            kw = self._base(system + (schema_instruction(raw) if prompt_mode else ""), messages, max_tokens, effort)
            if not prompt_mode:
                kw["output_config"]["format"] = {"type": "json_schema",
                                                 "schema": inline_schema(raw, strict_objects=True)}
            try:
                resp = await self._create(model, purpose, fallback, **kw)
                break
            except _ApiError as e:
                if not prompt_mode and e.status == 400:
                    log.warning("%s strukturali javobni qabul qilmadi — sxema matnda yuboriladi (%s)", model,
                                e.message[:120])
                    self._prompt_json.add(model)
                    continue
                raise LLMError(f"Anthropic API xatosi ({e.status}): {e.message}") from None
        if resp.stop_reason == "max_tokens":
            raise LLMError("Claude javobi uzunlik chegarasida uzildi")
        text = self._text(resp)
        try:
            return schema.model_validate_json(text)
        except ValidationError as e:
            fixed = repair_json(text)
            if fixed is not None and fixed != text:
                try:
                    return schema.model_validate_json(fixed)
                except ValidationError:
                    pass
            raise SchemaError(f"Claude javobi sxemaga mos kelmadi: {e}") from e

    async def text(self, *, model: str, system: str, messages: list[dict], purpose: str, max_tokens: int = 4000,
                   effort: str = "high", fallback: str | None = None) -> str:
        try:
            resp = await self._create(model, purpose, fallback, **self._base(system, messages, max_tokens, effort))
        except _ApiError as e:
            raise LLMError(f"Anthropic API xatosi ({e.status}): {e.message}") from None
        return self._text(resp)

    async def run_tools(self, *, model: str, system: str, messages: list[dict], tools: list[dict],
                        handler: Callable[[str, dict], Awaitable[str]], purpose: str, max_iterations: int = 10,
                        effort: str = "high") -> str:
        kw = self._base(system, messages, 16000, effort)
        kw["tools"] = tool_specs(tools)
        convo = kw["messages"]
        for _ in range(max_iterations):
            try:
                resp = await self._create(model, purpose, None, **kw)
            except _ApiError as e:
                raise LLMError(f"Anthropic API xatosi ({e.status}): {e.message}") from None
            uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                return self._text(resp)
            convo.append({"role": "assistant", "content": [b.to_dict() for b in resp.content]})  # o'zgarishsiz
            results = []
            for b in uses:
                try:
                    out = await handler(b.name, dict(b.input or {}))
                    results.append({"type": "tool_result", "tool_use_id": b.id,
                                    "content": out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)})
                except Exception as e:  # noqa: BLE001 — xatoni modelga qaytaramiz
                    log.exception("tool %s xatosi", b.name)
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": str(e), "is_error": True})
            convo.append({"role": "user", "content": results})
        return "Amal juda ko'p qadam talab qildi — iltimos, so'rovni aniqroq yozing."


class _ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def check_key(key: str, *, client_factory: Callable[[str], Any] = default_client) -> dict:
    """Kalitni modellar ro'yxati bilan tekshiradi (pul sarflamaydi): {ok, code, detail, models}."""
    key = (key or "").strip()
    if not key:
        return {"ok": False, "code": "no_key", "detail": "", "models": []}
    try:
        page = await client_factory(key).models.list(limit=100)
        names = sorted(str(m.id) for m in getattr(page, "data", []) or [])
    except LLMSetupError as e:
        return {"ok": False, "code": "unknown", "detail": str(e), "models": []}
    except Exception as e:  # noqa: BLE001
        code, detail = classify(e)
        return {"ok": False, "code": code, "detail": detail, "models": []}
    return {"ok": True, "code": "ok", "detail": "", "models": names}
