"""2.9.0: «Skillar» sahifasi API'si — skillar, shablon natijalari, plaginlar, fayl tekshiruvi.

`app.py` dagi `create_app` ichidan `register(...)` chaqiriladi (kirish va ish joyi tekshiruvlari o'sha yerda).
Fayllar JSON ichida base64 ko'rinishida keladi (panelning boshqa yuklashlari kabi).
"""
from __future__ import annotations

import asyncio
import base64
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import __version__
from ..roles import RoleError, slugify
from ..skillpacks import SkillError, unpack_zip
from ..skillpacks import handoff as handoff_mod
from ..skillpacks.handoff import TARGETS, handoff, targets
from ..skillpacks.imagecheck import ImageCheckError, Target, check_image
from ..skillpacks.plugins import EXT, PluginError, export_plugin, import_plugin
from ..skillpacks.video import MAX_SECONDS as MAX_VIDEO_SECONDS
from ..skillpacks.video import MAX_VIDEO_BYTES, VIDEO_EXT, VideoError, check_duration, probe
from ..llm_errors import owner_paused
from ..skillpacks.template import LANGS, active_questions, load_template, summary, tr, validate_all

MAX_B64 = 60_000_000


class FileIn(BaseModel):
    name: str = Field(default="", max_length=255)
    data_b64: str = Field(max_length=MAX_B64)


class SkillEnableIn(BaseModel):
    enabled: bool


class SkillRolesIn(BaseModel):
    roles: list[str] = Field(default_factory=list, max_length=200)


class RunIn(BaseModel):
    skill: str
    answers: dict[str, Any] = Field(default_factory=dict)
    lang: str = "uz"


class HandoffIn(BaseModel):
    target: str
    open: bool = False                                  # 3.9.2: shu kompyuterda ilovani/brauzerni server ochsin
    where: str = Field(default="auto", max_length=10)   # auto | app | browser


def handoff_reply(request: Request, target: str, prompt: str, *, open_now: bool = False, where: str = "auto") -> dict:
    """3.9.2: prompt uzatish javobi — ikkala endpoint uchun bitta.

    local=True — panel shu kompyuterda: `installed` ilova bor-yo'qligini aytadi, open=True bo'lsa server ilovani
    (bo'lmasa brauzerni) ochadi va `opened` qaytaradi. Internet orqali kirilganda server hech narsa ochmaydi.
    Hech narsa yuborilmaydi: Enter/«Yuborish» — foydalanuvchida.
    """
    from .channels_api import same_pc
    out = {**handoff(target, prompt), "prompt": prompt, "local": same_pc(request)}
    out["installed"] = handoff_mod.installed(target) if out["local"] else None
    out["opened"] = None
    if open_now:
        if not out["local"]:
            raise HTTPException(403, "not_local")
        if where not in ("auto", "app", "browser"):
            raise HTTPException(400, "bad_request")
        out["opened"] = handoff_mod.open_on_pc(target, prompt, where)
    return out


class PluginExportIn(BaseModel):
    name: str = Field(default="", max_length=80)
    version: str = Field(default="1.0.0", max_length=20)
    description: str = Field(default="", max_length=500)
    author: str = Field(default="", max_length=120)
    roles: list[str] = Field(default_factory=list, max_length=100)
    skills: list[str] = Field(default_factory=list, max_length=200)


class SkillFilesIn(BaseModel):
    skill_md: str = Field(min_length=1, max_length=200_000)
    template_yaml: str | None = Field(default=None, max_length=200_000)


class PluginImportIn(FileIn):
    apply: bool = False


class ImageCheckIn(FileIn):
    width_mm: float = Field(default=0, ge=0, le=100_000)
    height_mm: float = Field(default=0, ge=0, le=100_000)
    bleed_mm: float = Field(default=0, ge=0, le=500)
    min_dpi: int = Field(default=300, ge=10, le=2400)
    width_px: int = Field(default=0, ge=0, le=50_000)
    height_px: int = Field(default=0, ge=0, le=50_000)


def _b64(s: str) -> bytes:
    try:
        return base64.b64decode(s.split(",", 1)[-1], validate=False)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, "bad_file") from e


def _download(data: bytes, name: str, media: str) -> Response:
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "")
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


def _lang(user: dict, asked: str | None = None) -> str:
    """Panel tili: so'rovdagi ?lang= (ekrandagi til), bo'lmasa foydalanuvchi sozlamasi."""
    for lang in (asked, user.get("lang")):
        if lang in LANGS:
            return lang
    return "uz"


def _form(t, lang: str) -> dict:
    """Panel formasi uchun shablon savollari (foydalanuvchi tilida)."""
    return {
        "title": tr(t.title, lang), "intro": tr(t.intro, lang) if t.intro else "",
        "audience": t.audience, "use_in_chat": t.use_in_chat, "record": t.record, "format": t.document.format,
        "questions": [{"id": q.id, "type": q.type, "ask": tr(q.ask, lang), "required": q.required,
                       "hint": tr(q.hint, lang) if q.hint else "", "unit": q.unit, "min": q.min, "max": q.max,
                       "when": q.when, "options": [{"value": o.value, "label": tr(o.label, lang)} for o in q.options]}
                      for q in t.questions],
    }


def register(app: FastAPI, *, agent_of: Callable, current_user: Callable, admin_only: Callable) -> None:

    def book(agent):
        return agent.rec.skillpacks

    def skill_or_404(agent, slug: str):
        sk = book(agent).get(slug)
        if sk is None:
            raise HTTPException(404, "not_found")
        return sk

    def template_of(sk):
        try:
            return load_template(sk.path) if sk.template_path() else None
        except Exception:   # buzilgan shablon sahifani to'xtatmasin
            return None

    def skill_json(sk, lang: str) -> dict:
        d = sk.public()
        t = template_of(sk)
        d["template"] = None if t is None else {"title": tr(t.title, lang), "questions": len(t.questions),
                                                "in_chat": t.in_chat(), "use_in_chat": t.use_in_chat,
                                                "format": t.document.format}
        return d

    # ------------------------------------------------------------------ skillar
    @app.get("/api/skillpacks")
    def skills_list(lang: str | None = None, user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        lang = _lang(user, lang)
        rec = agent.rec
        skills = [skill_json(sk, lang) for sk in book(agent).all().values()]
        skills.sort(key=lambda s: (s["source"] != "builtin", not s["enabled"], s["name"].lower()))
        roles = [{"slug": s, "title": r.title(lang), "enabled": s in set(rec.roles.enabled_slugs()), "hr": r.hr}
                 for s, r in rec.roles.all().items()]
        return {"skills": skills, "roles": roles, "handoff": targets(), "ai": bool(rec.llm.available()),
                "plugin_ext": EXT}

    @app.get("/api/skillpacks/{slug}")
    def skill_get(slug: str, lang: str | None = None, user: dict = Depends(current_user),
                  agent=Depends(agent_of)) -> dict:
        sk = skill_or_404(agent, slug)
        lang = _lang(user, lang)
        t = template_of(sk)
        out = {**skill_json(sk, lang), "body": sk.body, "form": _form(t, lang) if t else None}
        if sk.template_path() and t is None:
            out["template_error"] = True
        return out

    @app.post("/api/skillpacks")
    def skill_upload(body: FileIn, user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        try:
            up = unpack_zip(_b64(body.data_b64))
            sk = book(agent).install(up, source="upload")
        except (SkillError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "skill": skill_json(sk, _lang(user)), "renamed": up.renamed, "skipped": up.skipped}

    @app.post("/api/skillpacks/{slug}/approve")
    def skill_approve(slug: str, _: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        skill_or_404(agent, slug)
        book(agent).approve(slug)
        return {"ok": True}

    @app.post("/api/skillpacks/{slug}/enabled")
    def skill_enable(slug: str, body: SkillEnableIn, agent=Depends(agent_of)) -> dict:
        skill_or_404(agent, slug)
        try:
            book(agent).set_enabled(slug, body.enabled)
        except SkillError as e:
            raise HTTPException(400, "not_approved") from e
        return {"ok": True}

    @app.post("/api/skillpacks/{slug}/roles")
    def skill_roles(slug: str, body: SkillRolesIn, agent=Depends(agent_of)) -> dict:
        skill_or_404(agent, slug)
        book(agent).set_roles(slug, body.roles, set(agent.rec.roles.all()))
        return {"ok": True, "roles": book(agent).get(slug).roles}

    @app.delete("/api/skillpacks/{slug}")
    def skill_delete(slug: str, _: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        skill_or_404(agent, slug)
        return {"ok": True, "result": book(agent).delete(slug)}

    @app.get("/api/skillpacks/{slug}/export")
    def skill_export(slug: str, agent=Depends(agent_of)) -> Response:
        skill_or_404(agent, slug)
        return _download(book(agent).export(slug), f"{slug}.zip", "application/zip")

    # ------------------------------------------------------------------ 2.10.0: SKILL.md / template.yaml tahriri
    @app.get("/api/skillpacks/{slug}/files")
    def skill_files(slug: str, _: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        skill_or_404(agent, slug)
        return book(agent).files(slug)

    @app.put("/api/skillpacks/{slug}/files")
    def skill_files_save(slug: str, body: SkillFilesIn, user: dict = Depends(admin_only),
                         agent=Depends(agent_of)) -> dict:
        skill_or_404(agent, slug)
        try:
            sk = book(agent).update_files(slug, body.skill_md, body.template_yaml)
        except SkillError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "skill": skill_json(sk, _lang(user))}

    # ------------------------------------------------------------------ 2.10.0: videodan skill
    def video_job_json(job: dict, agent) -> dict:
        d = {k: job[k] for k in ("id", "filename", "status", "stage", "seconds", "cost_usd", "slug", "error",
                                 "created_at", "updated_at")}
        d["notes"] = [n for n in (job.get("notes") or "").split("\n") if n]
        sk = book(agent).get(job["slug"]) if job.get("slug") else None
        d["skill_name"] = sk.name if sk else None
        return d

    @app.get("/api/skill-video")
    def video_jobs(_: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        rec = agent.rec
        return {"jobs": [video_job_json(j, agent) for j in rec.video_jobs.recent()],
                "ai": bool(rec.llm.available()), "max_mb": MAX_VIDEO_BYTES // (1024 * 1024),
                "max_minutes": MAX_VIDEO_SECONDS // 60, "ext": list(VIDEO_EXT)}

    @app.post("/api/skill-video")
    async def video_upload(request: Request, name: str = "video.mp4", lang: str | None = None,
                           user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        rec, jobs = agent.rec, agent.rec.video_jobs
        filename = Path(name.replace("\\", "/")).name[:200] or "video.mp4"
        if Path(filename).suffix.lower() not in VIDEO_EXT:
            raise HTTPException(400, "video_type")
        if not rec.llm.available():
            raise HTTPException(409, "no_ai")
        if owner_paused(rec.db):
            raise HTTPException(409, "ai_paused")
        if jobs.busy():
            raise HTTPException(409, "video_busy")
        if int(request.headers.get("content-length") or 0) > MAX_VIDEO_BYTES:
            raise HTTPException(413, "video_too_big")
        jobs.tmp.mkdir(parents=True, exist_ok=True)
        tmp = jobs.tmp / f"upload-{uuid.uuid4().hex}{Path(filename).suffix.lower()}"
        size = 0
        try:
            with tmp.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_VIDEO_BYTES:
                        raise HTTPException(413, "video_too_big")
                    f.write(chunk)
            if size == 0:
                raise HTTPException(400, "bad_file")
            try:
                check_duration(await asyncio.to_thread(probe, tmp))
            except VideoError as e:
                raise HTTPException(400, str(e)) from e
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        job_id = jobs.create(filename, _lang(user, lang))
        path = jobs.path_for(job_id, filename)
        tmp.replace(path)
        jobs.start(job_id, path, rec=rec)
        return {"ok": True, "job": video_job_json(jobs.get(job_id), agent)}

    # ------------------------------------------------------------------ shablon natijalari
    def run_or_404(agent, run_id: int) -> dict:
        run = agent.rec.skillpacks_runs.get(run_id)
        if run is None or run["skill"] == "*menu*":
            raise HTTPException(404, "not_found")
        return run

    def run_json(agent, run: dict) -> dict:
        d = {k: run[k] for k in ("id", "skill", "role", "chat_id", "lang", "status", "title", "output", "prompt",
                                 "created_at", "updated_at")}
        sk = book(agent).get(run["skill"])
        d["skill_name"] = sk.name if sk else run["skill"]
        d["has_file"] = agent.rec.skillpacks_runs.output_path(run) is not None
        if run["status"] == "done" and sk:
            t = template_of(sk)
            if t:
                d["summary"] = summary(t, run["answers"], run["lang"], company=agent.rec.view.company.name or "")
        return d

    @app.get("/api/skill-runs")
    def runs_list(skill: str = "", status: str = "", agent=Depends(agent_of)) -> dict:
        runs = agent.rec.skillpacks_runs.list(skill=skill or None, status=status or None)
        return {"runs": [run_json(agent, r) for r in runs]}

    @app.post("/api/skill-runs")
    def run_create(body: RunIn, agent=Depends(agent_of)) -> dict:
        """Paneldagi forma: shablon bir yo'la to'ldiriladi → hujjat. Xato bo'lsa — {"ok": False, "errors"}."""
        rec = agent.rec
        sk = skill_or_404(agent, body.skill)
        if not sk.approved:
            raise HTTPException(400, "not_approved")
        t = template_of(sk)
        if t is None:
            raise HTTPException(400, "no_template")
        lang = body.lang if body.lang in LANGS else "uz"
        answers, errors = validate_all(t, body.answers, lang, country_code=rec.cfg.company.phone_country_code or "998")
        if errors:
            return {"ok": False, "errors": errors}
        answers = {q.id: answers[q.id] for q in active_questions(t, answers) if q.id in answers}
        runs = rec.skillpacks_runs
        run = runs.create(sk.slug, lang=lang, answers=answers, title=tr(t.title, "uz"))
        run = runs.finish(run, t, company=rec.view.company.name or "")
        return {"ok": True, "run": run_json(agent, run)}

    @app.get("/api/skill-runs/{run_id}/download")
    def run_download(run_id: int, agent=Depends(agent_of)) -> FileResponse:
        run = run_or_404(agent, run_id)
        p = agent.rec.skillpacks_runs.output_path(run)
        if p is None:
            raise HTTPException(404, "not_found")
        return FileResponse(p, filename=p.name.split("-", 1)[-1])

    @app.post("/api/skill-runs/{run_id}/handoff")
    def run_handoff(run_id: int, body: HandoffIn, request: Request, agent=Depends(agent_of)) -> dict:
        run = run_or_404(agent, run_id)
        if body.target not in TARGETS:
            raise HTTPException(400, "bad_target")
        if not run.get("prompt"):
            raise HTTPException(400, "no_prompt")
        out = handoff_reply(request, body.target, run["prompt"], open_now=body.open, where=body.where)
        agent.rec.skillpacks_runs.update(run_id, external=body.target)
        return out

    @app.delete("/api/skill-runs/{run_id}")
    def run_delete(run_id: int, agent=Depends(agent_of)) -> dict:
        run_or_404(agent, run_id)
        agent.rec.skillpacks_runs.delete(run_id)
        return {"ok": True}

    # ------------------------------------------------------------------ plaginlar
    @app.post("/api/plugins/export")
    def plugin_export(body: PluginExportIn, agent=Depends(agent_of)) -> Response:
        rec = agent.rec
        try:
            data = export_plugin(body.model_dump(), body.roles, body.skills, rec.roles, rec.skillpacks,
                                 app_version=__version__)
        except PluginError as e:
            raise HTTPException(400, "plugin_empty") from e
        return _download(data, f"{slugify(body.name or 'plagin')}{EXT}", "application/zip")

    @app.post("/api/plugins/import")
    def plugin_import(body: PluginImportIn, user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        if body.apply and user.get("role") != "admin":
            raise HTTPException(403, "admin_only")
        rec = agent.rec
        try:
            return import_plugin(_b64(body.data_b64), rec.roles, rec.skillpacks, dry_run=not body.apply)
        except (PluginError, SkillError, RoleError) as e:   # RoleError: masalan, rollar soni chegarasi
            raise HTTPException(400, str(e)) from e

    # ------------------------------------------------------------------ fayl tekshiruvi
    @app.post("/api/skill-tools/image-check")
    def image_check(body: ImageCheckIn, _: dict = Depends(current_user)) -> dict:
        target = Target(width_mm=body.width_mm, height_mm=body.height_mm, bleed_mm=body.bleed_mm,
                        min_dpi=body.min_dpi, width_px=body.width_px, height_px=body.height_px)
        try:
            return check_image(_b64(body.data_b64), target)
        except ImageCheckError as e:
            raise HTTPException(400, f"img_{e}") from e
