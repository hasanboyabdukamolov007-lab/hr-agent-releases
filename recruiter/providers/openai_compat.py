"""OpenAI'ga mos Chat Completions API (OpenAI, DeepSeek, Mistral, xAI, Groq, OpenRouter, o'z serveringiz).

GeminiBackend bilan bir xil ommaviy usullar: has_key / parse / text / run_tools. Xarajat `record` orqali
"provayder:model" nomi bilan yoziladi (narxi recruiter/pricing.py da).

Muhim farqlar (rasmiy hujjatlar bo'yicha):
- OpenAI: `max_completion_tokens`; vositalar bilan `reasoning_effort` faqat "none" bo'lishi mumkin.
- Boshqalar: `max_tokens`; `reasoning_effort` yuborilmaydi.
- Strukturali javob: avval response_format=json_schema; provayder qabul qilmasa — json_object, u ham bo'lmasa —
  sxema tizim ko'rsatmasida. Qaysi rejim ishlagani model bo'yicha eslab qolinadi (ortiqcha xato so'rov yo'q).
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from ..gemini import repair_json
from ..llm_errors import LLMError, LLMQuotaError, LLMSetupError, SchemaError
from .catalog import Provider, model_info
from .common import inline_schema, normalize, schema_instruction

log = logging.getLogger("recruiter.providers.openai")
T = TypeVar("T", bound=BaseModel)
OVERLOADED = (500, 502, 503, 504, 529)
EFFORT = {"low": "low", "medium": "medium", "high": "high"}


def _data_url(src: dict) -> str:
    return f"data:{src.get('media_type', 'application/octet-stream')};base64,{src.get('data', '')}"


def to_openai_messages(system: str, messages: list[dict], *, provider: str, vision: bool, docs: bool) -> list[dict]:
    """Ichki xabarlar → Chat Completions messages. Model o'qiy olmaydigan ilova o'rniga qisqa izoh qo'yiladi
    (so'rov xatoga uchramasin va model nima yetishmayotganini bilsin)."""
    out: list[dict] = [{"role": "system", "content": system}] if system else []
    for m in normalize(messages):
        parts: list[dict] = []
        for b in m["content"]:
            t = b.get("type")
            src = b.get("source") or {}
            if t == "text":
                parts.append({"type": "text", "text": b["text"]})
            elif t == "image" and src.get("type") == "base64" and vision and m["role"] == "user":
                parts.append({"type": "image_url", "image_url": {"url": _data_url(src)}})
            elif t == "document" and src.get("type") == "base64" and docs and provider == "openai" and m["role"] == "user":
                parts.append({"type": "file", "file": {"filename": "hujjat.pdf", "file_data": _data_url(src)}})
            elif t in ("image", "document"):
                parts.append({"type": "text", "text": f"[{'rasm' if t == 'image' else 'hujjat'} ilova qilingan, "
                                                     "lekin bu model uni o'qiy olmaydi]"})
        if m["role"] == "assistant" or all(p["type"] == "text" for p in parts):
            out.append({"role": m["role"], "content": "\n\n".join(p["text"] for p in parts)})
        else:
            out.append({"role": m["role"], "content": parts})
    return out


def tool_specs(tools: list[dict]) -> list[dict]:
    out = []
    for t in tools:
        params = inline_schema(t.get("input_schema") or {}) or {}
        if params.get("type") != "object":
            params = {"type": "object", "properties": {}}
        out.append({"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                     "parameters": params}})
    return out


def usage_of(data: dict) -> tuple[int, int, int]:
    """(kirish, chiqish, keshdan) — OpenAI (prompt_tokens_details.cached_tokens) va DeepSeek
    (prompt_cache_hit_tokens) formatlari."""
    u = data.get("usage") or {}
    inp = int(u.get("prompt_tokens") or 0)
    out = int(u.get("completion_tokens") or 0)
    cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or u.get("prompt_cache_hit_tokens") or 0)
    return inp, out, min(cached, inp)


def classify(status: int | None, payload: dict | None = None, exc: BaseException | None = None) -> tuple[str, str]:
    """Javob yoki tarmoq xatosi → (kod, provayder matni). Kodlar Gemini tekshiruvi bilan bir xil (panel tarjimasi)."""
    if exc is not None:
        text = f"{type(exc).__name__}: {exc}"[:400]
        if isinstance(exc, httpx.TimeoutException):
            return "timeout", text
        low = text.lower()
        if "proxy" in low:
            return "proxy", text
        if "ssl" in low or "certificate" in low:
            return "ssl", text
        return "network", text
    err = (payload or {}).get("error") if isinstance(payload, dict) else None
    if isinstance(err, str):
        err = {"message": err}
    err = err or {}
    msg = str(err.get("message") or (payload or {}).get("message") or "")[:400]
    code = str(err.get("code") or err.get("type") or "").lower()
    if status == 401 or "invalid_api_key" in code or "incorrect api key" in msg.lower():
        return "invalid_key", msg
    if status == 402 or "insufficient" in code or "insufficient" in msg.lower() or "balance" in msg.lower():
        return "no_credit", msg
    if status == 429:
        return "quota", msg
    if status == 403:
        lowm = msg.lower()
        return ("region" if "country" in lowm or "region" in lowm or "unsupported" in lowm else "permission"), msg
    if status == 404:
        return "not_found", msg
    if status and status >= 500:
        return "server", msg
    return "unknown", msg or f"HTTP {status}"


class OpenAICompatBackend:
    def __init__(self, provider: Provider, api_key: str | None, *, base_url: str | None = None,
                 record: Callable[..., None] | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 key_loader: Callable[[], str | None] | None = None):
        self.provider = provider
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or provider.base_url or "").rstrip("/")
        self.record = record
        self.sleep = sleep
        self.key_loader = key_loader
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._json_mode: dict[str, str] = {}     # model → "json_schema" | "json_object" | "prompt"

    # ---------------------------------------------------------------- kalit
    def _reload_key(self) -> bool:
        if not self.key_loader:
            return False
        try:
            new = (self.key_loader() or "").strip()
        except Exception:  # noqa: BLE001
            log.exception("%s kalitini qayta o'qib bo'lmadi", self.provider.id)
            return False
        if new and new != self.api_key:
            self.api_key = new
            return True
        return False

    def has_key(self) -> bool:
        return (bool(self.api_key) or self._reload_key()) and bool(self.base_url)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=300, transport=self._transport)
        return self._client

    def qualified(self, model: str) -> str:
        return f"{self.provider.id}:{model}"

    def _missing(self) -> LLMSetupError:
        if not self.base_url:
            return LLMSetupError(f"{self.provider.name}: manzil (base URL) kiritilmagan. Sozlamalar → AI bo'limida "
                                 "kiriting.", retry_after=60)
        return LLMSetupError(f"{self.provider.name} API kaliti kiritilmagan. Sozlamalar → AI bo'limida kalitni "
                             f"kiriting ({self.provider.key_url or 'provayder sahifasi'}).", retry_after=60)

    # ---------------------------------------------------------------- so'rov
    def _body(self, model: str, system: str, messages: list[dict], max_tokens: int, effort: str,
              tools: bool = False) -> dict:
        info = model_info(self.qualified(model))
        vision = info.vision if info else True         # noma'lum (qo'lda kiritilgan) model — provayderga ishonamiz
        docs = info.docs if info else False
        body: dict = {"model": model, "messages": to_openai_messages(system, messages, provider=self.provider.id,
                                                                    vision=vision, docs=docs)}
        if self.provider.id == "openai":
            body["max_completion_tokens"] = max_tokens
            body["reasoning_effort"] = "none" if tools else EFFORT.get(effort, "medium")
        else:
            body["max_tokens"] = max_tokens
        return body

    async def _call(self, model: str, body: dict, purpose: str, fallback: str | None = None) -> dict:
        if not self.has_key():
            raise self._missing()
        for attempt in range(5):
            body["model"] = model
            try:
                r = await self._http().post(f"{self.base_url}/chat/completions", json=body,
                                            headers={"Authorization": f"Bearer {self.api_key}"})
            except httpx.HTTPError as e:
                if attempt == 4:
                    raise LLMError(f"{self.provider.name} API'ga ulanib bo'lmadi: {e}") from e
                await self.sleep(2 ** attempt * 2)
                continue
            if r.status_code == 200:
                data = r.json()
                if self.record:
                    inp, out, cached = usage_of(data)
                    self.record(self.qualified(model), purpose, inp, out, cached)
                return data
            try:
                payload = r.json()
            except ValueError:
                payload = {"error": {"message": r.text[:300]}}
            code, msg = classify(r.status_code, payload)
            if code == "no_credit":
                raise LLMQuotaError(f"{self.provider.name} hisobida mablag' tugagan yoki limit yetdi: {msg}. "
                                    "Hisobni to'ldirgach agent o'zi davom etadi.", retry_after=3600, daily=True)
            if r.status_code == 429:
                if attempt == 4:
                    break
                delay = _retry_after(r) or 2 ** attempt * 5
                log.warning("%s daqiqalik limit (429) — %.0f s kutamiz", self.provider.name, delay)
                await self.sleep(min(delay, 65) + 1)
                continue
            if r.status_code in OVERLOADED:
                if fallback and fallback != model:
                    log.warning("%s band (%s) — %s ga o'tamiz", model, r.status_code, fallback)
                    model, fallback = fallback, None
                    continue
                if attempt < 4:
                    await self.sleep(2 ** attempt * 3)
                    continue
            if code == "invalid_key" or r.status_code in (401, 403):
                if self._reload_key():
                    continue
                raise LLMSetupError(f"{self.provider.name} kaliti noto'g'ri yoki ruxsat yo'q ({r.status_code}): {msg}",
                                    retry_after=300)
            if r.status_code == 404:
                raise LLMSetupError(f"{self.provider.name}: model topilmadi — {model} ({msg})", retry_after=300)
            raise _BadRequest(r.status_code, msg)
        raise LLMQuotaError(f"{self.provider.name} limiti: ko'p urinishdan keyin ham javob olinmadi.",
                            retry_after=300, daily=False)

    @staticmethod
    def _message(data: dict) -> dict:
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("Model javob qaytarmadi")
        ch = choices[0]
        if ch.get("finish_reason") == "content_filter":
            raise LLMError("Provayder javobni xavfsizlik filtri bilan to'xtatdi")
        return ch.get("message") or {}

    # ---------------------------------------------------------------- ommaviy
    async def parse(self, *, model: str, system: str, messages: list[dict], schema: type[T], purpose: str,
                    max_tokens: int = 8000, effort: str = "high", fallback: str | None = None,
                    hedge: float | None = None) -> T:
        raw_schema = schema.model_json_schema()
        default = "json_schema" if self.provider.json_schema else "json_object"
        mode = self._json_mode.get(model, default)
        while True:
            sys_text = system if mode == "json_schema" else system + schema_instruction(raw_schema)
            body = self._body(model, sys_text, messages, max_tokens, effort)
            if mode == "json_schema":
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "javob", "schema": inline_schema(raw_schema), "strict": False}}
            elif mode == "json_object":
                body["response_format"] = {"type": "json_object"}
            try:
                data = await self._call(model, body, purpose, fallback)
                break
            except _BadRequest as e:
                nxt = {"json_schema": "json_object", "json_object": "prompt"}.get(mode)
                if nxt and e.status == 400:
                    log.warning("%s %s rejimini qabul qilmadi — %s bilan qayta urinamiz (%s)", model, mode, nxt,
                                e.message[:120])
                    mode = self._json_mode[model] = nxt
                    continue
                raise LLMError(f"{self.provider.name} API xatosi ({e.status}): {e.message}") from None
        text = str(self._message(data).get("content") or "")
        try:
            return schema.model_validate_json(text)
        except ValidationError as e:
            fixed = repair_json(text)
            if fixed is not None and fixed != text:
                try:
                    return schema.model_validate_json(fixed)
                except ValidationError:
                    pass
            raise SchemaError(f"{self.provider.name} javobi sxemaga mos kelmadi: {e}") from e

    async def text(self, *, model: str, system: str, messages: list[dict], purpose: str, max_tokens: int = 4000,
                   effort: str = "high", fallback: str | None = None) -> str:
        body = self._body(model, system, messages, max_tokens, effort)
        try:
            data = await self._call(model, body, purpose, fallback)
        except _BadRequest as e:
            raise LLMError(f"{self.provider.name} API xatosi ({e.status}): {e.message}") from None
        return str(self._message(data).get("content") or "").strip()

    async def run_tools(self, *, model: str, system: str, messages: list[dict], tools: list[dict],
                        handler: Callable[[str, dict], Awaitable[str]], purpose: str, max_iterations: int = 10,
                        effort: str = "high") -> str:
        body = self._body(model, system, messages, 16000, effort, tools=True)
        body["tools"] = tool_specs(tools)
        body["tool_choice"] = "auto"
        for _ in range(max_iterations):
            try:
                data = await self._call(model, body, purpose)
            except _BadRequest as e:
                raise LLMError(f"{self.provider.name} API xatosi ({e.status}): {e.message}") from None
            msg = self._message(data)
            calls = msg.get("tool_calls") or []
            if not calls:
                return str(msg.get("content") or "").strip()
            body["messages"].append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")}
                                    | {"role": "assistant"})
            for call in calls:
                fn = call.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                    out = await handler(fn.get("name", ""), args if isinstance(args, dict) else {})
                    content = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
                except Exception as e:  # noqa: BLE001 — xatoni modelga qaytaramiz
                    log.exception("tool %s xatosi", fn.get("name"))
                    content = json.dumps({"error": str(e)}, ensure_ascii=False)
                body["messages"].append({"role": "tool", "tool_call_id": call.get("id", ""), "content": content})
        return "Amal juda ko'p qadam talab qildi — iltimos, so'rovni aniqroq yozing."


class _BadRequest(Exception):
    """Qayta urinib bo'lmaydigan 4xx (sxema rejimini pasaytirish uchun ushlanadi)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return float(r.headers.get("retry-after") or "")
    except ValueError:
        return None


async def check_key(provider: Provider, key: str, *, base_url: str | None = None,
                    transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """Kalitni GET /models (eng yengil so'rov, pul sarflamaydi) bilan tekshiradi: {ok, code, detail, models}."""
    key = (key or "").strip()
    url = (base_url or provider.base_url or "").rstrip("/")
    if not key:
        return {"ok": False, "code": "no_key", "detail": "", "models": []}
    if not url:
        return {"ok": False, "code": "no_url", "detail": "", "models": []}
    try:
        async with httpx.AsyncClient(timeout=20, transport=transport) as cl:
            r = await cl.get(f"{url}/models", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as e:
        code, detail = classify(None, exc=e)
        return {"ok": False, "code": code, "detail": detail, "models": []}
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code != 200:
        code, detail = classify(r.status_code, data)
        return {"ok": False, "code": code, "detail": detail, "models": []}
    items = data.get("data") if isinstance(data, dict) else data
    names = sorted({str(m.get("id")) for m in items or [] if isinstance(m, dict) and m.get("id")})
    return {"ok": True, "code": "ok", "detail": "", "models": names[:500]}

