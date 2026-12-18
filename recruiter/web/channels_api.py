"""2.11.0: «Kanallar» API'si va tashqaridan keladigan so'rovlar.

Panel qismi (`/api/inbox…`, `/api/tunnel…`) — faqat admin. Tashqi qism seanssiz ishlaydi, lekin faqat:
  • `/hook/<ish joyi>/<kalit>/<kanal>` — Meta (WhatsApp/Instagram/Messenger) webhook: GET tasdiqlash, POST xabarlar
    (har POST imzosi ilova siri bilan tekshiriladi);
  • `/w/<ish joyi>/<kalit>/…` — sayt chati (faqat panelda ko'rsatilgan saytlardan).
`<kalit>` — tasodifiy, panelda yangilash mumkin. Tunnel orqali kelgan boshqa har qanday so'rov 404 oladi
(`public_gate`): panel internetga ochilib qolmaydi.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from ..channels.base import KINDS, NEEDS_PUBLIC, ChannelError
from ..channels.hub import KIND_TITLES
from ..channels.tunnel import TUNNEL
from . import billing_api
from .connectors_api import _page

log = logging.getLogger("recruiter.web.channels")
YT_CALLBACK = "/api/inbox/youtube/callback"
_YT_STATES: dict[str, tuple[str, float]] = {}       # OAuth state → (ish joyi, muddati)
_BG: set[asyncio.Task] = set()                      # fondagi ishlov (GC yig'ib ketmasin)
PUBLIC_PREFIXES = ("/hook/", "/w/", "/phone-hook/", "/f/")   # 3.6.0: /f/ — onlayn anketa
MAX_HOOK_BODY = 1_000_000


class ChannelIn(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict, max_length=40)


class EnableIn(BaseModel):
    enabled: bool


class TunnelIn(BaseModel):
    mode: str | None = Field(default=None, max_length=10)
    public_url: str | None = Field(default=None, max_length=300)
    token: str | None = Field(default=None, max_length=2000)


def _err(e: ChannelError) -> HTTPException:
    return HTTPException(404 if e.code == "not_found" else 400, f"ch_{e.code}" + (f": {e.detail}" if e.detail else ""))


# ---------------------------------------------------------------------- tashqi so'rovlar darvozasi
def is_public(request: Request) -> bool:
    """So'rov internetdan (tunnel orqali) keldimi. LAN/127.0.0.1 dan kelganlar — yo'q."""
    h = request.headers
    if h.get("cf-ray") or h.get("cf-connecting-ip") or h.get("cdn-loop", "").startswith("cloudflare"):
        return True
    host = (h.get("host") or "").split(":")[0].lower()
    if host.endswith(".trycloudflare.com"):
        return True
    own = TUNNEL.public_host()
    return bool(own) and host == own


LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


def same_pc(request: Request) -> bool:
    """3.9.2: panel dastur o'rnatilgan kompyuterning o'zida ochilganmi (127.0.0.1, tunnel emas).
    Faqat shunda server shu kompyuterda ilova/brauzer ochishi mumkin."""
    host = request.client.host if request.client else ""
    return host in LOOPBACK and not is_public(request)


def public_allowed(path: str) -> bool:
    return path.startswith(PUBLIC_PREFIXES)


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _BG.add(t)
    t.add_done_callback(_BG.discard)


def _client_ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "") or "?")[:64]


def public_base(request: Request) -> str:
    base = TUNNEL.public_base()
    return base or str(request.base_url).rstrip("/")


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable, runtime_get: Callable,
             workspaces: Callable[[], list[str]]) -> None:

    def hub_of(agent):
        # Agent hali ishga tushmagan bo'lsa ham sozlamalarni saqlash mumkin; start() shu markazni ishlatadi.
        if agent.hub is None:
            from ..channels.hub import ChannelHub
            agent.hub = ChannelHub(agent.rec)
        return agent.hub

    def view(hub, kind: str) -> dict:
        p = hub.book.public(kind)
        p["title"] = KIND_TITLES.get(kind, kind)
        p["needs_public"] = kind in NEEDS_PUBLIC
        p["running"] = kind in hub.adapters
        return p

    def urls(request: Request, hub, ws: str) -> dict:
        base = public_base(request)
        tok = hub.book.hook_token()
        return {"base": base, "public": bool(TUNNEL.public_base()),
                "hooks": {k: f"{base}/hook/{ws}/{tok}/{k}" for k in ("whatsapp", "instagram", "messenger")},
                "widget": f'<script src="{base}/w/{ws}/{tok}/widget.js" async></script>',
                "youtube_redirect": str(request.base_url).rstrip("/") + YT_CALLBACK}

    # ------------------------------------------------------------------ panel: ro'yxat va sozlash
    @app.get("/api/inbox")
    def channels_list(request: Request, lang: str = "uz", user: dict = Depends(admin_only),
                      agent=Depends(agent_of)) -> dict:
        from ..channels.guides import localized
        hub = hub_of(agent)
        items = [view(hub, kind) for kind in KINDS]
        yt = hub.adapters.get("youtube")
        return {"channels": items, "urls": urls(request, hub, agent.workspace), "tunnel": TUNNEL.status(),
                "guides": localized(lang[:8]),
                "youtube": {"units": yt.units_today(), "replies": yt.replies_today(),
                            "pending": sum(1 for i in yt.recent() if i["status"] == "pending")} if yt else None}

    @app.put("/api/inbox/{kind}")
    async def channel_save(kind: str, body: ChannelIn, user: dict = Depends(admin_only),
                           agent=Depends(agent_of)) -> dict:
        hub = hub_of(agent)
        try:
            hub.book.save(kind, body.fields)
        except ChannelError as e:
            raise _err(e) from e
        if hub.book.enabled(kind):          # o'zgargan sozlama darhol kuchga kirsin
            await hub.start_kind(kind)
        return view(hub, kind)

    @app.post("/api/inbox/{kind}/enable")
    async def channel_enable(kind: str, body: EnableIn, user: dict = Depends(admin_only),
                             agent=Depends(agent_of)) -> dict:
        hub = hub_of(agent)
        if body.enabled and not hub.book.enabled(kind):     # 2.14.0: tarifdagi kanal soni
            billing_api.check_channel_enable(len(hub.book.enabled_kinds()) + 1)
        try:
            hub.book.set_enabled(kind, body.enabled)
        except ChannelError as e:
            raise _err(e) from e
        if body.enabled:
            await hub.start_kind(kind)
        else:
            await hub.stop_kind(kind)
        return view(hub, kind)

    @app.post("/api/inbox/{kind}/test")
    async def channel_test(kind: str, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        """Kalitlar to'g'rimi — xabar yubormasdan tekshiradi (Telegram getMe, Meta profil, IMAP/SMTP kirish …)."""
        hub = hub_of(agent)
        from ..channels.hub import make_adapter
        try:
            a = hub.adapters.get(kind) or make_adapter(hub, kind)
            info = await a.check()
        except ChannelError as e:
            raise _err(e) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"ch_check_failed: {type(e).__name__}") from e
        return {"ok": True, "info": {k: v for k, v in (info or {}).items() if isinstance(v, (str, int, bool, list))}}

    @app.post("/api/inbox/{kind}/disconnect")
    async def channel_disconnect(kind: str, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        hub = hub_of(agent)
        await hub.stop_kind(kind)
        try:
            hub.book.disconnect(kind)
        except ChannelError as e:
            raise _err(e) from e
        return view(hub, kind)

    @app.post("/api/inbox/rotate-token")
    def channels_rotate(request: Request, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        """Webhook/sayt chati manzilini yangilaydi (eskisi ishlamay qoladi — Meta va saytda yangilash kerak)."""
        hub = hub_of(agent)
        hub.book.rotate_hook_token()
        return urls(request, hub, agent.workspace)

    # ------------------------------------------------------------------ YouTube: Google bilan kirish va izohlar
    @app.post("/api/inbox/youtube/oauth")
    def youtube_oauth(request: Request, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        hub = hub_of(agent)
        from ..channels.youtube import YouTube, new_state
        if not hub.book.config("youtube").get("client_id") or not hub.book.secret("youtube").get("client_secret"):
            raise HTTPException(400, "ch_missing_fields: client_id, client_secret")
        state = new_state()
        now = time.time()
        for k in [k for k, (_, exp) in _YT_STATES.items() if exp < now]:
            _YT_STATES.pop(k, None)
        _YT_STATES[state] = (agent.workspace, now + 600)
        return {"url": YouTube(hub).auth_url(str(request.base_url).rstrip("/") + YT_CALLBACK, state)}

    @app.get(YT_CALLBACK, include_in_schema=False)
    async def youtube_callback(request: Request, state: str = "", code: str = "", error: str = "") -> HTMLResponse:
        ws, exp = _YT_STATES.pop(state, ("", 0.0))
        if not ws or exp < time.time() or ws not in workspaces():
            return _page(False, "Havola eskirgan — panelda «Google bilan kirish» ni qayta bosing.")
        if error or not code:
            return _page(False, "Kirish bekor qilindi.")
        agent = await runtime_get(ws)
        from ..channels.youtube import YouTube
        try:
            info = await YouTube(hub_of(agent)).exchange(code, str(request.base_url).rstrip("/") + YT_CALLBACK)
        except ChannelError as e:
            return _page(False, f"Ulanmadi ({e.code}).")
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube OAuth: %s", e)
            return _page(False, "Ulanmadi (tarmoq xatosi).")
        return _page(True, f"YouTube: {info.get('channel_title') or 'ulandi'}")

    def yt(agent):
        a = hub_of(agent).adapters.get("youtube")
        if a is None:
            raise HTTPException(409, "ch_channel_off")
        return a

    @app.get("/api/inbox/youtube/comments")
    def youtube_comments(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        a = yt(agent)
        return {"items": a.recent(), "units": a.units_today(), "replies": a.replies_today(),
                "reply_text": a.reply_text()}

    @app.post("/api/inbox/youtube/comments/{cid}/reply")
    async def youtube_reply(cid: str, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            return await yt(agent).reply(cid[:120])
        except ChannelError as e:
            raise _err(e) from e

    @app.post("/api/inbox/youtube/comments/{cid}/dismiss")
    def youtube_dismiss(cid: str, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            return yt(agent).dismiss(cid[:120])
        except ChannelError as e:
            raise _err(e) from e

    @app.post("/api/inbox/youtube/poll")
    async def youtube_poll(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            return {"new": await yt(agent).poll_once()}
        except ChannelError as e:
            raise _err(e) from e

    # ------------------------------------------------------------------ ochiq manzil (Cloudflare Tunnel)
    @app.get("/api/tunnel")
    def tunnel_state(user: dict = Depends(admin_only)) -> dict:
        return TUNNEL.status()

    @app.put("/api/tunnel")
    def tunnel_save(body: TunnelIn, user: dict = Depends(admin_only)) -> dict:
        try:
            TUNNEL.save(mode=body.mode, public_url=body.public_url, token=body.token)
        except ValueError as e:
            raise HTTPException(400, f"ch_{e}") from e
        return TUNNEL.status()

    @app.post("/api/tunnel/start")
    async def tunnel_start(request: Request, user: dict = Depends(admin_only)) -> dict:
        try:
            return await TUNNEL.start(request.url.port or 8765)
        except ValueError as e:
            raise HTTPException(400, f"ch_{e}") from e

    @app.post("/api/tunnel/stop")
    async def tunnel_stop(user: dict = Depends(admin_only)) -> dict:
        return await TUNNEL.stop()

    # ------------------------------------------------------------------ tashqi: Meta webhook
    async def public_hub(ws: str, token: str):
        """Ish joyi va kalit to'g'ri bo'lsagina hub. Aks holda 404 (manzil borligini ham bildirmaymiz)."""
        if ws not in workspaces():
            raise HTTPException(404, "not_found")
        agent = await runtime_get(ws)
        hub = agent.hub
        if hub is None or not hmac.compare_digest(token.encode(), hub.book.hook_token().encode()):
            raise HTTPException(404, "not_found")
        return hub

    @app.get("/hook/{ws}/{token}/{kind}", include_in_schema=False)
    async def hook_verify(ws: str, token: str, kind: str, request: Request) -> Response:
        hub = await public_hub(ws, token)
        if kind not in ("whatsapp", "instagram", "messenger"):
            raise HTTPException(404, "not_found")
        q = request.query_params
        expected = str(hub.book.config(kind).get("verify_token") or "")
        challenge = q.get("hub.challenge", "")
        if (q.get("hub.mode") == "subscribe" and expected and challenge.isdigit() and len(challenge) <= 64
                and hmac.compare_digest(q.get("hub.verify_token", "").encode(), expected.encode())):
            return PlainTextResponse(challenge)
        raise HTTPException(403, "forbidden")

    @app.post("/hook/{ws}/{token}/{kind}", include_in_schema=False)
    async def hook_receive(ws: str, token: str, kind: str, request: Request) -> Response:
        hub = await public_hub(ws, token)
        if kind not in ("whatsapp", "instagram", "messenger"):
            raise HTTPException(404, "not_found")
        body = await request.body()
        if len(body) > MAX_HOOK_BODY:
            raise HTTPException(413, "too_large")
        adapter = hub.adapters.get(kind)
        if adapter is None:               # kanal o'chiq — Meta qayta-qayta yubormasin, jimgina qabul qilamiz
            return PlainTextResponse("ok")
        try:
            items = adapter.parse(body, request.headers.get("x-hub-signature-256"))
        except ChannelError as e:
            if e.code == "bad_signature":
                log.warning("[%s] %s webhook: imzo noto'g'ri (%s)", ws, kind, _client_ip(request))
                raise HTTPException(401, "bad_signature") from e
            return PlainTextResponse("ok")
        for inb in items:                 # Meta javobni 20 soniyadan ko'p kutmaydi — ishlov fonda
            _spawn(_dispatch(hub, inb))
        return PlainTextResponse("ok")

    async def _dispatch(hub, inb) -> None:
        try:
            await hub.dispatch(inb)
        except Exception:  # noqa: BLE001
            log.exception("[%s] kiruvchi xabarga ishlov berilmadi", inb.kind)

    # ------------------------------------------------------------------ tashqi: sayt chati
    def cors(request: Request, wc) -> dict:
        origin = request.headers.get("origin")
        if wc is not None and wc.origin_ok(origin):
            return {"Access-Control-Allow-Origin": origin.rstrip("/"), "Vary": "Origin",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "600"}
        return {"Vary": "Origin"}

    @app.get("/w/{ws}/{token}/widget.js", include_in_schema=False)
    async def widget(ws: str, token: str, request: Request, lang: str = "") -> Response:
        hub = await public_hub(ws, token)
        from ..channels.webchat import widget_js
        if "webchat" not in hub.adapters:
            return Response("/* chat off */", media_type="application/javascript",
                            headers={"Cache-Control": "no-store"})
        lang = lang if lang in ("uz", "ru", "en") else (hub.book.config("webchat").get("lang") or "uz")
        js = widget_js(f"{public_base(request)}/w/{ws}/{token}", hub.book.config("webchat"), lang)
        return Response(js, media_type="application/javascript",
                        headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"})

    @app.options("/w/{ws}/{token}/{action}", include_in_schema=False)
    async def widget_preflight(ws: str, token: str, action: str, request: Request) -> Response:
        hub = await public_hub(ws, token)
        return Response(status_code=204, headers=cors(request, hub.adapters.get("webchat")))

    @app.post("/w/{ws}/{token}/send", include_in_schema=False)
    async def widget_send(ws: str, token: str, request: Request) -> Response:
        hub = await public_hub(ws, token)
        wc = hub.adapters.get("webchat")
        headers = cors(request, wc)
        if wc is None or not wc.origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "forbidden"}, status_code=403, headers=headers)
        raw = await request.body()
        if len(raw) > 12_000:
            return JSONResponse({"error": "too_large"}, status_code=413, headers=headers)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
            inb = wc.receive(str(data.get("sid") or ""), str(data.get("text") or ""), _client_ip(request))
        except ChannelError as e:
            return JSONResponse({"error": e.code}, status_code=429 if e.code == "rate_limited" else 400,
                                headers=headers)
        except (ValueError, AttributeError):
            return JSONResponse({"error": "bad_body"}, status_code=400, headers=headers)
        _spawn(_dispatch(hub, inb))
        return JSONResponse({"ok": True}, headers=headers)

    @app.get("/w/{ws}/{token}/poll", include_in_schema=False)
    async def widget_poll(ws: str, token: str, request: Request, sid: str = "", after: int = 0) -> Response:
        hub = await public_hub(ws, token)
        wc = hub.adapters.get("webchat")
        headers = {**cors(request, wc), "Cache-Control": "no-store"}
        if wc is None or not wc.origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "forbidden"}, status_code=403, headers=headers)
        try:
            items = wc.poll(sid, after)
        except ChannelError as e:
            return JSONResponse({"error": e.code}, status_code=400, headers=headers)
        return JSONResponse({"items": items}, headers=headers)
