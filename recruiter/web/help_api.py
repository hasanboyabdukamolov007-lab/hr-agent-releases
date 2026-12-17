"""2.13.0: «Qo'llanmalar» API'si — matnli, ovozli va video yo'riqnomalar (4 tilda).

O'qish hamma foydalanuvchiga ochiq; ovoz va video yaratish — faqat admin (AI yoki ElevenLabs hisobidan pul
ketadi, panel narxni oldindan ko'rsatadi). Fayllar ish joyining `help/<til>/` papkasida, keshlanadi.
Xatolar `hl_<kod>` ko'rinishida qaytadi, panel ularni tarjima qiladi.
"""
from __future__ import annotations

import logging
import re
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse

from ..help import center, narrate
from ..help.narrate import NarrateError

log = logging.getLogger("recruiter.web.help")

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
_FILE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}-[0-9a-f]{12}\.(ogg|mp4)$")


def _lang(lang: str) -> str:
    return lang if lang in center.LANGS else "uz"


def _guide(slug: str, lang: str) -> dict:
    g = center.get(slug, lang) if _SLUG.match(slug) else None
    if g is None:
        raise HTTPException(404, "hl_not_found")
    return g


def _media(info: dict | None, lang: str) -> dict | None:
    if not info:
        return None
    base = f"/api/help-media/{lang}/"
    return {"audio": base + info["file"], "video": base + info["video"] if info.get("video") else "",
            "seconds": info.get("seconds", 0), "engine": info.get("engine", ""),
            "current": info.get("current", True)}


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable, current_user: Callable) -> None:

    @app.get("/api/help")
    def help_list(lang: str = "uz", user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        lang = _lang(lang)
        rec = agent.rec
        return {"groups": center.groups(lang), "guides": center.list_guides(lang), "words": center.words(lang),
                "voice": narrate.engine(rec.settings, rec.db)["engine"]}

    @app.get("/api/help/{slug}")
    def help_get(slug: str, lang: str = "uz", user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        lang = _lang(lang)
        g = _guide(slug, lang)
        rec = agent.rec
        eng = narrate.engine(rec.settings, rec.db)
        return {"guide": g, "media": _media(narrate.cached(rec.settings, rec.db, slug, lang), lang),
                "estimate": narrate.estimate(g, lang, eng) if eng["engine"] else None,
                "can_build": user.get("role") == "admin"}

    async def _make(slug: str, lang: str, agent, kind: str) -> dict:
        lang = _lang(lang)
        _guide(slug, lang)
        rec = agent.rec
        try:
            if kind == "video":
                from ..help import video
                try:
                    info = await video.build(rec.settings, rec.db, slug, lang)
                except video.VideoError as e:
                    raise HTTPException(400, f"hl_{e.code}") from e
            else:
                info = await narrate.build(rec.settings, rec.db, slug, lang)
        except NarrateError as e:
            raise HTTPException(400, f"hl_{e.code}") from e
        rec.db.log(None, f"help_{kind}", f"{lang}/{slug}")
        return {"ok": True, "media": _media(info | {"current": True}, lang)}

    @app.post("/api/help/{slug}/audio")
    async def help_audio(slug: str, lang: str = "uz", user: dict = Depends(admin_only),
                         agent=Depends(agent_of)) -> dict:
        return await _make(slug, lang, agent, "audio")

    @app.post("/api/help/{slug}/video")
    async def help_video(slug: str, lang: str = "uz", user: dict = Depends(admin_only),
                         agent=Depends(agent_of)) -> dict:
        return await _make(slug, lang, agent, "video")

    @app.get("/api/help-media/{lang}/{name}")
    def help_media(lang: str, name: str, user: dict = Depends(current_user), agent=Depends(agent_of)) -> FileResponse:
        if lang not in center.LANGS or not _FILE.match(name):
            raise HTTPException(404, "hl_not_found")
        p = narrate.folder(agent.rec.settings, lang) / name
        if not p.is_file():
            raise HTTPException(404, "hl_not_found")
        kind = "video/mp4" if name.endswith(".mp4") else "audio/ogg"
        return FileResponse(p, media_type=kind, filename=name, content_disposition_type="inline")
