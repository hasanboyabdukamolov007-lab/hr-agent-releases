"""2.12.0: «Qo'ng'iroqlar» API'si — ElevenLabs kaliti, agent, raqam, chiquvchi qo'ng'iroq, natijalar.

Hammasi faqat admin uchun. Tashqaridan faqat bitta manzil ochiq:
  • `/phone-hook/<ish joyi>/<kalit>` — ElevenLabs post-call webhook (ixtiyoriy). Har so'rov imzosi
    (`ElevenLabs-Signature`) panelga kiritilgan sir bilan tekshiriladi; `<kalit>` — tasodifiy.
Xatolar `ph_<kod>: tafsilot` ko'rinishida qaytadi, panel ularni tarjima qiladi.
"""
from __future__ import annotations

import hmac
import logging
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from ..phone import PhoneError, service
from ..phone.eleven import AGENT_TTS_MODELS
from . import billing_api
from .channels_api import MAX_HOOK_BODY, _client_ip, public_base

log = logging.getLogger("recruiter.web.phone")


class KeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=300)


class SettingsIn(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict, max_length=30)


class NumberIn(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict, max_length=30)


class CallIn(BaseModel):
    to: str = Field(min_length=3, max_length=40)
    purpose: str = Field(default="", max_length=300)
    name: str = Field(default="", max_length=80)


class ConsentIn(BaseModel):
    phone: str = Field(min_length=3, max_length=40)
    allowed: bool
    note: str = Field(default="", max_length=200)


class PreviewIn(BaseModel):
    voice_id: str = Field(min_length=1, max_length=64)
    lang: str = Field(default="", max_length=8)


class WebhookIn(BaseModel):
    secret: str = Field(default="", max_length=200)


def _err(e: PhoneError) -> HTTPException:
    return HTTPException(404 if e.code == "not_found" else 400, f"ph_{e.code}" + (f": {e.detail}" if e.detail else ""))


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable, runtime_get: Callable,
             workspaces: Callable[[], list[str]]) -> None:

    def svc_of(agent):
        return service(agent.rec)

    def hook_url(request: Request, svc, ws: str) -> str:
        return f"{public_base(request)}/phone-hook/{ws}/{svc.book.hook_token()}"

    def view(request: Request, svc, ws: str, lang: str = "") -> dict:
        out = svc.status()
        out["hook_url"] = hook_url(request, svc, ws)
        out["tts_models"] = list(AGENT_TTS_MODELS)
        if lang:
            from ..phone.guides import localized
            out["guides"] = localized(lang[:8])
        return out

    async def resync(svc) -> str:
        """Sozlama o'zgargach agentni darhol yangilaydi. Xato bo'lsa — matnini qaytaradi (sozlama baribir saqlangan)."""
        if not svc.book.api_key():
            return ""
        try:
            if svc.book.state().get("agent_id") and not svc.paused:
                await svc.sync_agent()
            await svc.reconcile()
        except PhoneError as e:
            svc._fail(e)
            return f"ph_{e.code}"
        return ""

    # ------------------------------------------------------------------ holat va yo'riqnoma
    @app.get("/api/phone")
    def phone_status(request: Request, lang: str = "uz", user: dict = Depends(admin_only),
                     agent=Depends(agent_of)) -> dict:
        return view(request, svc_of(agent), user["workspace"], lang)

    # ------------------------------------------------------------------ kalit
    @app.put("/api/phone/key")
    async def phone_key(body: KeyIn, request: Request, user: dict = Depends(admin_only),
                        agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        try:
            await svc.save_key(body.key)
        except PhoneError as e:
            raise _err(e) from e
        agent.rec.db.log(None, "phone_key", "saved")
        return view(request, svc, user["workspace"])

    @app.delete("/api/phone/key")
    def phone_key_forget(request: Request, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        svc.forget_key()
        agent.rec.db.log(None, "phone_key", "forgotten")
        return view(request, svc, user["workspace"])

    # ------------------------------------------------------------------ ovozlar
    @app.get("/api/phone/voices")
    async def phone_voices(search: str = "", user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        try:
            return {"voices": await svc.client().voices(search[:60])}
        except PhoneError as e:
            raise _err(e) from e

    @app.post("/api/phone/voice-preview")
    async def phone_voice_preview(body: PreviewIn, user: dict = Depends(admin_only),
                                  agent=Depends(agent_of)) -> Response:
        svc = svc_of(agent)
        if not body.voice_id.isalnum():
            raise HTTPException(400, "ph_invalid: voice_id")
        try:
            wav = await svc.voice_preview(body.voice_id, body.lang)
        except PhoneError as e:
            raise _err(e) from e
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ sozlamalar
    @app.put("/api/phone/settings")
    async def phone_settings(body: SettingsIn, request: Request, user: dict = Depends(admin_only),
                             agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        try:
            svc.book.save_settings(body.fields)
        except PhoneError as e:
            raise _err(e) from e
        warn = await resync(svc)
        out = view(request, svc, user["workspace"])
        out["warning"] = warn
        return out

    # ------------------------------------------------------------------ raqam
    @app.post("/api/phone/number")
    async def phone_number(body: NumberIn, request: Request, user: dict = Depends(admin_only),
                           agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        if svc.paused:
            raise HTTPException(400, "ph_paused")
        billing_api.check_phone_allowed()       # 2.14.0: telefon tarifga kiradimi
        try:
            await svc.connect_number(body.fields)
        except PhoneError as e:
            svc._fail(e)
            raise _err(e) from e
        return view(request, svc, user["workspace"])

    @app.delete("/api/phone/number")
    async def phone_number_off(request: Request, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        try:
            await svc.disconnect_number()
        except PhoneError as e:
            raise _err(e) from e
        return view(request, svc, user["workspace"])

    # ------------------------------------------------------------------ chiquvchi qo'ng'iroq
    @app.post("/api/phone/call")
    async def phone_call(body: CallIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        billing_api.check_phone_allowed()
        try:
            rec = await svc.call(body.to, body.purpose, body.name, by=str(user.get("username") or "admin"))
        except PhoneError as e:
            if e.code not in ("paused", "outbound_off", "no_key", "no_number", "off_hours", "daily_limit",
                              "bad_number", "do_not_call", "no_consent"):
                svc._fail(e)
            raise _err(e) from e
        return {"call": rec}

    # ------------------------------------------------------------------ ruxsatlar (rozilik / «qo'ng'iroq qilmang»)
    @app.get("/api/phone/consents")
    def phone_consents(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        return {"consents": svc_of(agent).book.consents()}

    @app.put("/api/phone/consents")
    def phone_consent_set(body: ConsentIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        from ..textutil import normalize_phone
        svc = svc_of(agent)
        number = normalize_phone(body.phone, agent.rec.view.company.phone_country_code)
        if not number:
            raise HTTPException(400, f"ph_bad_number: {body.phone[:20]}")
        try:
            svc.book.set_consent(number, body.allowed, body.note)
        except PhoneError as e:
            raise _err(e) from e
        agent.rec.db.log(None, "phone_consent", f"{number} {'yes' if body.allowed else 'no'}")
        return {"consents": svc.book.consents()}

    @app.delete("/api/phone/consents/{phone}")
    def phone_consent_drop(phone: str, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        svc = svc_of(agent)
        svc.book.drop_consent(phone[:40])
        return {"consents": svc.book.consents()}

    # ------------------------------------------------------------------ qo'ng'iroqlar tarixi
    @app.get("/api/phone/calls")
    def phone_calls(direction: str = "", limit: int = 100, user: dict = Depends(admin_only),
                    agent=Depends(agent_of)) -> dict:
        if direction not in ("", "inbound", "outbound"):
            raise HTTPException(400, "ph_invalid: direction")
        svc = svc_of(agent)
        return {"calls": svc.book.calls(max(1, min(int(limit), 500)), direction), "today": svc.today_outbound()}

    @app.get("/api/phone/calls/{call_id}")
    def phone_call_detail(call_id: int, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        rec = svc_of(agent).book.call_by_id(call_id)
        if rec is None:
            raise HTTPException(404, "ph_not_found")
        return {"call": rec}

    @app.post("/api/phone/sync")
    async def phone_sync(request: Request, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        """«Hozir yangilash»: agentni majburan yangilaydi va yakunlangan qo'ng'iroqlarni o'qiydi."""
        svc = svc_of(agent)
        if not svc.book.api_key():
            raise HTTPException(400, "ph_no_key")
        if svc.paused:
            raise HTTPException(400, "ph_paused")
        try:
            await svc.sync_agent(force=True)
            await svc.reconcile()
            n = await svc.poll()
        except PhoneError as e:
            svc._fail(e)
            raise _err(e) from e
        out = view(request, svc, user["workspace"])
        out["processed"] = n
        return out

    @app.put("/api/phone/webhook")
    def phone_webhook_secret(body: WebhookIn, request: Request, user: dict = Depends(admin_only),
                             agent=Depends(agent_of)) -> dict:
        secret = body.secret.strip()
        if secret and (len(secret) < 16 or any(c.isspace() for c in secret)):
            raise HTTPException(400, "ph_invalid: secret")
        svc = svc_of(agent)
        svc.book.set_secret(webhook_secret=secret)      # bo'sh qiymat sirni o'chiradi
        agent.rec.db.log(None, "phone_webhook", "on" if secret else "off")
        return view(request, svc, user["workspace"])

    # ------------------------------------------------------------------ tashqi: ElevenLabs webhook
    @app.post("/phone-hook/{ws}/{token}", include_in_schema=False)
    async def phone_hook(ws: str, token: str, request: Request) -> Response:
        if ws not in workspaces():
            raise HTTPException(404, "not_found")
        agent = await runtime_get(ws)
        svc = service(agent.rec)
        if not hmac.compare_digest(token.encode(), svc.book.hook_token().encode()):
            raise HTTPException(404, "not_found")
        body = await request.body()
        if len(body) > MAX_HOOK_BODY * 5:      # to'liq yozuv bilan keladi — chegara kattaroq
            raise HTTPException(413, "too_large")
        try:
            kind = await svc.handle_webhook(body, request.headers.get("elevenlabs-signature", ""))
        except PhoneError as e:
            if e.code in ("bad_signature", "webhook_off"):
                log.warning("[%s] telefon webhook: %s (%s)", ws, e.code, _client_ip(request))
                raise HTTPException(401, e.code) from e
            return PlainTextResponse("ok")
        return PlainTextResponse(kind)
