"""3.7.0: agentni alohida dastur qilib topshirish API.

  GET  /api/agents/{ws}/handover          — tayyorlik tekshiruvi (nimasi yetishmaydi)
  POST /api/agents/{ws}/handover          — arxiv yig'ish (o'rnatuvchi + paket + yo'riqnoma)
  GET  /api/handover/file/{name}          — tayyor arxivni yuklab olish
  POST /api/handover/open/{name}          — arxiv turgan papkani Windows'da ochish (yuklab olish ishlamasa)
  POST /api/auth/import                   — birinchi ishga tushirishda paketni qo'lda ochish (hali hisob yo'q bo'lsa)
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import __version__, agents, handover
from . import ustoz_api

_NAME_RE = re.compile(r"^[a-z0-9-]{1,60}-dastur\.zip$")


class HandoverIn(BaseModel):
    data: bool = False
    keys: bool = False


def readiness(a, store) -> dict:
    """Topshirishdan oldin: «Ustoz» qadamlari va yangi kompyuterda qayta qilinadigan ishlar."""
    rec = a.rec
    us = ustoz_api.compute(a, store)
    missing = [s["id"] for s in us["steps"] if not s["done"]]
    warn = []
    if agents.tg_connected(store, a.workspace):
        warn.append("telegram")          # Telegram sessiyasi hech qachon ko'chirilmaydi
    role = rec.main_role()
    if role is not None and role.hr and not rec.cfg.vacancies:
        warn.append("no_vacancies")
    if store.get(a.workspace, "ai_paused", False, inherit=False):
        warn.append("paused")
    s = rec.cfg.company.screening
    if s.form_enabled and s.form_mode == "online":
        warn.append("public_again")      # ochiq manzil (tunnel) shu kompyuterga bog'liq — yangisida qayta yoqiladi
    p = rec.cfg.company.persona
    return {"name": p.name or (role.title() if role else "") or a.workspace, "role_title": role.title() if role else "",
            "missing": missing, "warn": warn, "telegram": agents.tg_connected(store, a.workspace),
            "vacancies": len(rec.cfg.vacancies or []), "version": __version__}


def register(app, *, current_user, admin_only, runtime_get, store) -> None:
    lock = asyncio.Lock()

    def _check(user: dict, ws: str) -> None:
        if handover.locked(store):
            raise HTTPException(403, "locked")
        if ws not in agents.family(store, user.get("workspace") or ""):
            raise HTTPException(404, "agent_not_found")

    @app.get("/api/agents/{ws}/handover")
    async def handover_check(ws: str, user: dict = Depends(admin_only)) -> dict:
        _check(user, ws)
        return readiness(await runtime_get(ws), store)

    @app.post("/api/agents/{ws}/handover")
    async def handover_build(ws: str, body: HandoverIn, user: dict = Depends(admin_only)) -> dict:
        _check(user, ws)
        if lock.locked():
            raise HTTPException(409, "handover_busy")
        async with lock:
            a = await runtime_get(ws)
            info = readiness(a, store)
            setup = await handover.installer(__version__, transport=getattr(app.state, "update_transport", None))
            out = handover.exports_dir()
            name = handover.export_name(info["name"])
            pkg_name = f"{(name[:-len('-dastur.zip')] or 'agent')}{handover.EXT}"

            def build() -> Path:
                with tempfile.TemporaryDirectory(dir=str(out.parent) if out.parent.is_dir() else None) as td:
                    pkg = handover.build_package(store, ws, Path(td) / pkg_name, name=info["name"],
                                                 role_title=info["role_title"], db=a.rec.db,
                                                 include_data=body.data, include_keys=body.keys)
                    dest = handover.write_bundle(pkg, setup, out / name, name=info["name"], role_title=info["role_title"])
                handover.cleanup_exports()
                return dest

            try:
                dest = await asyncio.to_thread(build)
            except handover.HandoverError as e:
                raise HTTPException(400, str(e)) from e
            except OSError as e:
                raise HTTPException(500, f"handover_io: {e.__class__.__name__}") from e
        return {"file": dest.name, "size": dest.stat().st_size, "setup": setup is not None, **info}

    @app.get("/api/handover/file/{name}")
    def handover_file(name: str, user: dict = Depends(admin_only)):
        if not _NAME_RE.match(name):
            raise HTTPException(404, "not_found")
        p = handover.exports_dir() / name
        if not p.is_file():
            raise HTTPException(404, "not_found")
        return FileResponse(p, filename=name, media_type="application/zip")

    @app.post("/api/handover/open/{name}")
    def handover_open(name: str, user: dict = Depends(admin_only)) -> dict:
        """Arxivni papkada ko'rsatadi: panel shu kompyuterda ochiq bo'lsa, faylni flesh yoki Telegram'ga sudrab olish mumkin."""
        if not _NAME_RE.match(name):
            raise HTTPException(404, "not_found")
        p = handover.exports_dir() / name
        if not p.is_file():
            raise HTTPException(404, "not_found")
        if sys.platform != "win32":
            raise HTTPException(501, "not_windows")
        subprocess.Popen(["explorer", f"/select,{p}"])  # noqa: S603,S607 — faqat eksport papkasidagi fayl
        return {"ok": True, "path": str(p)}

    @app.post("/api/auth/import")
    async def auth_import(request: Request) -> dict:
        """Ro'yxatdan o'tish oynasidan paketni ochish: faqat hali hech kim ro'yxatdan o'tmagan ilovada."""
        if store.user_count() > 0:
            raise HTTPException(403, "already_setup")
        root = handover.import_dir()
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f"upload-{id(request)}{handover.EXT}.part"
        n = 0
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.stream():
                    n += len(chunk)
                    if n > handover.MAX_UPLOAD:
                        raise HTTPException(413, "too_big")
                    f.write(chunk)
            if n == 0:
                raise HTTPException(400, "bad_package")
            try:
                lock_info = await asyncio.to_thread(handover.import_package, store, tmp)
            except handover.HandoverError as e:
                raise HTTPException(400, str(e)) from e
        finally:
            tmp.unlink(missing_ok=True)
        return {"locked": lock_info}
