"""2.12.0: ElevenLabs API mijozi — ovozli agent, telefon raqami, qo'ng'iroqlar, matnni ovozga aylantirish.

Faqat rasmiy REST API (https://elevenlabs.io/docs/api-reference). Kalit — `xi-api-key` sarlavhasida, mijozning
o'z ElevenLabs hisobidan. Testlar uchun `transport` (httpx.MockTransport) beriladi — tarmoqqa chiqilmaydi.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

log = logging.getLogger("recruiter.phone")
BASE = "https://api.elevenlabs.io"
# Agent uchun ovoz modellari: faqat o'zbek tilini qo'llaydiganlari (ElevenLabs «Models» sahifasi, 2026-12-17)
AGENT_TTS_MODELS = ("eleven_v4_turbo", "eleven_v4", "eleven_v3_conversational")
VOICE_TTS_MODEL = "eleven_v3"          # ovozli xabarlar (bitta matn → audio) uchun; o'zbek tili bor
SPEED_RANGE = (0.7, 1.2)               # ElevenLabs voice_settings.speed chegarasi (rasmiy yordam sahifasi)


def _with_speed(body: dict, speed: float) -> None:
    """3.13.0: tezlik 1 dan farq qilsa — voice_settings.speed (chegaradan chiqmaydi)."""
    try:
        sp = float(speed)
    except (TypeError, ValueError):
        return
    if abs(sp - 1.0) > 1e-3:
        body["voice_settings"] = {"speed": round(min(SPEED_RANGE[1], max(SPEED_RANGE[0], sp)), 2)}


# 3.10.1: ElevenLabs kalitining ruxsatlari — ichki nom → kalit sahifasidagi qator (rahbar aynan shuni yoqadi)
PERMISSIONS = {
    "text_to_speech": "Text to Speech — Access",
    "voices_read": "Voices — Read",
    "voices_write": "Voices — Write",
    "convai_read": "ElevenAgents — Read",
    "convai_write": "ElevenAgents — Write",
    "user_read": "User — Read",
    "models_read": "Models — Access",
}
# Kalitni tekshirishda sinab ko'riladigan ruxsatlar (dastur shulardan foydalanadi)
NEEDED = ("text_to_speech", "voices_read", "convai_write", "user_read", "models_read")
PROBE_ID = "hr-agent-permission-check"     # mavjud bo'lmagan ovoz/agent — hech narsa yaratilmaydi, kredit sarflanmaydi


def perm_label(name: str) -> str:
    return PERMISSIONS.get(name, name)


def _path_perm(method: str, path: str) -> str:
    """Xato javobida ruxsat nomi bo'lmasa — so'rov yo'lidan qaysi ruxsat kerakligini aniqlaymiz."""
    if path.startswith("/v1/text-to-speech"):
        return "text_to_speech"
    if path.startswith(("/v2/voices", "/v1/voices")):
        return "voices_read" if method == "GET" else "voices_write"
    if path.startswith("/v1/convai"):
        return "convai_read" if method == "GET" else "convai_write"
    if path.startswith("/v1/user"):
        return "user_read"
    if path.startswith("/v1/models"):
        return "models_read"
    return ""


def _missing_perm(r: httpx.Response) -> str | None:
    """401/403 javobida «kalitda ruxsat yo'q» bo'lsa — ruxsat nomi ('' — nomi aytilmagan), aks holda None.
    ElevenLabs: {"detail": {"status": "missing_permissions", "message": "...missing the permission voices_read..."}}"""
    try:
        d = r.json().get("detail")
    except (ValueError, AttributeError):
        return None
    if isinstance(d, dict):
        status, msg = str(d.get("status") or ""), str(d.get("message") or "")
    else:
        status, msg = "", str(d or "")
    low = f"{status} {msg}".lower()
    if "missing_permission" not in low and "missing the permission" not in low and "permission" not in low:
        return None
    m = re.search(r"permissions?\s+['\"`]?([a-z][a-z0-9_]{2,40})", msg)
    name = m.group(1) if m else ""
    return "" if name in ("to", "for", "required", "missing") else name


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


def _raise_for(r: httpx.Response, method: str, path: str) -> None:
    if r.status_code in (401, 403):
        perm = _missing_perm(r)
        if perm is not None:      # kalit to'g'ri, faqat ruxsat yoqilmagan — «kalit noto'g'ri» demaymiz
            raise PhoneError("no_permission", perm_label(perm or _path_perm(method, path)))
    if r.status_code >= 400:
        code = {401: "bad_key", 403: "no_permission", 404: "not_found", 409: "conflict", 422: "invalid",
                429: "rate_limited"}.get(r.status_code, "server" if r.status_code >= 500 else "failed")
        raise PhoneError(code, _detail(r))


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
        _raise_for(r, method, path)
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

    async def check_permissions(self) -> tuple[dict, list[str]]:
        """3.10.1: kalit kerakli ruxsatlarga egami — (hisob, yetishmagan ruxsatlar). Hech narsa yaratmaydi va
        kredit sarflamaydi: mavjud bo'lmagan ovoz/agentga so'rov yuboriladi, ruxsat bo'lsa ElevenLabs «topilmadi» deydi."""
        probes = {
            "user_read": ("GET", "/v1/user/subscription", None, None),
            "voices_read": ("GET", "/v2/voices", None, {"page_size": 1}),
            "models_read": ("GET", "/v1/models", None, None),
            "text_to_speech": ("POST", f"/v1/text-to-speech/{PROBE_ID}", {"text": ""}, None),
            "convai_write": ("PATCH", f"/v1/convai/agents/{PROBE_ID}", {}, None),
        }

        async def one(method, path, body, params):
            try:
                return await self._req(method, path, json=body, params=params, raw=method == "POST"), None
            except PhoneError as e:
                return None, e

        names = [n for n in NEEDED if n in probes]
        res = await asyncio.gather(*(one(*probes[n]) for n in names))
        missing, bad, account = [], 0, {}
        for n, (data, err) in zip(names, res):
            if err is None:
                if n == "user_read" and isinstance(data, dict):
                    account = {k: data.get(k) for k in ("tier", "status", "character_count", "character_limit",
                                                        "next_character_count_reset_unix")}
                continue
            if err.code == "no_permission":
                missing.append(perm_label(n))
            elif err.code == "bad_key":
                bad += 1
            elif err.code in ("network", "server", "rate_limited"):
                raise err
            # not_found / invalid / failed — ruxsat bor, faqat sinov obyekti yo'q
        if bad == len(names):
            raise PhoneError("bad_key", "")
        return account, missing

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

    async def tts(self, voice_id: str, text: str, model_id: str = VOICE_TTS_MODEL, language: str = "",
                  speed: float = 1.0) -> bytes:
        """Matn → 24 kHz 16-bit mono PCM. speed — 3.13.0: gapirish tezligi (ElevenLabs: 0.7–1.2)."""
        body: dict[str, Any] = {"text": text, "model_id": model_id}
        if language:
            body["language_code"] = language
        _with_speed(body, speed)
        return await self._req("POST", f"/v1/text-to-speech/{voice_id}", json=body,
                               params={"output_format": "pcm_24000"}, raw=True)

    async def tts_stream(self, voice_id: str, text: str, model_id: str = AGENT_TTS_MODELS[0], speed: float = 1.0):
        """3.11.0: matn → 24 kHz 16-bit mono PCM bo'laklari, kelishi bilan (jonli qo'ng'iroqda tez javob uchun)."""
        path = f"/v1/text-to-speech/{voice_id}/stream"
        body: dict[str, Any] = {"text": text, "model_id": model_id}
        _with_speed(body, speed)
        try:
            async with httpx.AsyncClient(base_url=BASE, transport=self.transport,
                                         timeout=httpx.Timeout(self.timeout, connect=10)) as c:
                async with c.stream("POST", path, json=body, params={"output_format": "pcm_24000"},
                                    headers={"xi-api-key": self.api_key}) as r:
                    if r.status_code >= 400:
                        await r.aread()
                        _raise_for(r, "POST", path)
                    async for chunk in r.aiter_bytes():
                        if chunk:
                            yield chunk
        except httpx.HTTPError as e:
            raise PhoneError("network", type(e).__name__) from e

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
