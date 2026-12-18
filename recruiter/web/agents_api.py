"""3.2.0: alohida agentlar API: ro'yxat, yaratish, tanlash, shaxs/kayfiyat, o'chirish."""
from __future__ import annotations

import time

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import agents, handover, looks
from ..billing import limits
from ..config import MOODS, NEGATIVE_MOODS, Persona
from ..media import VOICES
from ..roles import HR_SLUG, RoleError, builtin
from ..router import save_routing
from .billing_api import _err as _bl_err

GENDER_VOICE = {"f": "Kore", "m": "Charon"}


class AgentIn(BaseModel):
    name: str = Field("", max_length=40)
    role: str = Field("", max_length=60)
    gender: str = "f"
    moods: dict[str, int] = {}
    look: dict = {}
    company: str = Field("", max_length=80)     # 3.9.x: agent kim nomidan ishlaydi (bo'sh — keyin to'ldiriladi)
    copy_profile: bool = False                  # True — asosiy agentning kompaniya profilini nusxalash


class AgentPatch(BaseModel):
    name: str | None = Field(None, max_length=40)
    role: str | None = Field(None, max_length=60)
    gender: str | None = None
    moods: dict[str, int] | None = None
    look: dict | None = None


def set_main_role(rec, slug: str) -> None:
    """Agentda faqat shu rol yoqiladi (avval yangisi yoqiladi — «kamida bitta rol» qoidasi buzilmasin)."""
    if slug not in rec.roles.all():
        raise RoleError("Bunday rol yo'q")
    rec.roles.set_enabled(slug, True)
    for s in rec.roles.enabled_slugs():
        if s != slug:
            rec.roles.set_enabled(s, False)
    save_routing(rec.db, {"default": slug})


def apply_persona(cfg, *, name=None, gender=None, moods=None, look=None, role_title: str | None = None):
    p = cfg.company.persona
    data = p.model_dump()
    if name is not None:
        data["name"] = name
    if gender in ("f", "m"):
        data["gender"] = gender
        if VOICES.get(cfg.company.voice.voice, ("f",))[0] != gender:   # ovoz jinsi agentnikiga mos bo'lsin
            cfg.company.voice.voice = GENDER_VOICE[gender]
    if moods is not None:
        data["moods"] = moods
    if look is not None:
        data["look"] = looks.clean(look)
    cfg.company.persona = Persona(**data)
    if role_title:
        cfg.company.agent_role = role_title
    return cfg


def register(app, *, current_user, admin_only, runtime_get, runtime_drop, store, save_cfg) -> None:
    def _err(e: Exception) -> HTTPException:
        code = str(e) if isinstance(e, agents.AgentsError) else "bad_role"
        return HTTPException(404 if code == "agent_not_found" else 400, code)

    async def _list(user: dict, lang: str = "uz") -> dict:
        home = user.get("workspace") or ""
        out = []
        for ws in agents.family(store, home):
            a = await runtime_get(ws)
            out.append(agents.card(store, ws, home, a.rec) | {"status": a.status()})
        roles = [{"slug": s, "title": r.title(lang), "hr": r.hr} for s, r in builtin().items()]
        lock = handover.locked(store)    # 3.7.0: alohida dastur — faqat shu agent
        return {"active": agents.active(store, user), "agents": out, "max": 1 if lock else agents.MAX_AGENTS,
                "locked": bool(lock),
                "moods": list(MOODS), "negative": list(NEGATIVE_MOODS), "roles": roles,
                "looks": looks.catalog()}

    def _check(user: dict, ws: str) -> None:
        if ws not in agents.family(store, user.get("workspace") or ""):
            raise HTTPException(404, "agent_not_found")

    @app.get("/api/agents")
    async def agents_list(lang: str = "uz", user: dict = Depends(current_user)) -> dict:
        return await _list(user, lang)

    @app.post("/api/agents")
    async def agents_create(body: AgentIn, lang: str = "uz", user: dict = Depends(admin_only)) -> dict:
        if handover.locked(store):
            raise HTTPException(403, "locked")
        role = builtin().get(body.role or "")
        if role is None:
            raise HTTPException(400, "bad_role")
        name = " ".join(body.name.split())[:40] or role.title(lang)
        total = 0                       # tarif: barcha agentlardagi faol rollar jami
        for w in agents.family(store, user["workspace"]):
            total += len((await runtime_get(w)).rec.roles.enabled_slugs())
        try:
            limits.check_roles(total + 1)
        except limits.LimitError as e:
            raise _bl_err(e) from e
        try:
            ws = agents.new_workspace(store, user["workspace"], name, company=body.company,
                                      copy_profile=body.copy_profile)
        except agents.AgentsError as e:
            raise _err(e) from e
        a = await runtime_get(ws)
        set_main_role(a.rec, role.slug)
        look = dict(body.look or {})
        if look.get("model") == "custom":       # yangi agentda hali fayl yo'q
            look["model"] = "yadro"
        save_cfg(a, lambda cfg: apply_persona(cfg, name=name, gender=body.gender, moods=body.moods, look=look,
                                              role_title=None if role.hr else role.title(lang)),
                 f"Yangi agent: {name}")
        agents.set_active(store, user, ws)
        return await _list(user, lang)

    @app.post("/api/agents/{ws}/activate")
    async def agents_activate(ws: str, lang: str = "uz", user: dict = Depends(current_user)) -> dict:
        try:
            agents.set_active(store, user, ws)
        except agents.AgentsError as e:
            raise _err(e) from e
        return await _list(user, lang)

    @app.put("/api/agents/{ws}")
    async def agents_update(ws: str, body: AgentPatch, lang: str = "uz", user: dict = Depends(admin_only)) -> dict:
        _check(user, ws)
        a = await runtime_get(ws)
        role_title = None
        if body.role and handover.locked(store):     # 3.8.3: berilgan dasturda rol paketdagidek qoladi
            cur = a.rec.main_role()
            if not cur or cur.slug != body.role:
                raise HTTPException(403, "locked")
            body.role = None
        if body.role:
            try:
                set_main_role(a.rec, body.role)
            except RoleError as e:
                raise HTTPException(400, "bad_role") from e
            r = a.rec.roles.get(body.role)
            role_title = r.title(lang) if r and not r.hr else None
            if r and r.hr and body.role == HR_SLUG:
                role_title = "HR bo'limining AI-yordamchisi"
        look = body.look
        if look is not None and looks.clean(look).get("model") == "custom" and not _model_path(a).is_file():
            raise HTTPException(400, "no_model")
        save_cfg(a, lambda cfg: apply_persona(cfg, name=body.name, gender=body.gender, moods=body.moods, look=look,
                                              role_title=role_title), "Agent shaxsi")
        return await _list(user, lang)

    @app.delete("/api/agents/{ws}")
    async def agents_delete(ws: str, lang: str = "uz", user: dict = Depends(admin_only)) -> dict:
        _check(user, ws)
        if ws == user.get("workspace"):
            raise HTTPException(400, "agent_home")
        await runtime_drop(ws)          # Telegram va kanallar to'xtasin, keyin papka yashiriladi
        try:
            agents.remove(store, user, ws)
        except agents.AgentsError as e:
            raise _err(e) from e
        return await _list(user, lang)

    # ---------------------------------------------------------------- 3.5.0: o'z 3D modeli (.glb)
    @app.get("/api/agents/{ws}/model")
    async def agents_model_get(ws: str, user: dict = Depends(current_user)):
        _check(user, ws)
        path = _model_path(await runtime_get(ws))
        if not path.is_file():
            raise HTTPException(404, "no_model")
        return FileResponse(path, media_type="model/gltf-binary", headers={"Cache-Control": "no-cache"})

    @app.post("/api/agents/{ws}/model")
    async def agents_model_put(ws: str, request: Request, lang: str = "uz", user: dict = Depends(admin_only)) -> dict:
        _check(user, ws)
        size = int(request.headers.get("content-length") or 0)
        if size > looks.MAX_MODEL_BYTES:
            raise HTTPException(413, "too_big")
        data = await request.body()
        err = looks.check_glb(data)
        if err:
            raise HTTPException(413 if err == "too_big" else 400, err)
        a = await runtime_get(ws)
        path = _model_path(a)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        stamp = int(time.time())

        def _use(cfg):
            cur = looks.clean(cfg.company.persona.look) or looks.defaults()
            return apply_persona(cfg, look={**cur, "model": "custom", "custom_v": stamp})
        save_cfg(a, _use, "Agentning 3D modeli")
        return await _list(user, lang)

    @app.delete("/api/agents/{ws}/model")
    async def agents_model_del(ws: str, lang: str = "uz", user: dict = Depends(admin_only)) -> dict:
        _check(user, ws)
        a = await runtime_get(ws)
        _model_path(a).unlink(missing_ok=True)
        cur = a.rec.cfg.company.persona.look or {}
        if cur.get("model") == "custom" or cur.get("custom_v"):
            new = {**cur, "custom_v": 0}
            if new.get("model") == "custom":
                new["model"] = "yadro"
            save_cfg(a, lambda cfg: apply_persona(cfg, look=new), "Agentning 3D modeli o'chirildi")
        return await _list(user, lang)


def _model_path(a):
    return a.rec.settings.workspace_dir / "avatar" / "model.glb"
