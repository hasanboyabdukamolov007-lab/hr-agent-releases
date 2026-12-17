"""2.12.0: ElevenLabs API mijozi — ovozli agent, telefon raqami, qo'ng'iroqlar, matnni ovozga aylantirish.

Faqat rasmiy REST API (https://elevenlabs.io/docs/api-reference). Kalit — `xi-api-key` sarlavhasida, mijozning
o'z ElevenLabs hisobidan. Testlar uchun `transport` (httpx.MockTransport) beriladi — tarmoqqa chiqilmaydi.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

log = logging.getLogger("recruiter.phone")
BASE = "https://api.elevenlabs.io"
# Agent uchun ovoz modellari: faqat o'zbek tilini qo'llaydiganlari (ElevenLabs «Models» sahifasi, 2026-12-17)
AGENT_TTS_MODELS = ("eleven_v4_turbo", "eleven_v4", "eleven_v3_conversational")
VOICE_TTS_MODEL = "eleven_v3"          # ovozli xabarlar (bitta matn → audio) uchun; o'zbek tili bor


class PhoneError(Exception):
    """Panelga «ph_<kod>: tafsilot» bo'lib boradi."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _detail(r: httpx.Response) -> str:
    """ElevenLabs xato javobidan qisqa, xavfsiz matn (kalit va uzun JSON panelga chiqmaydi)."""
    try:
        d = r.json().get("detail")
    except (ValueError, AttributeError):
        return ""
    if isinstance(d, dict):
        msg = d.get("message") or d.get("status") or ""
    elif isinstance(d, list) and d:
        first = d[0] if isinstance(d[0], dict) else {}
        loc = ".".join(str(x) for x in first.get("loc", [])[-2:])
        msg = f"{loc} {first.get('msg', '')}".strip()
    else:
        msg = str(d or "")
    return " ".join(str(msg).split())[:200]


class ElevenClient:
    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 30):
        if not api_key:
            raise PhoneError("no_key")
        self.api_key = api_key
        self.transport = transport
        self.timeout = timeout

    async def _req(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
                   raw: bool = False) -> Any:
        try:
            async with httpx.AsyncClient(base_url=BASE, transport=self.transport,
                                         timeout=httpx.Timeout(self.timeout, connect=10)) as c:
                r = await c.request(method, path, json=json, params=params, headers={"xi-api-key": self.api_key})
        except httpx.HTTPError as e:
            raise PhoneError("network", type(e).__name__) from e
        if r.status_code >= 400:
            code = {401: "bad_key", 403: "no_permission", 404: "not_found", 409: "conflict", 422: "invalid",
                    429: "rate_limited"}.get(r.status_code, "server" if r.status_code >= 500 else "failed")
            raise PhoneError(code, _detail(r))
        if raw:
            return r.content
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError:
            return {}

    # ------------------------------------------------------------------ hisob va ovozlar
    async def subscription(self) -> dict:
        d = await self._req("GET", "/v1/user/subscription")
        return {k: d.get(k) for k in ("tier", "status", "character_count", "character_limit",
                                      "next_character_count_reset_unix")}

    async def voices(self, search: str = "", page_size: int = 50) -> list[dict]:
        params = {"page_size": max(1, min(page_size, 100))}
        if search:
            params["search"] = search[:60]
        d = await self._req("GET", "/v2/voices", params=params)
        out = []
        for v in d.get("voices") or []:
            langs = sorted({str(x.get("language") or "") for x in v.get("verified_languages") or [] if x.get("language")})
            labels = v.get("labels") or {}
            out.append({"voice_id": str(v.get("voice_id") or ""), "name": str(v.get("name") or "")[:80],
                        "category": str(v.get("category") or ""), "languages": langs[:12],
                        "gender": str(labels.get("gender") or ""), "accent": str(labels.get("accent") or ""),
                        "preview_url": str(v.get("preview_url") or "")})
        return [v for v in out if v["voice_id"]]

    async def tts(self, voice_id: str, text: str, model_id: str = VOICE_TTS_MODEL, language: str = "") -> bytes:
        """Matn → 24 kHz 16-bit mono PCM."""
        body: dict[str, Any] = {"text": text, "model_id": model_id}
        if language:
            body["language_code"] = language
        return await self._req("POST", f"/v1/text-to-speech/{voice_id}", json=body,
                               params={"output_format": "pcm_24000"}, raw=True)

    # ------------------------------------------------------------------ agent
    async def create_agent(self, payload: dict) -> str:
        d = await self._req("POST", "/v1/convai/agents/create", json=payload)
        aid = str(d.get("agent_id") or "")
        if not aid:
            raise PhoneError("failed", "agent_id")
        return aid

    async def update_agent(self, agent_id: str, payload: dict) -> None:
        await self._req("PATCH", f"/v1/convai/agents/{agent_id}", json=payload)

    # ------------------------------------------------------------------ raqam
    async def import_number(self, payload: dict) -> str:
        d = await self._req("POST", "/v1/convai/phone-numbers", json=payload)
        pid = str(d.get("phone_number_id") or "")
        if not pid:
            raise PhoneError("failed", "phone_number_id")
        return pid

    async def update_number(self, number_id: str, payload: dict) -> None:
        await self._req("PATCH", f"/v1/convai/phone-numbers/{number_id}", json=payload)

    async def delete_number(self, number_id: str) -> None:
        await self._req("DELETE", f"/v1/convai/phone-numbers/{number_id}")

    # ------------------------------------------------------------------ qo'ng'iroqlar
    async def outbound(self, provider: str, payload: dict) -> dict:
        path = "/v1/convai/twilio/outbound-call" if provider == "twilio" else "/v1/convai/sip-trunk/outbound-call"
        d = await self._req("POST", path, json=payload)
        if d.get("success") is False:
            raise PhoneError("call_failed", " ".join(str(d.get("message") or "").split())[:200])
        return {"conversation_id": str(d.get("conversation_id") or ""),
                "call_id": str(d.get("callSid") or d.get("sip_call_id") or "")}

    async def list_conversations(self, agent_id: str, after_unix: int = 0, cursor: str = "",
                                 page_size: int = 50) -> dict:
        params: dict[str, Any] = {"agent_id": agent_id, "page_size": page_size}
        if after_unix:
            params["call_start_after_unix"] = int(after_unix)
        if cursor:
            params["cursor"] = cursor
        d = await self._req("GET", "/v1/convai/conversations", params=params)
        return {"items": list(d.get("conversations") or []), "has_more": bool(d.get("has_more")),
                "cursor": str(d.get("next_cursor") or "")}

    async def get_conversation(self, conversation_id: str) -> dict:
        return await self._req("GET", f"/v1/convai/conversations/{conversation_id}")
