"""3.6.0: onlayn anketa.

Tashqi qism (seanssiz, tunnel orqali ochiq): `/f/<ish joyi>/<kalit>` — nomzod sahifasi, `…/data`, `…/save`,
`…/submit`. Kalit har nomzodga alohida va tasodifiy; noto'g'ri kalitga 404 (manzil borligini ham bildirmaymiz).
Panel qismi: nomzod anketasini ko'rish, havolani olish va anketani oldindan ko'rish (faqat kirgan foydalanuvchi).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .. import anketa

log = logging.getLogger("recruiter.web.anketa")
MAX_BODY = 200_000
_BG: set[asyncio.Task] = set()
_HITS: dict[str, list[float]] = {}          # IP → so'nggi so'rovlar vaqti
RATE_N, RATE_WINDOW = 90, 60.0              # daqiqasiga 90 ta (avtosaqlash 1–2 soniyada bir)
_NO_STORE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
             "X-Content-Type-Options": "nosniff"}


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _BG.add(t)
    t.add_done_callback(_BG.discard)


def _ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "") or "?")[:64]


def _limited(request: Request) -> bool:
    now = time.monotonic()
    ip = _ip(request)
    hits = [t for t in _HITS.get(ip, []) if now - t < RATE_WINDOW]
    hits.append(now)
    _HITS[ip] = hits
    if len(_HITS) > 5000:                    # xotira o'smasin
        for k in list(_HITS)[:2500]:
            _HITS.pop(k, None)
    return len(hits) > RATE_N


async def _body(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, "too_large")
    try:
        data = json.loads(raw or b"{}")
    except ValueError as e:
        raise HTTPException(400, "bad_json") from e
    if not isinstance(data, dict):
        raise HTTPException(400, "bad_json")
    return data


def _lang(v: str) -> str:
    return v if v in anketa.LANGS else "uz"


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable, runtime_get: Callable,
             workspaces: Callable[[], list[str]]) -> None:

    async def resolve(ws: str, token: str):
        """(agent, cid) — ish joyi, kalit va anketa yoqilganligi to'g'ri bo'lsagina."""
        if ws not in workspaces():
            raise HTTPException(404, "not_found")
        agent = await runtime_get(ws)
        rec = agent.rec
        cid = rec.forms.cid_of(token)
        if cid is None or not rec.cfg.company.screening.form_enabled:
            raise HTTPException(404, "not_found")
        return agent, cid

    def payload(rec, cid: int, lang: str, *, preview: bool = False) -> dict:
        s = rec.cfg.company.screening
        cand = rec.db.get_candidate(cid) if cid else None
        v = rec.cfg.vacancy(cand.get("vacancy")) if cand else None
        d = {} if preview else rec.forms.get(cid)
        lang = _lang(lang or d.get("lang") or (cand or {}).get("language") or "uz")
        answers = dict(d.get("answers") or {})
        if v and not answers.get("position"):
            answers["position"] = v.title
        return {"schema": anketa.public_schema(lang, s.form_sections_off), "answers": answers,
                "meta": d.get("meta") or {}, "lang": lang,
                "status": "submitted" if d.get("submitted_at") else ("draft" if d.get("updated_at") else "new"),
                "company": rec.cfg.company.name, "vacancy": v.title if v else "", "preview": preview}

    # ------------------------------------------------------------------ nomzod sahifasi (ochiq)
    @app.get("/f/{ws}/{token}", include_in_schema=False)
    async def form_page(ws: str, token: str, request: Request) -> HTMLResponse:
        if _limited(request):
            raise HTTPException(429, "rate_limited")
        await resolve(ws, token)
        return HTMLResponse(anketa.page_html(), headers=_NO_STORE)

    @app.get("/f/{ws}/{token}/data", include_in_schema=False)
    async def form_data(ws: str, token: str, request: Request, lang: str = "") -> JSONResponse:
        if _limited(request):
            raise HTTPException(429, "rate_limited")
        agent, cid = await resolve(ws, token)
        agent.rec.forms.opened(cid)
        return JSONResponse(payload(agent.rec, cid, lang), headers=_NO_STORE)

    @app.post("/f/{ws}/{token}/save", include_in_schema=False)
    async def form_save(ws: str, token: str, request: Request) -> JSONResponse:
        if _limited(request):
            raise HTTPException(429, "rate_limited")
        agent, cid = await resolve(ws, token)
        body = await _body(request)
        rec = agent.rec
        off = rec.cfg.company.screening.form_sections_off
        d = rec.forms.save_draft(cid, anketa.clean(body.get("answers"), off), anketa.clean_meta(body.get("meta")),
                                 _lang(str(body.get("lang") or "")))
        return JSONResponse({"ok": True, "status": "submitted" if d.get("submitted_at") else "draft"},
                            headers=_NO_STORE)

    @app.post("/f/{ws}/{token}/submit", include_in_schema=False)
    async def form_submit(ws: str, token: str, request: Request) -> JSONResponse:
        if _limited(request):
            raise HTTPException(429, "rate_limited")
        agent, cid = await resolve(ws, token)
        rec = agent.rec
        if rec.forms.get(cid).get("submitted_at"):
            return JSONResponse({"ok": True, "already": True}, headers=_NO_STORE)
        body = await _body(request)
        off = rec.cfg.company.screening.form_sections_off
        answers = anketa.clean(body.get("answers"), off)
        missing = anketa.missing_required(answers, off)
        if missing:
            return JSONResponse({"error": "missing", "fields": missing}, status_code=400, headers=_NO_STORE)
        name = " ".join(str(body.get("signed_name") or "").split())[:120]
        if body.get("declaration") is not True or body.get("consent") is not True or len(name) < 3:
            return JSONResponse({"error": "confirm"}, status_code=400, headers=_NO_STORE)
        rec.forms.submit(cid, answers, anketa.clean_meta(body.get("meta")), _lang(str(body.get("lang") or "")), name)
        _spawn(_after_submit(rec, cid))
        return JSONResponse({"ok": True}, headers=_NO_STORE)

    async def _after_submit(rec, cid: int) -> None:
        try:
            await rec.anketa_submitted(cid)
        except Exception:  # noqa: BLE001
            log.exception("Onlayn anketa ishlovi #%s", cid)

    # ------------------------------------------------------------------ panel
    def view_of(rec, cid: int) -> dict:
        cand = rec.db.get_candidate(cid)
        if not cand:
            raise HTTPException(404, "not_found")
        d = rec.forms.get(cid)
        prog = cand.get("progress") or {}
        off = rec.cfg.company.screening.form_sections_off
        meta = d.get("meta") or {}
        return {"status": "submitted" if d.get("submitted_at") else ("draft" if d.get("updated_at") else
                ("opened" if d.get("opened_at") else ("sent" if prog.get("form") == "sent" else "none"))),
                "mode": prog.get("form_mode") or "", "link": rec.form_link(cid) if rec.form_online() else "",
                "online": rec.form_online(), "view": anketa.view(d.get("answers") or {}, "uz", off),
                "eval": d.get("eval"), "file_id": d.get("file_id"), "signed_name": d.get("signed_name", ""),
                "submitted_at": d.get("submitted_at", ""), "opened_at": d.get("opened_at", ""),
                "meta": {"paste": sum((meta.get("paste") or {}).values()) if isinstance(meta.get("paste"), dict) else 0,
                         "blur": int(meta.get("blur") or 0),
                         "minutes": round(int(meta.get("active") or 0) / 60000, 1)}}

    @app.get("/api/candidates/{cid}/anketa")
    def cand_anketa(cid: int, agent=Depends(agent_of)) -> dict:
        return view_of(agent.rec, cid)

    @app.post("/api/candidates/{cid}/anketa/link")
    def cand_anketa_link(cid: int, agent=Depends(agent_of)) -> dict:
        rec = agent.rec
        if not rec.db.get_candidate(cid):
            raise HTTPException(404, "not_found")
        if not rec.form_online():
            raise HTTPException(400, "anketa_offline")
        return {"link": rec.form_link(cid)}

    @app.get("/api/screening/anketa/preview", include_in_schema=False)
    def anketa_preview(user: dict = Depends(admin_only)) -> HTMLResponse:
        return HTMLResponse(anketa.page_html(), headers=_NO_STORE)

    @app.get("/api/screening/anketa/preview/data", include_in_schema=False)
    def anketa_preview_data(lang: str = "uz", user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        return payload(agent.rec, 0, lang, preview=True)
