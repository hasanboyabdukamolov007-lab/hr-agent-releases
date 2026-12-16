"""Google Gemini API (REST, httpx) — agentning yagona AI provayderi.

Bepul tarif uchun moslashtirilgan:
  - daqiqasiga so'rovlar soni cheklanadi (GEMINI_RPM) — so'rovlar navbat bilan yuboriladi;
  - 429 (daqiqalik limit) — Google aytgan vaqt kutiladi va qayta uriniladi;
  - kunlik limit tugasa — LLMQuotaError: agent to'xtab turadi, xabarlar yo'qolmaydi.
Eslatma: Google shartlariga ko'ra bepul tarifdagi so'rovlar mahsulotlarni yaxshilash uchun ishlatilishi mumkin.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .llm_errors import LLMError, LLMQuotaError, LLMSetupError, SchemaError
from .pricing import usage_parts

log = logging.getLogger("recruiter.gemini")
T = TypeVar("T", bound=BaseModel)
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY"}
# HR suhbatlarida (qo'pol nomzod, tibbiy ko'rik haqida gap) noto'g'ri bloklanmasligi uchun — faqat yuqori xavf
SAFETY = [{"category": c, "threshold": "BLOCK_ONLY_HIGH"} for c in (
    "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH", "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT")]


# ========================================================================= sxema
def to_gemini_schema(schema: dict) -> dict:
    """Pydantic/JSON Schema → Gemini responseSchema (OpenAPI to'plami): $ref ochiladi, null → nullable."""
    defs = schema.get("$defs", {})

    def conv(s: dict) -> dict:
        s = dict(s)
        if "$ref" in s:
            ref = defs[s.pop("$ref").split("/")[-1]]
            s = {**ref, **{k: v for k, v in s.items() if k == "description"}}
        nullable = False
        if "anyOf" in s:
            opts = [o for o in s["anyOf"] if o.get("type") != "null"]
            nullable = len(opts) < len(s["anyOf"])
            desc = s.get("description")
            if len(opts) == 1:
                out = conv(opts[0])
                if desc and "description" not in out:
                    out["description"] = desc
            else:
                out = {"anyOf": [conv(o) for o in opts]}
            if nullable:
                out["nullable"] = True
            return out
        t = s.get("type")
        if isinstance(t, list):
            nullable = "null" in t
            t = next((x for x in t if x != "null"), "string")
        out: dict[str, Any] = {}
        if s.get("description"):
            out["description"] = s["description"]
        if "enum" in s or "const" in s:
            vals = s.get("enum") or [s.get("const")]
            out.update(type="STRING", enum=[str(v) for v in vals])
        elif t == "object":
            props = {k: conv(v) for k, v in (s.get("properties") or {}).items()}
            out["type"] = "OBJECT"
            if props:
                out["properties"] = props
                out["required"] = list(s.get("required") or props)
                out["propertyOrdering"] = list(props)
        elif t == "array":
            out.update(type="ARRAY", items=conv(s.get("items") or {"type": "string"}))
        elif t in ("string", "integer", "number", "boolean"):
            out["type"] = t.upper()
        else:
            out["type"] = "STRING"
        if nullable:
            out["nullable"] = True
        return out

    return conv(schema)


def tool_declarations(tools: list[dict]) -> list[dict]:
    """Ichki formatdagi vositalar (name, description, input_schema) → Gemini functionDeclarations."""
    out = []
    for t in tools:
        d = {"name": t["name"], "description": t.get("description", "")}
        params = t.get("input_schema") or {}
        if params.get("properties"):
            d["parameters"] = to_gemini_schema(params)
        out.append(d)
    return out


# ===================================================================== xabarlar
def _block_to_part(b: Any) -> dict | None:
    if not isinstance(b, dict):  # lug'at bo'lmagan blok — matnga o'giramiz
        b = b.model_dump() if hasattr(b, "model_dump") else {"type": "text", "text": str(b)}
    typ = b.get("type")
    if typ == "text":
        return {"text": b["text"]} if b.get("text", "").strip() else None
    if typ in ("image", "document"):
        src = b.get("source") or {}
        if src.get("type") == "base64":
            return {"inlineData": {"mimeType": src["media_type"], "data": src["data"]}}
    return None


def to_contents(messages: list[dict]) -> list[dict]:
    """Ichki formatdagi xabarlar → Gemini contents (assistant → model, ketma-ket rollar birlashtiriladi)."""
    contents: list[dict] = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        c = m["content"]
        if m["role"] == "system":
            parts = [{"text": f"<tizim_holati>\n{c}\n</tizim_holati>"}]
        elif isinstance(c, str):
            parts = [{"text": c}] if c.strip() else []
        else:
            parts = [p for p in (_block_to_part(b) for b in c) if p]
        if not parts:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})
    if contents and contents[0]["role"] != "user":
        contents.insert(0, {"role": "user", "parts": [{"text": "(Suhbat boshlanishi.)"}]})
    return contents


def _retry_delay(err: dict) -> float | None:
    for d in err.get("details") or []:
        if str(d.get("@type", "")).endswith("RetryInfo"):
            m = re.match(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return None


def _is_daily(err: dict) -> bool:
    text = json.dumps(err)
    return "PerDay" in text or "per day" in text.lower()


# Fikrlash chuqurligi: suhbat javobi tez chiqishi kerak; baholash va sozlash — model o'zi belgilaydigan to'liq
# fikrlash (None). Sinovda: flash-latest dinamik ≈ 900 fikr tokeni (+2 s), "low" — 0 token.
THINKING_LEVEL = {"low": "low", "medium": "medium", "high": None}
OVERLOADED = (500, 502, 503, 504)
# Shoshilinch so'rovda asosiy model shuncha soniyada javob bermasa — tezkor modelga o'tiladi
# (bepul tarifda yuklama paytida flash-latest 60+ s kechikishi kuzatildi, flash-lite ≈ 2 s)
HEDGE_SECONDS = 40.0


_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*\s*|\s*```\s*$")


def repair_json(text: str) -> str | None:
    """Model JSON'ni kod bloki (```json) ichida yoki oldi-ortida izoh bilan qaytarsa — eng tashqi {...} ni ajratadi.
    Tuzatib bo'lmasa None."""
    if not text:
        return None
    t = _FENCE_RE.sub("", text.strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    return t[start:end + 1]


# ======================================================================== backend
class GeminiBackend:
    def __init__(self, api_key: str | None, rpm: int = 8, record: Callable[[str, str, int, int, int], None] | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 key_loader: Callable[[], str | None] | None = None):
        self.api_key = api_key or ""
        self.key_loader = key_loader   # kalit yo'q/noto'g'ri bo'lsa .env qayta o'qiladi (qayta ishga tushirish shart emas)
        self.min_interval = 60.0 / max(1, rpm)
        self.record = record
        self.sleep = sleep
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._next_at = 0.0
        self._no_thinking_cfg: set[str] = set()   # thinkingConfig'ni qabul qilmagan modellar

    def _reload_key(self) -> bool:
        """.env dan kalitni qayta o'qiydi; yangi (boshqa) kalit topilsa True."""
        if not self.key_loader:
            return False
        try:
            new = (self.key_loader() or "").strip()
        except Exception:  # noqa: BLE001
            log.exception("Kalitni qayta o'qib bo'lmadi")
            return False
        if new and new != self.api_key:
            self.api_key = new
            log.info("Gemini kaliti .env dan yangilandi")
            return True
        return False

    def has_key(self) -> bool:
        return bool(self.api_key) or self._reload_key()

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=300, transport=self._transport)
        return self._client

    async def _throttle(self) -> None:
        async with self._lock:
            wait = self._next_at - time.monotonic()
            if wait > 0:
                await self.sleep(wait)
            self._next_at = max(time.monotonic(), self._next_at) + self.min_interval

    async def _call(self, model: str, body: dict, purpose: str, fallback: str | None = None,
                    hedge: float | None = None) -> dict:
        """fallback — asosiy model band bo'lsa (5xx) kutmasdan o'tiladigan tezkor model (faqat shoshilinch so'rovlar)."""
        if not self.has_key():
            from .settings import missing_key_message
            raise LLMSetupError(missing_key_message(), retry_after=60)
        gen = body.setdefault("generationConfig", {})
        for attempt in range(5):
            if model in self._no_thinking_cfg:
                gen.pop("thinkingConfig", None)
            await self._throttle()
            use_hedge = bool(fallback) and fallback != model
            hedge_s = hedge or HEDGE_SECONDS
            try:
                r = await self._http().post(API.format(model=model), json=body, headers={"x-goog-api-key": self.api_key},
                                            timeout=hedge_s if use_hedge else httpx.USE_CLIENT_DEFAULT)
            except httpx.TimeoutException as e:
                if use_hedge:
                    log.warning("%s %.0f s ichida javob bermadi — %s ga o'tamiz", model, hedge_s, fallback)
                    model, fallback = fallback, None
                    continue
                if attempt == 4:
                    raise LLMError(f"Gemini API javob bermadi (vaqt tugadi): {e}") from e
                await self.sleep(2 ** attempt * 2)
                continue
            except httpx.HTTPError as e:
                if attempt == 4:
                    raise LLMError(f"Gemini API'ga ulanib bo'lmadi: {e}") from e
                await self.sleep(2 ** attempt * 2)
                continue
            if r.status_code == 200:
                data = r.json()
                if self.record:
                    u = usage_parts(data.get("usageMetadata"))
                    extra = {k: u[k] for k in ("audio_in", "audio_out") if u[k]}   # audio bo'lsa (narxi boshqa)
                    self.record(model, purpose, u["inp"], u["out"], u["cached"], **extra)
                return data
            try:
                err = r.json().get("error", {})
            except ValueError:
                err = {"message": r.text[:300]}
            msg = err.get("message", "")
            if r.status_code == 429:
                if _is_daily(err):
                    raise LLMQuotaError("Gemini bepul tarifining kunlik limiti tugadi. Limit tiklangach agent davom "
                                        "etadi (yoki pullik tarifga o'ting).", retry_after=3600, daily=True)
                delay = min(_retry_delay(err) or 2 ** attempt * 5, 65)
                log.warning("Gemini daqiqalik limit (429) — %.0fs kutamiz", delay)
                await self.sleep(delay + 1)
                continue
            if r.status_code == 400 and "thinkingConfig" in gen and ("think" in msg.lower() or "invalid argument" in msg.lower()):
                log.warning("%s fikrlash sozlamasini qabul qilmadi — usiz davom etamiz (%s)", model, msg[:120])
                self._no_thinking_cfg.add(model)
                continue
            if r.status_code in OVERLOADED and fallback and fallback != model:
                log.warning("%s band (%s) — javob kechikmasligi uchun %s ga o'tamiz", model, r.status_code, fallback)
                model, fallback = fallback, None
                continue
            if r.status_code in OVERLOADED and attempt < 4:
                await self.sleep(2 ** attempt * 3)
                continue
            if r.status_code in (401, 403) or (r.status_code == 400 and "api key" in msg.lower()):
                if self._reload_key():      # .env dagi kalit almashtirilgan — yangisi bilan qayta urinamiz
                    continue
                raise LLMSetupError(f"Gemini kaliti noto'g'ri yoki ruxsat yo'q ({r.status_code}): {msg}. "
                                    "Kalitni aistudio.google.com da tekshirib, .env dagi GEMINI_API_KEY ni yangilang.",
                                    retry_after=300)
            if r.status_code == 404:
                raise LLMSetupError(f"Gemini modeli topilmadi: {model}. .env dagi RECRUITER_MODEL / "
                                    f"RECRUITER_FAST_MODEL ni tekshiring ({msg})", retry_after=300)
            raise LLMError(f"Gemini API xatosi ({r.status_code}): {msg}")
        raise LLMQuotaError("Gemini limiti: ko'p urinishdan keyin ham javob olinmadi.", retry_after=300, daily=False)

    @staticmethod
    def _candidate(data: dict) -> dict:
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "noma'lum")
            raise LLMError(f"Gemini so'rovni blokladi: {reason}")
        cand = cands[0]
        fr = cand.get("finishReason")
        if fr in BLOCKED:
            raise LLMError(f"Gemini xavfsizlik filtri javobni to'sdi ({fr})")
        if fr == "MAX_TOKENS":
            raise LLMError("Javob max_tokens chegarasida kesildi")
        return cand

    @staticmethod
    def _text(cand: dict) -> str:
        parts = (cand.get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

    def _body(self, system: str, messages: list[dict], max_tokens: int, effort: str = "high") -> dict:
        gen: dict = {"maxOutputTokens": max(max_tokens, 8192)}
        if THINKING_LEVEL.get(effort):
            gen["thinkingConfig"] = {"thinkingLevel": THINKING_LEVEL[effort]}
        return {"systemInstruction": {"parts": [{"text": system}]}, "contents": to_contents(messages),
                "safetySettings": SAFETY, "generationConfig": gen}

    # ---------------------------------------------------------------- ommaviy
    async def parse(self, *, model: str, system: str, messages: list[dict], schema: type[T], purpose: str,
                    max_tokens: int = 8000, effort: str = "high", fallback: str | None = None,
                    hedge: float | None = None) -> T:
        body = self._body(system, messages, max_tokens, effort)
        body["generationConfig"].update(responseMimeType="application/json",
                                        responseSchema=to_gemini_schema(schema.model_json_schema()))
        cand = self._candidate(await self._call(model, body, purpose, fallback, hedge))
        text = self._text(cand)
        try:
            return schema.model_validate_json(text)
        except ValidationError as e:
            fixed = repair_json(text)
            if fixed is not None and fixed != text:
                try:   # 2.5.0: ```json ... ``` yoki ortiqcha matn — tuzatib o'qiymiz, qayta (pullik) so'rov yubormaymiz
                    return schema.model_validate_json(fixed)
                except ValidationError:
                    pass
            raise SchemaError(f"Gemini javobi sxemaga mos kelmadi: {e}") from e

    async def text(self, *, model: str, system: str, messages: list[dict], purpose: str, max_tokens: int = 4000,
                   effort: str = "high", fallback: str | None = None) -> str:
        body = self._body(system, messages, max_tokens, effort)
        return self._text(self._candidate(await self._call(model, body, purpose, fallback)))

    async def run_tools(self, *, model: str, system: str, messages: list[dict], tools: list[dict],
                        handler: Callable[[str, dict], Awaitable[str]], purpose: str, max_iterations: int = 10,
                        effort: str = "high") -> str:
        # Bu yerda zaxira modelga o'tilmaydi: thoughtSignature'lar faqat o'z modelida haqiqiy
        body = self._body(system, messages, 16000, effort)
        body["tools"] = [{"functionDeclarations": tool_declarations(tools)}]
        body["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
        for _ in range(max_iterations):
            cand = self._candidate(await self._call(model, body, purpose))
            content = cand.get("content") or {"role": "model", "parts": []}
            calls = [p["functionCall"] for p in content.get("parts", []) if "functionCall" in p]
            if not calls:
                return self._text(cand)
            body["contents"].append(content)  # thoughtSignature'lar o'zgarishsiz qaytarilishi shart
            responses = []
            for call in calls:
                try:
                    out = await handler(call["name"], call.get("args") or {})
                    resp = {"result": out}
                except Exception as e:  # noqa: BLE001 — xatoni modelga qaytaramiz
                    log.exception("tool %s xatosi", call.get("name"))
                    resp = {"error": str(e)}
                fr = {"name": call["name"], "response": resp}
                if call.get("id"):
                    fr["id"] = call["id"]
                responses.append({"functionResponse": fr})
            body["contents"].append({"role": "user", "parts": responses})
        return "Amal juda ko'p qadam talab qildi — iltimos, so'rovni aniqroq yozing."


# ================================================================ kalit tekshiruvi
LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# Kalitga mavjud bo'lmasa, shu tartibda birinchi mavjud model tavsiya qilinadi
PREFERRED = {
    "model": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-2.5-flash"],
    "chat_model": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-3.8-flash"],
    "stt_model": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-3.8-flash"],
    "tts_model": ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-3.1-flash-tts-preview",
                  "gemini-2.5-flash-preview-tts"],
}


def classify_error(status: int | None, payload: Any = None, exc: BaseException | None = None) -> tuple[str, str]:
    """Google javobi yoki tarmoq xatosi → (kod, Google'ning o'z matni). Kodlar panelda tarjima qilinadi."""
    if exc is not None:
        text = f"{type(exc).__name__}: {exc}"[:400]
        low = text.lower()
        if isinstance(exc, httpx.TimeoutException):
            return "timeout", text
        if isinstance(exc, httpx.ProxyError) or "proxy" in low:
            return "proxy", text
        if "ssl" in low or "certificate" in low:
            return "ssl", text
        return "network", text
    err = (payload or {}).get("error", {}) if isinstance(payload, dict) else {}
    msg = str(err.get("message") or "")[:400]
    status_s = str(err.get("status") or "")
    reasons = " ".join(str(d.get("reason", "")) for d in err.get("details", []) if isinstance(d, dict))
    low = f"{msg} {status_s} {reasons}".lower()
    if "api_key_invalid" in low or "api key not valid" in low or "api key expired" in low or status == 401:
        return "invalid_key", msg
    if "location is not supported" in low or "user location" in low:
        return "region", msg
    if status == 429 or "resource_exhausted" in low:
        return "quota", msg
    if status == 403 or "permission_denied" in low or "service_disabled" in low:
        return "permission", msg
    if status == 404:
        return "not_found", msg
    if status and status >= 500:
        return "server", msg
    return "unknown", msg or f"HTTP {status}"


async def check_key(key: str, models: dict[str, str] | None = None,
                    transport: httpx.AsyncBaseTransport | None = None, ping: bool = True) -> dict:
    """Kalitni tanlangan modeldan mustaqil tekshiradi: avval models.list (eng yengil so'rov),
    so'ng (ixtiyoriy) suhbat modeliga 1 tokenlik so'rov. Natija: {ok, code, detail, models, check}.
    check — har bir sozlangan model kalit ro'yxatida bormi va bo'lmasa nima tavsiya qilinadi."""
    key = (key or "").strip()
    if not key:
        return {"ok": False, "code": "no_key", "detail": "", "models": [], "check": {}}
    names: list[str] = []
    async with httpx.AsyncClient(timeout=20, transport=transport) as cl:
        page = None
        try:
            for _ in range(5):
                params: dict[str, Any] = {"pageSize": 1000}
                if page:
                    params["pageToken"] = page
                r = await cl.get(LIST_URL, params=params, headers={"x-goog-api-key": key})
                try:
                    data = r.json()
                except ValueError:
                    data = {}
                if r.status_code != 200:
                    code, detail = classify_error(r.status_code, data)
                    return {"ok": False, "code": code, "detail": detail, "models": [], "check": {}}
                for m in data.get("models", []):
                    names.append(str(m.get("name", "")).removeprefix("models/"))
                page = data.get("nextPageToken")
                if not page:
                    break
        except httpx.HTTPError as e:
            code, detail = classify_error(None, exc=e)
            return {"ok": False, "code": code, "detail": detail, "models": [], "check": {}}
        avail = set(names)
        check: dict[str, dict] = {}
        for field, current in (models or {}).items():
            ok = bool(current) and current in avail
            suggest = None if ok else next((m for m in PREFERRED.get(field, []) if m in avail), None)
            check[field] = {"model": current, "ok": ok, "suggest": suggest}
        result = {"ok": True, "code": "ok", "detail": "", "models": sorted(n for n in avail if n.startswith("gemini")),
                  "check": check}
        chat = (models or {}).get("chat_model")
        if ping and chat and check.get("chat_model", {}).get("ok"):
            body = {"contents": [{"role": "user", "parts": [{"text": "Reply: OK"}]}],
                    "generationConfig": {"maxOutputTokens": 8}}
            try:
                r = await cl.post(API.format(model=chat), json=body, headers={"x-goog-api-key": key})
                if r.status_code != 200:
                    try:
                        data = r.json()
                    except ValueError:
                        data = {}
                    code, detail = classify_error(r.status_code, data)
                    result.update(ok=False, code=code, detail=detail, ping_model=chat)
            except httpx.HTTPError as e:
                code, detail = classify_error(None, exc=e)
                result.update(ok=False, code=code, detail=detail, ping_model=chat)
        return result
