"""2.10.0: «Konnektorlar» API'si — MCP serverlarni ulash, asboblar qoidalari va rahbar tasdig'i navbati.

Barcha amallar faqat admin uchun (konnektor kompaniya ma'lumotiga yo'l ochadi).
OAuth qaytish manzili (`/api/connectors/oauth/callback`) seanssiz ishlaydi: tashqi saytdan qaytishda
`samesite=strict` cookie yuborilmaydi. Shuning uchun u faqat panel o'zi bergan, 10 daqiqa amal qiladigan,
bir martalik `state` bilan ishlaydi.
"""
from __future__ import annotations

import html
import time
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from ..computer.deliver import SEND_EXT, DeliveryError, can_deliver
from ..connectors import ConnectorError
from ..connectors.catalog import BY_SLUG, CHECKED, localized

CALLBACK = "/api/connectors/oauth/callback"
_STATES: dict[str, tuple[str, float]] = {}       # OAuth state → (ish joyi, muddati)


class ConnectorIn(BaseModel):
    name: str = Field(default="", max_length=80)
    template: str = Field(default="custom", max_length=40)
    url: str = Field(default="", max_length=2000)
    auth: str = Field(default="token", max_length=20)
    header_name: str = Field(default="", max_length=64)
    secret: str = Field(default="", max_length=8000)
    client_id: str = Field(default="", max_length=2000)
    client_secret: str = Field(default="", max_length=2000)


class ConnectorPatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    url: str | None = Field(default=None, max_length=2000)
    auth: str | None = Field(default=None, max_length=20)
    header_name: str | None = Field(default=None, max_length=64)
    secret: str = Field(default="", max_length=8000)
    client_id: str = Field(default="", max_length=2000)
    client_secret: str = Field(default="", max_length=2000)
    enabled: bool | None = None


class DesignSendIn(BaseModel):
    name: str = Field(max_length=200)
    caption: str = Field(default="", max_length=2000)
    again: bool = False


class RulesIn(BaseModel):
    rules: dict[str, dict[str, Any]] = Field(default_factory=dict, max_length=300)


def _err(e: ConnectorError) -> HTTPException:
    return HTTPException(404 if e.code == "not_found" else 400,
                         f"conn_{e.code}" + (f": {e.detail}" if e.detail else ""))


def _derr(e: DeliveryError) -> HTTPException:
    return HTTPException(404 if e.code in ("not_found", "bad_file", "gone") else 400,
                         f"ds_{e.code}" + (f": {e.detail}" if e.detail else ""))


def redirect_uri(request: Request) -> str:
    return str(request.base_url).rstrip("/") + CALLBACK


def _page(ok: bool, text: str) -> HTMLResponse:
    color = "#1a7f37" if ok else "#b42318"
    body = (f"<!doctype html><meta charset='utf-8'><title>HR-Agent</title>"
            f"<body style='font:16px system-ui;padding:40px;text-align:center'>"
            f"<h2 style='color:{color}'>{'✓' if ok else '✗'} {html.escape(text)}</h2>"
            "<p>Bu oynani yopishingiz mumkin. · Это окно можно закрыть. · You can close this window.</p>"
            "<script>try{window.opener&&window.opener.postMessage('hr-connector-done','*')}catch(e){}</script>")
    return HTMLResponse(body, status_code=200 if ok else 400,
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable, runtime_get: Callable) -> None:

    def book(agent):
        return agent.rec.connectors

    def role_slugs(agent) -> set[str]:
        return set(agent.rec.roles.all())

    @app.get("/api/connectors")
    def connectors_list(request: Request, lang: str = "uz", user: dict = Depends(admin_only),
                        agent=Depends(agent_of)) -> dict:
        rec = agent.rec
        roles = [{"slug": s, "title": r.title(lang), "enabled": s in set(rec.roles.enabled_slugs()), "hr": r.hr}
                 for s, r in rec.roles.all().items()]
        return {"templates": localized(lang), "checked": CHECKED, "connectors": book(agent).list(), "roles": roles,
                "redirect_uri": redirect_uri(request), "pending": len(book(agent).calls(status="pending"))}

    @app.post("/api/connectors")
    def connector_create(body: ConnectorIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        tpl = BY_SLUG.get(body.template, {})
        try:
            return book(agent).create(name=body.name or tpl.get("name", ""), url=body.url or tpl.get("url", ""),
                                      auth=body.auth if body.template in ("custom", "") or not tpl else tpl["auth"],
                                      template=body.template, header_name=body.header_name, secret=body.secret,
                                      client_id=body.client_id, client_secret=body.client_secret)
        except ConnectorError as e:
            raise _err(e) from e

    @app.put("/api/connectors/{cid}")
    def connector_update(cid: int, body: ConnectorPatch, user: dict = Depends(admin_only),
                         agent=Depends(agent_of)) -> dict:
        fields = {k: v for k, v in body.model_dump().items() if v is not None}
        try:
            return book(agent).update(cid, **fields)
        except ConnectorError as e:
            raise _err(e) from e

    @app.delete("/api/connectors/{cid}")
    def connector_delete(cid: int, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            book(agent).delete(cid)
        except ConnectorError as e:
            raise _err(e) from e
        return {"ok": True}

    @app.post("/api/connectors/{cid}/disconnect")
    def connector_disconnect(cid: int, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            return book(agent).disconnect(cid)
        except ConnectorError as e:
            raise _err(e) from e

    @app.post("/api/connectors/{cid}/sync")
    async def connector_sync(cid: int, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            return await book(agent).sync(cid)
        except ConnectorError as e:
            raise _err(e) from e

    @app.put("/api/connectors/{cid}/rules")
    def connector_rules(cid: int, body: RulesIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            return book(agent).set_rules(cid, body.rules, role_slugs(agent))
        except ConnectorError as e:
            raise _err(e) from e

    @app.post("/api/connectors/{cid}/oauth")
    async def connector_oauth(cid: int, request: Request, user: dict = Depends(admin_only),
                              agent=Depends(agent_of)) -> dict:
        try:
            url, state = await book(agent).oauth_start(cid, redirect_uri(request))
        except ConnectorError as e:
            raise _err(e) from e
        now = time.time()
        for k in [k for k, (_, exp) in _STATES.items() if exp < now]:
            _STATES.pop(k, None)
        _STATES[state] = (agent.workspace, now + 600)
        return {"url": url}

    @app.get(CALLBACK, include_in_schema=False)
    async def connector_oauth_callback(state: str = "", code: str = "", error: str = "") -> HTMLResponse:
        ws, exp = _STATES.pop(state, ("", 0.0))
        if not ws or exp < time.time():
            return _page(False, "Havola eskirgan — panelda «Ulash» ni qayta bosing.")
        agent = await runtime_get(ws)
        if error or not code:
            agent.rec.connectors.oauth_cancel(state)
            return _page(False, "Kirish bekor qilindi.")
        try:
            c = await agent.rec.connectors.oauth_finish(state, code)
        except ConnectorError as e:
            return _page(False, f"Ulanmadi ({e.code}).")
        return _page(True, f"{c['name']}: ulandi.")

    # ------------------------------------------------------------------ tasdiq navbati
    @app.get("/api/connector-calls")
    def calls_list(status: str | None = None, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        calls = book(agent).calls(status=status or None, limit=200)
        for c in calls:   # 3.9.1: tayyor maketni mijozga yuborish tugmasi
            c["deliver"] = can_deliver(c)
        return {"calls": calls}

    # ------------------------------------------------------------------ 3.9.1: maketni mijozga yuborish
    @app.get("/api/connector-calls/{call_id}/design")
    def design_files(call_id: int, lang: str = "uz", user: dict = Depends(admin_only),
                     agent=Depends(agent_of)) -> dict:
        try:
            return agent.rec.design_delivery.files(call_id, lang)
        except DeliveryError as e:
            raise _derr(e) from e

    @app.get("/api/connector-calls/{call_id}/design/file")
    def design_file(call_id: int, name: str, user: dict = Depends(admin_only), agent=Depends(agent_of)):
        try:
            p = agent.rec.design_delivery.path(call_id, name)
        except DeliveryError as e:
            raise _derr(e) from e
        media = {"image": "image/png" if p.suffix.lower() == ".png" else "image/jpeg",
                 "pdf": "application/pdf"}[SEND_EXT[p.suffix.lower()]]
        return FileResponse(p, media_type=media, headers={"Cache-Control": "no-store",
                                                          "Content-Disposition": "inline",
                                                          "X-Content-Type-Options": "nosniff"})

    @app.post("/api/connector-calls/{call_id}/design/send")
    async def design_send(call_id: int, body: DesignSendIn, user: dict = Depends(admin_only),
                          agent=Depends(agent_of)) -> dict:
        try:
            return await agent.rec.design_delivery.send(call_id, body.name, body.caption, again=body.again,
                                                        by=user.get("username") or str(user.get("id")))
        except DeliveryError as e:
            raise _derr(e) from e

    @app.post("/api/connector-calls/{call_id}/approve")
    async def call_approve(call_id: int, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            res = await book(agent).approve(call_id, user.get("username") or str(user.get("id")))
        except ConnectorError as e:
            raise _err(e) from e
        agent.rec.role_agent.tool_decided(res)
        res["deliver"] = can_deliver(res)   # 3.9.1: tayyor maket — panel darhol «Mijozga yuborish» oynasini ochadi
        return res

    @app.post("/api/connector-calls/{call_id}/deny")
    def call_deny(call_id: int, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            res = book(agent).deny(call_id, user.get("username") or str(user.get("id")))
        except ConnectorError as e:
            raise _err(e) from e
        agent.rec.role_agent.tool_decided(res)
        return res
