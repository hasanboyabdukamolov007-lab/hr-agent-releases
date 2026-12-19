"""HR-Agent paneli (FastAPI): kirish, topshiriqlar, nomzodlar, tasdiqlar, vakansiyalar, sozlamalar.

Har panel foydalanuvchisi o'z agentiga (workspace) bog'langan: o'z Telegram akkaunti, o'z bazasi, o'z vakansiyalari.
Kanalga e'lon va notanish nomzodga birinchi xabar — faqat panel foydalanuvchisi tasdig'idan keyin.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal

from .. import (__version__, agents, always_on, address, instance, branding, cleanup, configio, gemini, hiring, media, panelchat, planner,
               providers, reports, screening, tempo, updater)
from ..agent import generate_role
from ..channels.tunnel import TUNNEL
from ..config import AppConfig, Vacancy
from ..db import now_iso
from ..llm import LLMError
from ..roles import MAX_ROLES, RECORD_KINDS, RoleError, parse_role, to_yaml
from ..roles.chats import CHAT_STATUSES, ITEM_STATUSES
from ..router import load_routing, save_routing
from ..runtime import Agent, Runtime
from ..settings import (DEFAULT_CHAT_MODEL, DEFAULT_LIVE_MODEL, DEFAULT_MODEL, DEFAULT_STT_MODEL, DEFAULT_TTS_MODEL,
                        LIVE_SILENCE_RANGE, create_workspace, resolve_template, get_store, list_templates, list_workspaces, live_settings, parse_budget, slugify,
                        unique_slug, workspace_name, key_off_setting, provider_key_source, read_provider_key)
from ..stages import IN_PROGRESS, ORDER, STAGES
from ..textutil import local_now
from . import (agents_api, anketa_api, billing_api, channels_api, connectors_api, contacts_api, greetings_api, handover_api,
               help_api, phone_api, skills_api, ustoz_api)

log = logging.getLogger("recruiter.web")
STATIC = Path(__file__).parent / "static"
# 3.5.0: Windows reestrida .js ba'zan text/plain bo'ladi — ES modul (3D avatar) yuklanmay qoladi
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("model/gltf-binary", ".glb")
COOKIE = "hr_session" + instance.suffix().replace("-", "_")   # 3.10.0: har nusxa o'z sessiyasi
LANGS = ("uz", "uz_cyrl", "ru", "en")
MAX_UPLOAD = 10 * 1024 * 1024
ALLOWED_UPLOAD = {".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp"}


# ============================================================================ modellar
class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=6, max_length=200)
    lang: str = "uz"
    company: str = Field("", max_length=120)     # 3.7.0: alohida dasturda (paketdan) kerak emas
    template: str = ""


class LoginIn(BaseModel):
    username: str
    password: str


class BrandIn(BaseModel):
    name: str = ""
    logo: str | None = None
    keep_logo: bool = True


class MeIn(BaseModel):
    lang: str | None = None
    hotkeys: dict[str, str] | None = None
    name: str | None = None
    password: str | None = None


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=6, max_length=200)
    role: str = "hr"
    lang: str = "uz"
    workspace: str = ""          # mavjud agent kodi yoki bo'sh — yangi agent
    company: str = ""
    template: str = ""


class TaskIn(BaseModel):
    vacancy: str
    headcount: int = Field(default=1, ge=1, le=500)
    deadline: str
    priority: int = Field(default=2, ge=1, le=3)
    note: str = ""


class TaskPatch(BaseModel):
    status: str | None = None
    deadline: str | None = None
    headcount: int | None = Field(default=None, ge=1, le=500)
    priority: int | None = Field(default=None, ge=1, le=3)
    note: str | None = None


class StageIn(BaseModel):
    stage: str
    note: str = ""


class FlagIn(BaseModel):
    value: bool


class AlwaysOnIn(BaseModel):
    autostart: bool | None = None
    keep_awake: bool | None = None


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: bool = False            # "ovozli javob" tugmasi: shu javob ovoz bilan


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: bool = False            # nomzodga ovozli xabar


class ActionIn(BaseModel):
    tool: str = Field(min_length=1, max_length=40)
    args: dict = Field(default_factory=dict)
    label: str = Field(default="", max_length=300)
    voice: bool = False


class InviteIn(BaseModel):
    when: str = Field(min_length=1, max_length=200)
    extra: str = ""


class PostIn(BaseModel):
    text: str | None = None
    chats: list[str] | None = None


class DraftIn(BaseModel):
    vacancy: str
    task_id: int | None = None


class UploadIn(BaseModel):
    name: str
    data_b64: str


class PackIn(BaseModel):
    name: str = ""
    data_b64: str = ""


class SetupIn(BaseModel):
    instruction: str = ""
    files: list[UploadIn] = []


class VacancyIn(BaseModel):
    role: str = Field(min_length=2, max_length=120)
    headcount: int = 1
    region: str = ""
    industry: str = ""
    salary: str = ""
    schedule: str = ""
    requirements: str = ""
    notes: str = ""


class VacStatusIn(BaseModel):
    status: str


class AiIn(BaseModel):
    api_key: str | None = None
    model: str | None = None
    chat_model: str | None = None
    tts_model: str | None = None
    stt_model: str | None = None
    rpm: int | None = Field(default=None, ge=1, le=1000)
    report_lang: str | None = None
    daily_budget: float | None = Field(default=None, ge=0, le=99999)   # kunlik AI chegarasi, USD; 0 — yo'q
    max_task_usd: float | None = Field(default=None, ge=0, le=99999)   # 3.0: bitta vazifa chegarasi, USD; 0 — yo'q


class AiTestIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=300)
    model: str | None = None
    chat_model: str | None = None
    tts_model: str | None = None
    stt_model: str | None = None


class ProviderIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=400)    # "" — o'chirish
    base_url: str | None = Field(default=None, max_length=300)   # faqat "custom" uchun


KEY_RE = re.compile(r"[\x21-\x7e]{16,400}")
GEMINI_MODEL_RE = re.compile(r"gemini-[a-z0-9.\-]{2,60}")
MODEL_NAME_RE = re.compile(r"[A-Za-z0-9._/:\-]{1,100}")


def valid_chat_model(val: str) -> bool:
    """Suhbat/asosiy model: "auto", "gemini-..." yoki "provayder:model" (katalogdagi provayder)."""
    if val == providers.AUTO or GEMINI_MODEL_RE.fullmatch(val):
        return True
    pid, sep, name = val.partition(":")
    return bool(sep) and pid in providers.PROVIDERS and pid != "gemini" and bool(MODEL_NAME_RE.fullmatch(name))


def valid_base_url(url: str) -> bool:
    """O'z serveringiz manzili: https://... yoki shu kompyuterdagi server (http://localhost, http://127.0.0.1)."""
    return bool(re.fullmatch(r"https://[A-Za-z0-9.\-]+(:\d{2,5})?(/[A-Za-z0-9._~/\-]*)?", url)
                or re.fullmatch(r"http://(localhost|127\.0\.0\.1)(:\d{2,5})?(/[A-Za-z0-9._~/\-]*)?", url))


def mask_key(key: str | None) -> str:
    """Panelda faqat oxirgi 4 belgi ko'rinadi."""
    return ("••••" + key[-4:]) if key and len(key) >= 8 else ("••••" if key else "")


class VoiceIn(BaseModel):
    replies: str
    voice: str
    owner: str | None = None   # rahbarga ovozli xabar: mirror | always | never (yo'q bo'lsa — o'zgarmaydi)
    speed: str | None = None   # 3.13.0: slow | normal | fast (yo'q bo'lsa — o'zgarmaydi)


class PreviewIn(BaseModel):
    voice: str
    text: str = ""
    speed: str | None = None   # 3.13.0: tanlangan (hali saqlanmagan) tezlikni eshitib ko'rish


class LiveIn(BaseModel):
    live_calls: bool | None = None
    live_model: str | None = Field(default=None, max_length=80)
    live_max_minutes: int | None = None
    live_silence_ms: int | None = None
    live_voice: Literal["auto", "gemini", "eleven"] | None = None     # 3.11.0, 3.12.1: auto


class PronounceItem(BaseModel):
    w: str = Field(max_length=60)
    s: str = Field(max_length=60)


class PronounceIn(BaseModel):
    items: list[PronounceItem] = Field(default_factory=list, max_length=50)


class UpdateSettingsIn(BaseModel):
    auto_update: bool


class CleanupSettingsIn(BaseModel):
    enabled: bool | None = None
    days: int | None = None


class CleanupRunIn(BaseModel):
    ids: list[int]


class ExtTestIn(BaseModel):
    id: str = ""
    title: str = ""
    url: str = ""


class VacFilterIn(BaseModel):
    slug: str
    min_iq: int | None = None
    personality: list[str] = []
    note: str = ""


class ScreeningIn(BaseModel):
    """Saralash tartibi (qisman: berilgan maydonlargina o'zgaradi)."""
    text_first: bool | None = None
    incoming_calls: str | None = None
    order: str | None = None
    call_text: str | None = None
    form_enabled: bool | None = None
    form_message: str | None = None
    tests_enabled: bool | None = None
    tests: list[ExtTestIn] | None = None
    tests_message: str | None = None
    reminder_call: bool | None = None
    reminder_after_hours: float | None = None
    reminder_stages: list[str] | None = None
    offtopic_limit: int | None = None
    ignore_unsuitable: bool | None = None
    filters: list[VacFilterIn] | None = None
    # 2.6.0: halollik, muddatlar va oflayn suhbat
    deadlines: bool | None = None
    deadline_hours: float | None = None
    deadline_max_days: int | None = None
    punctual_bonus: float | None = None
    late_penalty: float | None = None
    honesty_check: bool | None = None
    honesty_message: str | None = None
    head_hr_name: str | None = None
    head_hr_contact: str | None = None
    interview_reminder: bool | None = None
    # 3.6.0: onlayn anketa
    form_mode: str | None = None
    form_sections_off: list[str] | None = Field(default=None, max_length=20)


class FormUploadIn(BaseModel):
    name: str
    data: str                     # base64


class TgCodeIn(BaseModel):
    api_id: int
    api_hash: str = Field(min_length=10, max_length=64)
    phone: str = Field(min_length=5, max_length=20)


class TgSignIn(BaseModel):
    code: str = Field(min_length=3, max_length=12)


class TgPassword(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class ChannelsIn(BaseModel):
    post_chats: list[str] = []
    monitor_chats: list[str] = []
    keywords: list[str] | None = None
    daily_outreach_limit: int = Field(default=15, ge=0, le=200)
    owner_ids: str = ""
    report_chat: str = ""
    # 2.6.0: e'lon kanallari
    ad_placement: bool | None = None
    ad_queries: list[str] | None = None
    ad_min_members: int | None = Field(default=None, ge=0, le=10_000_000)
    ad_daily_contacts: int | None = Field(default=None, ge=0, le=20)


class LinkIn(BaseModel):
    title: str = ""
    url: str = ""


class HoursIn(BaseModel):
    start: str | None = None
    end: str | None = None


class InterviewIn(BaseModel):
    place: str | None = None
    slots: str | None = None
    what_to_bring: str | None = None
    contact_person: str | None = None


class MustIn(BaseModel):
    id: str = ""
    text: str = ""
    ask: str = ""


class TopicIn(BaseModel):
    id: str = ""
    ask: str = ""


class CompanyIn(BaseModel):
    """Qisman yangilash: yuborilmagan (None) maydonlar o'zgarmaydi."""
    name: str | None = Field(default=None, max_length=120)
    industry: str | None = None
    about: str | None = None
    address: str | None = None
    contacts: str | None = None
    office_hours: str | None = None
    links: list[LinkIn] | None = None
    agent_role: str | None = None
    greeting: str | None = None
    tone: str | None = None
    response_sla: str | None = None
    policies: list[str] | None = None
    notify_rejected: bool | None = None
    working_hours: HoursIn | None = None
    utc_offset_hours: float | None = Field(default=None, ge=-12, le=14)
    interview: InterviewIn | None = None
    common_must_have: list[MustIn] | None = None
    common_screening: list[TopicIn] | None = None
    # eski panel (static/app.js) kalitlari
    work_start: str | None = None
    work_end: str | None = None
    utc_offset: float | None = Field(default=None, ge=-12, le=14)


class VacancyPatch(BaseModel):
    """Vakansiyani qisman tahrirlash; yakuniy tekshiruv — config.Vacancy."""
    title: str | None = None
    status: str | None = None
    location: str | None = None
    schedule: str | None = None
    salary: dict | None = None
    duties: list[str] | None = None
    conditions: list[str] | None = None
    description: str | None = None
    aliases: list[str] | None = None
    must_have: list[MustIn] | None = None
    screening: list[TopicIn] | None = None
    criteria: list[dict] | None = None
    test: list[dict] | None = None
    test_weight: float | None = None
    thresholds: dict | None = None


class SimNew(BaseModel):
    name: str = ""
    vacancy: str = ""


class SimSay(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    voice: bool = False


# ------------------------------------------------------------------ 2.8.0: rollar
class RoleSaveIn(BaseModel):
    yaml: str | None = Field(None, max_length=40000)   # YAML paket (yuklash / qo'lda tahrir)
    role: dict | None = None                            # yoki forma maydonlari
    enabled: bool | None = None


class RoleEnableIn(BaseModel):
    enabled: bool


class RoleGenIn(BaseModel):
    description: str = Field(min_length=10, max_length=3000)


class RoutingIn(BaseModel):
    default: str | None = None
    ai: bool | None = None
    channels: dict[str, str] | None = None


class RoleTestIn(BaseModel):
    slug: str = ""
    role: dict | None = None                            # saqlanmagan loyiha ham sinaladi
    dialog: list[dict] = Field(default_factory=list, max_length=60)


class RoleChatPauseIn(BaseModel):
    paused: bool


class RoleItemStatusIn(BaseModel):
    status: str


# ============================================================================ yordamchilar
def _row(c: dict, files: dict[int, int] | None = None) -> dict:
    prof = c.get("profile") or {}

    def pv(k: str):
        v = prof.get(k)
        return v.get("value") if isinstance(v, dict) else v
    return {"id": c["id"], "name": reports.display_name(c), "username": c.get("username"), "phone": c.get("phone"),
            "vacancy": c.get("vacancy"), "stage": c["stage"], "score": c.get("score"), "verdict": c.get("verdict"),
            "ai_paused": bool(c["ai_paused"]), "needs_human": c.get("needs_human"), "channel": c["channel"],
            "source": c.get("source") or "", "updated_at": c.get("updated_at"), "created_at": c.get("created_at"),
            "experience": pv("work_history"), "age": pv("age"), "location": pv("location") or pv("address"),
            "lead_score": (c.get("progress") or {}).get("lead_score"), "outreach_approved": bool(c["outreach_approved"]),
            "files": (files or {}).get(c["id"], 0),
            "duplicate_of": (c.get("progress") or {}).get("duplicate_of")}


def _metrics(db, days: int) -> dict | None:
    try:
        return reports.metrics(db, days)
    except Exception:  # noqa: BLE001 — ko'rsatkichlar bosh sahifani buzmasin
        log.warning("Samaradorlik ko'rsatkichlari hisoblanmadi", exc_info=True)
        return None


def _proposal(prop) -> dict:
    return {"text": prop.text, "summary": prop.patch.summary, "changes": prop.changes,
            "questions": prop.patch.open_questions, "assumptions": prop.patch.assumptions}


def _save_cfg(agent: Agent, mutate, label: str) -> None:
    rec = agent.rec
    cfg = rec.cfg.model_copy(deep=True)
    res = mutate(cfg)
    if isinstance(res, AppConfig):   # mutate yangi sozlama qaytarishi ham mumkin (masalan, address.fix_stale)
        cfg = res
    configio.write_config(rec.settings.config_dir, rec.settings.history_dir, cfg,
                          configio.knowledge_docs(rec.settings.config_dir), label=label)
    rec.reload_config()


def _lines(items: list[str]) -> list[str]:
    out: list[str] = []
    for x in items:
        x = str(x).strip()
        if x and x not in out:
            out.append(x)
    return out[:100]


def _must_rows(rows: list[MustIn]) -> list[dict]:
    """Bo'sh qatorlar tashlanadi; id = clean_id(id yoki matn); takrorlangan id — 400."""
    out = [{"id": configio.clean_id(r.id.strip() or r.text.strip()), "text": r.text.strip(), "ask": r.ask.strip()}
           for r in rows if r.text.strip()]
    return _uniq(out)


def _topic_rows(rows: list[TopicIn]) -> list[dict]:
    out = [{"id": configio.clean_id(r.id.strip() or r.ask.strip()), "ask": r.ask.strip()} for r in rows if r.ask.strip()]
    return _uniq(out)


def _uniq(rows: list[dict]) -> list[dict]:
    seen: set[str] = set()
    for r in rows:
        if r["id"] in seen:
            raise HTTPException(400, f"Takrorlangan id: {r['id']}")
        seen.add(r["id"])
    return rows


def _links(rows: list[LinkIn]) -> list[dict]:
    out = []
    for r in rows:
        title, url = r.title.strip(), r.url.strip()
        if not title and not url:
            continue
        if not re.match(r"^https?://\S+$", url):
            raise HTTPException(400, f"Havola http:// yoki https:// bilan boshlanishi kerak: {url or title}")
        out.append({"title": title, "url": url})
    return out


def _company_json(c) -> dict:
    return {**c.model_dump(mode="json"), "work_start": c.working_hours.start, "work_end": c.working_hours.end,
            "utc_offset": c.utc_offset_hours}


def _vac_detail(rec, slug: str) -> dict:
    v = rec.cfg.vacancy(slug)
    if not v:
        raise HTTPException(404, "not_found")
    return {**v.model_dump(mode="json"), "salary_text": v.salary.text(),
            "location_text": rec.view.vacancies[slug].location,
            "must_have_all": [m.text for m in rec.cfg.must_haves(v)]}


def _vac_list(rec) -> list[dict]:
    counts = rec.db.stage_counts()
    return [{"slug": v.slug, "title": v.title, "status": v.status, "salary": v.salary.text(), "location": v.location,
             "location_text": rec.view.vacancies[v.slug].location, "schedule": v.schedule, "counts": counts.get(v.slug, {}), "criteria": len(v.criteria),
             "must_have": [m.text for m in rec.cfg.must_haves(v)], "tests": len(v.test),
             "thresholds": v.thresholds.model_dump()} for v in rec.cfg.vacancies.values()]


# ============================================================================ ilova
STOP_TIMEOUT = 12   # soniya: agentlarni (Telegram, qo'ng'iroqlar) muloyim to'xtatish chegarasi



def features(rec) -> dict:
    """3.10.0: tanlangan agentning yoqilgan rollariga qarab panel bo'limlari. HR roli yoqilmagan agentda
    nomzodlar, vakansiyalar, saralash va e'lon kanallari ko'rinmaydi; tabrik bo'limi faqat tabrik rollarida."""
    try:
        enabled = rec.roles.enabled()
    except Exception:  # noqa: BLE001 — rollar o'qilmasa eski ko'rinish (hammasi)
        return {"hr": True, "greet": True, "greet_orders": True, "roles": []}
    slugs = list(enabled)
    return {"hr": not slugs or any(r.hr for r in enabled.values()),
            "greet": "tabrikchi" in slugs, "greet_orders": "tabrik-buyurtma" in slugs, "roles": slugs}


def create_app(runtime: Runtime | None = None) -> FastAPI:
    rt = runtime or Runtime(autostart=os.environ.get("HR_AGENT_AUTOSTART", "1") != "0")
    store = get_store()
    tg_logins: dict[str, object] = {}
    try:                         # 3.7.0: o'rnatuvchi qo'ygan agent paketi (alohida dastur) — birinchi ochilishda
        from .. import handover
        handover.apply_pending(store)
    except Exception:  # noqa: BLE001 — paket buzuq bo'lsa ham panel ochilsin
        logging.getLogger("recruiter").exception("Agent paketi ochilmadi")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if rt.autostart:   # panel ochilmasa ham agentlar Telegramda ishlayveradi
            for ws in list_workspaces():
                try:
                    await rt.get(ws)
                except Exception:  # noqa: BLE001
                    log.exception("Agent ishga tushmadi: %s", ws)
        cb = getattr(app.state, "on_started", None)
        if cb:
            cb()
        upd_task = None
        if rt.autostart and os.environ.get("HR_AGENT_UPDATES", "1") != "0":
            upd_task = asyncio.create_task(app.state.updater.run(), name="updater")
        usage_task = None
        if rt.autostart:   # 3.8.0: berilgan nusxa egasiga ish holatini yuboradi (sozlanmagan bo'lsa darhol tugaydi)
            from .. import usage
            usage_task = asyncio.create_task(usage.loop(store, rt), name="usage-report")
        if rt.autostart:   # Telegram uzilsa yoki ulanmasa — o'zi qayta ulanadi
            rt.start_watchdog()
        if rt.autostart:   # 2.11.0: ochiq manzil (oldin yoqilgan bo'lsa) — WhatsApp/Instagram xabarlari uchun
            await TUNNEL.autostart()
        yield
        try:
            await TUNNEL.stop(remember=False)
        except Exception:  # noqa: BLE001
            log.exception("Tunnel to'xtatilmadi")
        if upd_task is not None:
            upd_task.cancel()
        if usage_task is not None:
            usage_task.cancel()
        try:   # yopilish osilib qolsa yangilanish o'rnatuvchisi band fayllarni almashtira olmaydi
            await asyncio.wait_for(rt.stop_all(), STOP_TIMEOUT)
        except asyncio.TimeoutError:
            log.warning("Agentlar %s soniyada to'xtamadi — yopilish davom etadi", STOP_TIMEOUT)

    app = FastAPI(title="HR-Agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.runtime = rt

    def _shutdown() -> None:   # __main__.serve() o'rnatadi; testlarda yo'q
        fn = getattr(app.state, "request_shutdown", None)
        if fn:
            fn()
    app.state.updater = updater.Updater(calls_active=rt.call_active, shutdown=_shutdown)
    app.state.gemini_transport = None   # testlarda soxta Google serveri

    # ------------------------------------------------------------------ kirish
    def current_user(request: Request) -> dict:
        user = store.session_user(request.cookies.get(COOKIE, ""))
        if not user:
            raise HTTPException(401, "auth")
        return user

    def admin_only(user: dict = Depends(current_user)) -> dict:
        if user["role"] != "admin":
            raise HTTPException(403, "admin_only")
        return user

    async def agent_of(user: dict = Depends(current_user)) -> Agent:
        ws = agents.active(store, user)   # 3.2.0: tanlangan agent (o'z Telegrami, kanallari, bazasi bilan)
        if not ws or ws not in list_workspaces():
            raise HTTPException(409, "no_workspace")
        return await rt.get(ws)

    def set_cookie(resp: Response, token: str) -> None:
        resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=30 * 86400, path="/")

    def user_json(u: dict) -> dict:
        return {k: u.get(k) for k in ("id", "name", "username", "role", "lang", "workspace")}

    def asset_stamp() -> str:
        # Fayllar o'zgarsa, brauzer/WebView eski JS/CSS ni keshdan olmasligi uchun.
        newest = max((f.stat().st_mtime_ns for f in STATIC.glob("*.*")), default=0)
        return f"{__version__}-{newest % 10**9}"

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        v = asset_stamp()
        for name in ("app.css", "i18n.js", "app.js"):
            html = html.replace(f'/static/{name}"', f'/static/{name}?v={v}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def static_revalidate(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/static/") and not request.url.path.startswith("/static/fonts/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.middleware("http")
    async def public_gate(request: Request, call_next):
        # 2.11.0: tunnel (internet) orqali faqat webhook va sayt chati ochiq — panel, API, fayllar yopiq
        if channels_api.is_public(request) and not channels_api.public_allowed(request.url.path):
            return Response("Not found", status_code=404, media_type="text/plain")
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/auth/state")
    def auth_state(request: Request) -> dict:
        u = store.session_user(request.cookies.get(COOKIE, ""))
        from .. import handover
        lock = handover.locked(store)
        from .. import branding
        return {"setup": store.user_count() == 0, "user": user_json(u) if u else None, "templates": list_templates(),
                "instance": instance.instance_id(),
                "brand": branding.get(store, (u or {}).get("workspace") or None),
                "locked": {k: lock.get(k, "") for k in ("name", "role_title", "company")} if lock else None}

    @app.post("/api/auth/register")
    def register(body: RegisterIn, response: Response) -> dict:
        """Birinchi ishga tushirish: administrator va uning agenti (kompaniya) yaratiladi."""
        if store.user_count() > 0:
            raise HTTPException(403, "already_setup")
        from .. import handover
        lock = handover.locked(store)
        if lock:                     # 3.7.0: alohida dastur — rahbar paketdagi agentga bog'lanadi
            ws = lock["workspace"]
        else:
            if not body.company.strip():
                raise HTTPException(400, "company_required")
            tpl = resolve_template(body.template)
            ws = unique_slug(slugify(body.company) or "agent")
            create_workspace(ws, template=tpl, company_name=body.company.strip())
        lang = body.lang if body.lang in LANGS else "uz"
        try:
            u = store.create_user(body.username, body.name, body.password, workspace=ws, role="admin", lang=lang)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        store.set(ws, "report_lang", lang)
        set_cookie(response, store.new_session(u["id"]))
        return {"user": user_json(u)}

    @app.post("/api/auth/login")
    def login(body: LoginIn, response: Response) -> dict:
        token = store.login(body.username, body.password)
        if not token:
            raise HTTPException(401, "bad_login")
        set_cookie(response, token)
        return {"user": user_json(store.session_user(token))}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict:
        store.logout(request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    # ------------------------------------------------------------------ men
    @app.get("/api/me")
    async def me(user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        return {"user": user_json(user), "company": rec.cfg.company.name, "workspace": rec.settings.workspace,
                "status": agent.status(), "hotkeys": store.get(f"user:{user['id']}", "hotkeys", {}, inherit=False),
                "vacancies": [{"slug": v.slug, "title": v.title, "status": v.status} for v in rec.cfg.vacancies.values()],
                "stages": ORDER, "ai_status": rec.llm.status(),
                "brand": branding.get(store, user.get("workspace") or rec.settings.workspace),
                "features": features(rec)}

    @app.post("/api/brand")
    def save_brand(body: BrandIn, user: dict = Depends(admin_only)) -> dict:
        """3.8.1: panel nomi va logosi (kompaniya administratori)."""
        ws = user.get("workspace")
        if not ws:
            raise HTTPException(409, "no_workspace")
        try:
            return branding.save(store, ws, name=body.name, logo=body.logo, keep_logo=body.keep_logo)
        except branding.BrandError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/me")
    def update_me(body: MeIn, user: dict = Depends(current_user)) -> dict:
        fields: dict = {}
        if body.lang in LANGS:
            fields["lang"] = body.lang
            if user.get("workspace"):
                for ws in agents.family(store, user["workspace"]):
                    store.set(ws, "report_lang", body.lang)
                    live = rt.agents.get(ws)   # ishlab turgan agent tilni darhol olsin
                    if live is not None:
                        live.rec.set_report_lang(body.lang)
        if body.name:
            fields["name"] = body.name.strip()[:80]
        if body.password:
            if len(body.password) < 6:
                raise HTTPException(400, "password_short")
            fields["password"] = body.password
        if fields:
            store.update_user(user["id"], **fields)
        if body.hotkeys is not None:
            store.set(f"user:{user['id']}", "hotkeys", {k[:20]: v[:20] for k, v in body.hotkeys.items()})
        return {"ok": True}

    @app.post("/api/pause")
    async def pause_all(body: FlagIn, agent: Agent = Depends(agent_of)) -> dict:
        """'0' tugmasi: AI hamma nomzodlar bilan suhbatni vaqtincha to'xtatadi (xabarlar saqlanadi)."""
        agent.rec.paused = body.value
        store.set(agent.workspace, "ai_paused", True if body.value else None)
        agent.rec.db.log(None, "ai_paused", "all:on" if body.value else "all:off")
        # 2.12.0: telefon raqami agentdan darhol uziladi / qayta ulanadi (javobni kutib turmaymiz)
        channels_api._spawn(_phone_reconcile(agent))
        return {"paused": body.value}

    async def _phone_reconcile(agent: Agent) -> None:
        from ..phone import PhoneError, service as phone_service
        svc = phone_service(agent.rec)
        try:
            await svc.reconcile()
        except PhoneError as e:
            svc._fail(e)
        except Exception:  # noqa: BLE001
            log.exception("Pauza: telefon raqami holati yangilanmadi")

    # ------------------------------------------------------------------ bosh sahifa
    @app.get("/api/overview")
    def overview(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        counts = rec.db.stage_counts()
        totals: dict[str, int] = {}
        for st in counts.values():
            for k, n in st.items():
                totals[k] = totals.get(k, 0) + n
        day = local_now(rec.cfg.company.utc_offset_hours).replace(hour=0, minute=0, second=0, microsecond=0)
        leads = [c for c in rec.db.list_candidates(stages=["lead"], limit=500) if not c["outreach_approved"]]
        drafts = rec.db.list_posts(("draft",))
        attention = [_row(c) for c in rec.db.list_candidates(limit=300, order="updated")
                     if c.get("needs_human") and c["stage"] not in ("hired", "rejected", "not_candidate")][:8]
        return {"kpi": {"today": rec.db.count_created_since(day),
                        "week": rec.db.count_created_since(day - timedelta(days=6)),
                        "talking": sum(totals.get(s, 0) for s in IN_PROGRESS), "shortlisted": totals.get("shortlisted", 0),
                        "interview": totals.get("interview", 0), "hired": totals.get("hired", 0),
                        "approvals": len(leads) + len(drafts)},
                "tasks": hiring.tasks_with_progress(rec, ("active", "ready")),
                "attention": attention, "cost": reports.cost_summary(rec.db, budget=rec.settings.daily_budget_usd), "status": agent.status(),
                "metrics": _metrics(rec.db, 30), "has_vacancies": rec.has_config()}

    @app.get("/api/metrics")
    def metrics(days: int = 30, agent: Agent = Depends(agent_of)) -> dict:
        return _metrics(agent.rec.db, max(1, min(365, days))) or {}

    @app.get("/api/activity")
    def activity(limit: int = 30, agent: Agent = Depends(agent_of)) -> list[dict]:
        out = []
        for e in agent.rec.db.recent_events(max(1, min(100, limit))):
            name = e.get("full_name") or (f"@{e['username']}" if e.get("username") else "")
            out.append({"at": e["created_at"], "kind": e["kind"], "detail": e.get("detail") or "",
                        "candidate_id": e.get("candidate_id"), "name": name})
        return out

    # ------------------------------------------------------------------ topshiriqlar
    @app.get("/api/tasks")
    def tasks(all: bool = False, agent: Agent = Depends(agent_of)) -> list[dict]:  # noqa: A002
        return hiring.tasks_with_progress(agent.rec, None if all else ("active", "ready"))

    @app.post("/api/tasks")
    def add_task(body: TaskIn, user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        if body.vacancy not in rec.cfg.vacancies:
            raise HTTPException(400, "vacancy_not_found")
        try:
            d = date.fromisoformat(body.deadline)
        except ValueError as e:
            raise HTTPException(400, "bad_date") from e
        if d < date.today() - timedelta(days=1):
            raise HTTPException(400, "deadline_past")
        t = rec.db.add_task(body.vacancy, body.headcount, body.deadline, body.priority, body.note.strip(),
                            created_by=user["username"])
        if rec.cfg.vacancies[body.vacancy].status != "open":
            _save_cfg(agent, lambda c: setattr(c.vacancies[body.vacancy], "status", "open"), "vakansiya ochildi")
        return {**t, "progress": hiring.progress(rec, t)}

    @app.patch("/api/tasks/{tid}")
    def patch_task(tid: int, body: TaskPatch, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        if not rec.db.get_task(tid):
            raise HTTPException(404, "not_found")
        fields = body.model_dump(exclude_none=True)
        if "status" in fields and fields["status"] not in ("active", "ready", "delivered", "cancelled"):
            raise HTTPException(400, "bad_status")
        if "deadline" in fields:
            try:
                date.fromisoformat(fields["deadline"])
            except ValueError as e:
                raise HTTPException(400, "bad_date") from e
        t = rec.db.update_task(tid, **fields)
        return {**t, "progress": hiring.progress(rec, t)}  # type: ignore[dict-item,arg-type]

    # ------------------------------------------------------------------ rahbar topshiriqlari (rejalar)
    @app.get("/api/plans")
    def plans(all: bool = False, agent: Agent = Depends(agent_of)) -> list[dict]:  # noqa: A002
        rows = agent.rec.db.list_plans(None if all else planner.ACTIVE, limit=50)
        return [planner.plan_json(p) for p in rows]

    @app.post("/api/plans")
    async def plan_create(body: TextIn, user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        try:
            plan = await planner.create_plan(agent.rec, body.text, source="panel", created_by=f"panel:{user['id']}")
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return planner.plan_json(plan)

    @app.post("/api/plans/{pid}/revise")
    async def plan_revise(pid: int, body: TextIn, agent: Agent = Depends(agent_of)) -> dict:
        try:
            plan = await planner.revise_plan(agent.rec, pid, body.text)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return planner.plan_json(plan)

    @app.post("/api/plans/{pid}/{action}")
    def plan_action(pid: int, action: str, agent: Agent = Depends(agent_of)) -> dict:
        fn = {"approve": planner.approve, "cancel": planner.cancel, "pause": planner.pause,
              "resume": planner.resume}.get(action)
        if fn is None:
            raise HTTPException(404, "not_found")
        if not agent.rec.db.get_plan(pid):
            raise HTTPException(404, "not_found")
        try:
            return planner.plan_json(fn(agent.rec, pid))
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/tasks/{tid}/handoff")
    def handoff(tid: int, agent: Agent = Depends(agent_of)) -> dict:
        try:
            files = hiring.handoff(agent.rec, tid)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return {"files": [{"name": p.name, "url": f"/api/reports/{p.name}"} for p in files]}

    @app.get("/api/tasks/{tid}/shortlist")
    def task_shortlist(tid: int, agent: Agent = Depends(agent_of)) -> list[dict]:
        rec = agent.rec
        t = rec.db.get_task(tid)
        if not t:
            raise HTTPException(404, "not_found")
        files = rec.db.file_counts()
        out = []
        for c, ev in reports.ranked(rec.db, t["vacancy"], ("shortlisted", "reserve")):
            d = ev.get("data") or {}
            out.append({**_row(c, files), "total": ev["total"], "verdict": ev["verdict"],
                        "summary": d.get("summary", ""), "strengths": (d.get("strengths") or [])[:3],
                        "risks": (d.get("risks") or [])[:3]})
        return out

    @app.get("/api/reports/{name}")
    def report_file(name: str, agent: Agent = Depends(agent_of)) -> FileResponse:
        base = agent.rec.settings.reports_dir.resolve()
        p = (base / name).resolve()
        if p.parent != base or not p.is_file():
            raise HTTPException(404, "not_found")
        return FileResponse(p, filename=p.name)

    @app.get("/api/export/xlsx")
    def export_xlsx(vacancy: str = "", agent: Agent = Depends(agent_of)) -> FileResponse:
        rec = agent.rec
        if vacancy and vacancy not in rec.cfg.vacancies:
            raise HTTPException(404, "not_found")
        p = reports.export_xlsx(rec.cfg, rec.db, rec.settings.reports_dir, vacancy or None)
        return FileResponse(p, filename=p.name)

    # ------------------------------------------------------------------ nomzodlar
    def cand_or_404(rec, cid: int) -> dict:
        c = rec.db.get_candidate(cid)
        if not c:
            raise HTTPException(404, "not_found")
        return c

    def can_send(rec, cand: dict) -> None:
        """Nomzodga xabar faqat kanal ulangan bo'lsa ketadi — aks holda HR "yuborildi" deb adashmasin."""
        if cand["channel"] != "simulator" and cand["channel"] not in rec.senders:
            raise HTTPException(409, "telegram_off")

    @app.get("/api/candidates")
    def candidates(vacancy: str = "", stage: str = "", q: str = "", agent: Agent = Depends(agent_of)) -> list[dict]:
        rec = agent.rec
        stages = [s for s in stage.split(",") if s in STAGES] or None
        rows = rec.db.list_candidates(vacancy=vacancy or None, stages=stages, limit=3000, order="updated")
        rows = [c for c in rows if c["channel"] != "simulator"]
        ql = q.strip().lower().lstrip("@")
        if ql:
            rows = [c for c in rows if ql in " ".join(str(c.get(k) or "") for k in
                                                      ("full_name", "username", "phone", "id")).lower()]
        files = rec.db.file_counts()
        return [_row(c, files) for c in rows]

    def candidate_payload(rec, cid: int) -> dict:
        c = cand_or_404(rec, cid)
        v = rec.cfg.vacancy(c.get("vacancy"))
        crit = {k.id: {"title": k.title, "weight": k.weight} for k in v.criteria} if v else {}
        return {"candidate": {**_row(c), "profile": c.get("profile") or {}, "source_text": c.get("source_text"),
                              "interview_at": c.get("interview_at"), "language": c.get("language"),
                              "form_mode": (c.get("progress") or {}).get("form_mode") or "",
                              "form_link": bool((c.get("progress") or {}).get("form_token"))},
                "vacancy_title": v.title if v else None, "criteria": crit,
                "evaluation": rec.db.latest_evaluation(cid),
                "messages": [m for m in rec.db.get_messages(cid) if m["role"] != "note"][-200:],
                "files": rec.db.list_files(cid), "events": rec.db.events(cid, 40)}

    @app.get("/api/candidates/{cid}")
    def candidate(cid: int, agent: Agent = Depends(agent_of)) -> dict:
        return candidate_payload(agent.rec, cid)

    @app.get("/api/files/{fid}")
    def file_download(fid: int, inline: bool = False, agent: Agent = Depends(agent_of)) -> FileResponse:
        rec = agent.rec
        f = rec.db.get_file(fid)
        if not f:
            raise HTTPException(404, "not_found")
        base = rec.settings.files_dir.resolve()
        p = (base / f["path"]).resolve()
        if base not in p.parents or not p.is_file():
            raise HTTPException(404, "not_found")
        return FileResponse(p, filename=f["name"], content_disposition_type="inline" if inline else "attachment")

    @app.post("/api/candidates/{cid}/stage")
    def set_stage(cid: int, body: StageIn, user: dict = Depends(current_user),
                  agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        cand_or_404(rec, cid)
        if body.stage not in STAGES:
            raise HTTPException(400, "bad_stage")
        rec.db.set_stage(cid, body.stage, f"{user['username']}: {body.note}".strip(": "))
        return {"ok": True}

    @app.post("/api/candidates/{cid}/pause")
    def pause(cid: int, body: FlagIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        cand_or_404(rec, cid)
        rec.db.update_candidate(cid, ai_paused=body.value, **({} if body.value else {"needs_human": None}))
        rec.db.log(cid, "ai_paused", "on" if body.value else "off")
        return {"ok": True}

    @app.post("/api/candidates/{cid}/evaluate")
    async def evaluate(cid: int, agent: Agent = Depends(agent_of)) -> dict:
        cand_or_404(agent.rec, cid)
        res = await agent.rec.evaluate_and_notify(cid)
        if res is None:
            raise HTTPException(400, "evaluate_failed")
        return res

    @app.post("/api/candidates/{cid}/message")
    async def message(cid: int, body: MessageIn, agent: Agent = Depends(agent_of)) -> dict:
        can_send(agent.rec, cand_or_404(agent.rec, cid))
        try:
            spoke = await agent.rec.send_from_hr(cid, body.text.strip(), voice=body.voice)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"send_failed: {e}") from e
        return {"ok": True, "voice": spoke}

    @app.post("/api/candidates/{cid}/invite")
    async def invite(cid: int, body: InviteIn, agent: Agent = Depends(agent_of)) -> dict:
        can_send(agent.rec, cand_or_404(agent.rec, cid))
        try:
            text = await agent.rec.invite_to_interview(cid, body.when, body.extra)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"send_failed: {e}") from e
        return {"ok": True, "text": text}

    @app.post("/api/candidates/{cid}/reject")
    async def reject(cid: int, body: FlagIn, agent: Agent = Depends(agent_of)) -> dict:
        """Rad etish; value=true bo'lsa nomzodga muloyim javob ham yuboriladi."""
        rec = agent.rec
        cand = cand_or_404(rec, cid)
        if body.value:
            can_send(rec, cand)
        rec.db.set_stage(cid, "rejected", "HR: rad etildi")
        sent = None
        if body.value:
            try:
                sent = await rec.send_rejection(cid)
            except Exception as e:  # noqa: BLE001
                raise HTTPException(400, f"send_failed: {e}") from e
        return {"ok": True, "sent": sent}

    # ------------------------------------------------------------------ 2.8.0: rollar
    def no_role_change() -> None:
        """3.8.3: berilgan (qulflangan) dasturda rollar paketdagidek qoladi — qo'shish, yoqish, yo'naltirish yo'q."""
        from .. import handover
        if handover.locked(store):
            raise HTTPException(403, "locked")

    def _role_json(book, slug: str, role, enabled: set[str], counts: dict) -> dict:
        return {**role.public(), "title": role.title(), "enabled": slug in enabled,
                "builtin": book.is_builtin(slug), "modified": book.is_modified(slug),
                "counts": counts.get(slug, {})}

    def _role_in(body: RoleSaveIn | RoleTestIn, slug: str | None = None):
        if isinstance(body, RoleSaveIn) and body.yaml is not None:
            role = parse_role(body.yaml)
        elif body.role is not None:
            data = dict(body.role)
            if slug:
                data["slug"] = slug
            role = parse_role(data)
        else:
            raise RoleError("Rol ma'lumoti yo'q")
        if slug and role.slug != slug:
            raise RoleError("slug o'zgartirilmaydi — yangi rol sifatida saqlang")
        return role

    @app.get("/api/roles")
    def roles_list(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        book, counts = rec.roles, rec.role_chats.counts()
        enabled = set(book.enabled_slugs())
        roles = [_role_json(book, s, r, enabled, counts) for s, r in book.all().items()]
        roles.sort(key=lambda r: (not r["hr"], not r["enabled"], not r["builtin"], r["title"].lower()))
        return {"roles": roles, "routing": load_routing(rec.db), "record_kinds": list(RECORD_KINDS),
                "channels": sorted(set(rec.senders) | set(rec.role_senders) - {"simulator"}),
                "max": MAX_ROLES}

    @app.get("/api/roles/{slug}")
    def role_get(slug: str, agent: Agent = Depends(agent_of)) -> dict:
        book = agent.rec.roles
        role = book.get(slug)
        if role is None:
            raise HTTPException(404, "not_found")
        return {**_role_json(book, slug, role, set(book.enabled_slugs()), agent.rec.role_chats.counts()),
                "yaml": to_yaml(role)}

    @app.post("/api/roles")
    def role_create(body: RoleSaveIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        book = agent.rec.roles
        try:
            role = _role_in(body)
            if book.get(role.slug) is not None:
                raise RoleError("Bu slug band — boshqa nom tanlang")
            if body.enabled:
                billing_api.check_role_enable(book, role.slug)
            book.save(role, enable=bool(body.enabled))
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "slug": role.slug}

    @app.put("/api/roles/{slug}")
    def role_update(slug: str, body: RoleSaveIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        book = agent.rec.roles
        cur = book.get(slug)
        if cur is None:
            raise HTTPException(404, "not_found")
        try:
            new = _role_in(body, slug)
            if cur.hr:   # HR xulq-atvori Vakansiyalar/Sozlamalarda; bu yerda faqat yo'naltirish so'zlari
                new = cur.model_copy(update={"keywords": new.keywords})
            if body.enabled:
                billing_api.check_role_enable(book, slug)
            book.save(new)
            if body.enabled is not None:
                book.set_enabled(slug, body.enabled)
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True}

    @app.delete("/api/roles/{slug}")
    def role_delete(slug: str, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        try:
            how = agent.rec.roles.delete(slug)
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "result": how}

    @app.post("/api/roles/{slug}/enabled")
    def role_enable(slug: str, body: RoleEnableIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        try:
            if body.enabled:
                billing_api.check_role_enable(agent.rec.roles, slug)
            agent.rec.roles.set_enabled(slug, body.enabled)
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "enabled": agent.rec.roles.enabled_slugs()}

    @app.post("/api/roles/{slug}/copy")
    def role_copy(slug: str, me_: dict = Depends(current_user), agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        try:
            role = agent.rec.roles.copy(slug, me_.get("lang") or "uz")
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "slug": role.slug}

    @app.post("/api/roles-generate")
    async def role_generate(body: RoleGenIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        """AI tavsifdan rol loyihasini tuzadi — saqlanmaydi, rahbar ko'rib chiqib saqlaydi."""
        try:
            role = await generate_role(agent.rec, body.description.strip())
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return {"role": role.public(), "yaml": to_yaml(role)}

    @app.post("/api/roles-yaml")
    def role_yaml(body: RoleSaveIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        """Tahrirlovchi uchun: forma ↔ YAML o'girish va tekshirish. Hech narsa saqlanmaydi."""
        try:
            role = _role_in(body)
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        return {"role": role.public(), "yaml": to_yaml(role)}

    @app.post("/api/roles-routing")
    def role_routing(body: RoutingIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        rec = agent.rec
        known = rec.roles.all()
        data = body.model_dump(exclude_none=True)
        for slug in [data.get("default", "")] + list((data.get("channels") or {}).values()):
            if slug and slug not in known:
                raise HTTPException(400, "unknown_role")
        return {"ok": True, "routing": save_routing(rec.db, data)}

    @app.post("/api/roles-test")
    async def role_test(body: RoleTestIn, agent: Agent = Depends(agent_of), _l: None = Depends(no_role_change)) -> dict:
        """Sinov suhbati: hech narsa saqlanmaydi va hech kimga yuborilmaydi."""
        rec = agent.rec
        try:
            role = _role_in(body) if body.role is not None else rec.roles.get(body.slug)
        except RoleError as e:
            raise HTTPException(400, str(e)) from e
        if role is None:
            raise HTTPException(404, "not_found")
        if role.hr:
            raise HTTPException(400, "hr_use_simulator")
        dialog = [{"direction": "in" if d.get("direction") == "in" else "out", "text": str(d.get("text", ""))[:2000]}
                  for d in body.dialog if str(d.get("text", "")).strip()]
        if not dialog or dialog[-1]["direction"] != "in":
            raise HTTPException(400, "empty")
        try:
            turn = await rec.role_agent.preview(role, dialog)
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return turn.model_dump()

    def role_chat_or_404(rec, chat_id: int) -> dict:
        chat = rec.role_chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, "not_found")
        return chat

    @app.get("/api/role-chats")
    def role_chats(role: str = "", status: str = "", agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        st = status if status in CHAT_STATUSES else None
        return {"chats": rec.role_chats.list(role=role or None, status=st), "counts": rec.role_chats.counts()}

    @app.get("/api/role-chats/{chat_id}")
    def role_chat(chat_id: int, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        chat = role_chat_or_404(rec, chat_id)
        role = rec.roles.get(chat["role"])
        return {"chat": chat, "role_title": role.title() if role else chat["role"],
                "messages": rec.role_chats.messages(chat_id, limit=500),
                "items": rec.role_chats.items(chat_id=chat_id), "can_send": chat["channel"] in rec.role_senders}

    @app.post("/api/role-chats/{chat_id}/pause")
    def role_chat_pause(chat_id: int, body: RoleChatPauseIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        chat = role_chat_or_404(rec, chat_id)
        fields: dict = {"ai_paused": body.paused}
        if not body.paused:   # AI qayta yoqildi — suhbat ochiq, uzatish va xato hisoblari nolga
            fields.update(status="open", fails=0)
            role = rec.roles.get(chat["role"])
            if role and chat["turns"] >= role.max_turns:
                fields["turns"] = 0
        rec.role_chats.update(chat_id, **fields)
        return {"ok": True}

    @app.post("/api/role-chats/{chat_id}/message")
    async def role_chat_message(chat_id: int, body: TextIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        chat = role_chat_or_404(rec, chat_id)
        if chat["channel"] not in rec.role_senders:
            raise HTTPException(409, "telegram_off")
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "empty")
        if not await rec.role_send_manual(chat_id, text):
            raise HTTPException(502, "send_failed")
        return {"ok": True}

    @app.get("/api/role-chats/{chat_id}/export")
    def role_chat_export(chat_id: int, agent: Agent = Depends(agent_of)) -> Response:
        rec = agent.rec
        role_chat_or_404(rec, chat_id)
        body = json.dumps(rec.role_chats.export_chat(chat_id), ensure_ascii=False, indent=2)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="suhbat-{chat_id}.json"'})

    @app.delete("/api/role-chats/{chat_id}")
    def role_chat_delete(chat_id: int, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        role_chat_or_404(rec, chat_id)
        rec.skillpacks_runs.delete_for_chat(chat_id)   # shablon natijalari (shaxsiy ma'lumot) ham
        rec.role_chats.delete_chat(chat_id)
        return {"ok": True}

    @app.get("/api/role-items")
    def role_items(status: str = "", role: str = "", agent: Agent = Depends(agent_of)) -> dict:
        st = status if status in ITEM_STATUSES else None
        return {"items": agent.rec.role_chats.items(status=st, role=role or None)}

    @app.post("/api/role-items/{item_id}/status")
    def role_item_status(item_id: int, body: RoleItemStatusIn, agent: Agent = Depends(agent_of)) -> dict:
        if body.status not in ITEM_STATUSES:
            raise HTTPException(400, "bad_status")
        if not agent.rec.role_chats.set_item_status(item_id, body.status):
            raise HTTPException(404, "not_found")
        return {"ok": True}

    skills_api.register(app, agent_of=agent_of, current_user=current_user, admin_only=admin_only)
    connectors_api.register(app, agent_of=agent_of, admin_only=admin_only, runtime_get=rt.get)
    channels_api.register(app, agent_of=agent_of, admin_only=admin_only, runtime_get=rt.get,
                          workspaces=list_workspaces)
    phone_api.register(app, agent_of=agent_of, admin_only=admin_only, runtime_get=rt.get,
                       workspaces=list_workspaces)
    anketa_api.register(app, agent_of=agent_of, admin_only=admin_only, runtime_get=rt.get,
                        workspaces=list_workspaces)
    help_api.register(app, agent_of=agent_of, admin_only=admin_only, current_user=current_user)
    billing_api.register(app, agent_of=agent_of, admin_only=admin_only, current_user=current_user)
    ustoz_api.register(app, agent_of=agent_of, admin_only=admin_only)
    contacts_api.register(app, agent_of=agent_of, current_user=current_user)
    greetings_api.register(app, agent_of=agent_of, current_user=current_user)   # 3.9.0
    agents_api.register(app, current_user=current_user, admin_only=admin_only, runtime_get=rt.get,
                        runtime_drop=rt.drop, store=store, save_cfg=_save_cfg)
    handover_api.register(app, current_user=current_user, admin_only=admin_only, runtime_get=rt.get, store=store)

    # ------------------------------------------------------------------ tasdiqlar
    @app.get("/api/approvals")
    def approvals(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        leads = [{**_row(c), "source_text": (c.get("source_text") or "")[:600],
                  "lead_summary": (c.get("progress") or {}).get("lead_summary", "")}
                 for c in rec.db.list_candidates(stages=["lead"], limit=300, order="updated")
                 if not c["outreach_approved"]]
        return {"leads": leads, "posts": rec.db.list_posts(("draft", "failed")),
                "post_chats": [str(c) for c in rec.cfg.sources.post_chats],
                "daily_limit": rec.cfg.sources.daily_outreach_limit, "can_post": agent.telegram is not None}

    @app.post("/api/leads/{cid}/approve")
    def approve_lead(cid: int, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        cand_or_404(rec, cid)
        rec.db.update_candidate(cid, outreach_approved=True)
        rec.db.log(cid, "outreach_approved", "")
        return {"ok": True}

    @app.post("/api/leads/{cid}/skip")
    def skip_lead(cid: int, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        cand_or_404(rec, cid)
        rec.db.set_stage(cid, "not_candidate", "HR: topilgan nomzod o'tkazib yuborildi")
        return {"ok": True}

    @app.post("/api/posts/draft")
    async def post_draft(body: DraftIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        if body.vacancy not in rec.cfg.vacancies:
            raise HTTPException(404, "vacancy_not_found")
        link = agent.telegram.apply_link(0) if agent.telegram else ""
        try:
            return await hiring.draft_post(rec, body.vacancy, body.task_id, link)
        except LLMError as e:
            raise HTTPException(502, str(e)) from e

    @app.post("/api/posts/{pid}")
    def post_edit(pid: int, body: PostIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        p = rec.db.get_post(pid)
        if not p or p["status"] not in ("draft", "failed"):
            raise HTTPException(404, "not_found")
        fields: dict = {}
        if body.text is not None:
            fields["text"] = body.text.strip()[:4000]
        if body.chats is not None:
            fields["chats"] = _lines(body.chats)
        return rec.db.update_post(pid, **fields)  # type: ignore[return-value]

    @app.post("/api/posts/{pid}/publish")
    async def post_publish(pid: int, agent: Agent = Depends(agent_of)) -> dict:
        """Panel foydalanuvchisi tasdiqladi → e'lon tanlangan kanallarga chiqadi."""
        rec = agent.rec
        p = rec.db.get_post(pid)
        if not p or p["status"] not in ("draft", "failed"):
            raise HTTPException(404, "not_found")
        if agent.telegram is None:
            raise HTTPException(409, "telegram_off")
        if not p["chats"]:
            raise HTTPException(400, "no_chats")
        rec.db.update_post(pid, status="sending")
        result = await agent.telegram.publish(p)
        ok = any(v == "ok" for v in result.values())
        p = rec.db.update_post(pid, status="sent" if ok else "failed", result=result, sent_at=now_iso())
        rec.db.log(None, "post_sent" if ok else "post_failed",
                   f"#{pid} " + ", ".join(f"{k}: {v}" for k, v in result.items())[:400])
        return p  # type: ignore[return-value]

    @app.post("/api/posts/{pid}/reject")
    def post_reject(pid: int, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        if not rec.db.get_post(pid):
            raise HTTPException(404, "not_found")
        return rec.db.update_post(pid, status="rejected")  # type: ignore[return-value]

    @app.get("/api/channels")
    def channels(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        return {"ranking": hiring.channel_ranking(rec), "post_chats": [str(c) for c in rec.cfg.sources.post_chats],
                "monitor_chats": [str(c) for c in rec.cfg.sources.monitor_chats],
                "keywords": rec.cfg.sources.keywords, "daily_outreach_limit": rec.cfg.sources.daily_outreach_limit,
                "owner_ids": ", ".join(map(str, rec.settings.tg_owner_ids)),
                "report_chat": rec.settings.tg_report_chat or "",
                "ad_placement": rec.cfg.sources.ad_placement, "ad_queries": rec.cfg.sources.ad_queries,
                "ad_min_members": rec.cfg.sources.ad_min_members, "ad_daily_contacts": rec.cfg.sources.ad_daily_contacts,
                "ads": _ads_json(rec)}

    def _ads_json(rec) -> list[dict]:
        from .. import adplace
        eff = {r["id"]: r for r in adplace.effectiveness(rec)}
        out = []
        for c in rec.db.list_ad_channels(limit=100):
            e = eff.get(c["id"], {})
            out.append({k: c[k] for k in ("id", "ref", "title", "kind", "members", "posts_per_day", "job_share",
                                          "admin", "vacancy", "status", "price", "terms")}
                       | {"candidates": e.get("candidates", 0), "shortlisted": e.get("shortlisted", 0),
                          "per_shortlisted": e.get("per_shortlisted"), "currency": c["currency"]})
        return out

    @app.post("/api/ads/{aid}/{action}")
    async def ad_action(aid: int, action: str, agent: Agent = Depends(agent_of)) -> dict:
        """2.6.0: panel tugmalari — adminga yozishga ruxsat, o'tkazish, to'landi, to'lamaymiz."""
        from .. import adplace
        cmd = {"approve": "/kanal_ok", "skip": "/kanal_yoq", "paid": "/tolandi", "nopay": "/tolamaymiz"}.get(action)
        if cmd is None:
            raise HTTPException(404, "not_found")
        if not agent.rec.db.get_ad_channel(aid):
            raise HTTPException(404, "not_found")
        msg = await adplace.command(agent.rec, f"{cmd} {aid}", by="owner")
        return {"message": msg, "ads": _ads_json(agent.rec)}

    @app.get("/api/channels/search")
    async def channel_search(q: str, agent: Agent = Depends(agent_of)) -> list[dict]:
        if agent.telegram is None:
            raise HTTPException(409, "telegram_off")
        if len(q.strip()) < 3:
            return []
        try:
            return await agent.telegram.search_chats(q.strip()[:60])
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"search_failed: {type(e).__name__}") from e

    @app.post("/api/channels")
    async def save_channels(body: ChannelsIn, agent: Agent = Depends(agent_of)) -> dict:
        def mutate(cfg):
            cfg.sources.post_chats = _lines(body.post_chats)
            cfg.sources.monitor_chats = _lines(body.monitor_chats)
            if body.keywords is not None:
                cfg.sources.keywords = _lines(body.keywords)
            cfg.sources.daily_outreach_limit = body.daily_outreach_limit
            if body.ad_placement is not None:
                cfg.sources.ad_placement = body.ad_placement
            if body.ad_queries is not None:
                cfg.sources.ad_queries = _lines(body.ad_queries)[:8]
            if body.ad_min_members is not None:
                cfg.sources.ad_min_members = body.ad_min_members
            if body.ad_daily_contacts is not None:
                cfg.sources.ad_daily_contacts = body.ad_daily_contacts
        _save_cfg(agent, mutate, "kanallar")
        ws = agent.workspace
        store.set(ws, "tg_owner_ids", ",".join(re.findall(r"\d{4,}", body.owner_ids)) or None)
        store.set(ws, "tg_report_chat", body.report_chat.strip() or None)
        await rt.restart(ws)
        return {"ok": True}

    # ------------------------------------------------------------------ vakansiyalar
    @app.get("/api/vacancies")
    def vacancies(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        prop = rec.pending.get(f"web:{agent.workspace}")
        return {"vacancies": _vac_list(rec), "pending": _proposal(prop) if prop else None,
                "history": configio.list_history(rec.settings.history_dir)[:15]}

    @app.get("/api/vacancies/{slug}")
    def vacancy(slug: str, agent: Agent = Depends(agent_of)) -> dict:
        return _vac_detail(agent.rec, slug)

    async def _propose(agent: Agent, instruction: str, files: list[tuple[str, Path]] | None = None) -> dict:
        try:
            prop = await agent.rec.propose_config(f"web:{agent.workspace}", instruction, files)
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return _proposal(prop)

    @app.post("/api/vacancies/create")
    async def vacancy_create(body: VacancyIn, agent: Agent = Depends(agent_of)) -> dict:
        """Forma → AI vakansiya loyihasini tuzadi (mezonlar, testlar, majburiy talablar). Saqlash — alohida tasdiq."""
        parts = [f"Yangi vakansiya qo'sh: {body.role.strip()}", f"Kerakli soni: {body.headcount}"]
        for label, val in (("Hudud / ish joyi", body.region), ("Soha", body.industry), ("Maosh", body.salary),
                           ("Ish jadvali", body.schedule), ("Talablar", body.requirements), ("Qo'shimcha", body.notes)):
            if val.strip():
                parts.append(f"{label}: {val.strip()}")
        parts.append("Kompaniya ma'lumotlari va bilimlar bazasidan foydalan; mos skrining savollari, baholash "
                     "mezonlari va 2–3 vaziyatli test savolini tuz.")
        return await _propose(agent, "\n".join(parts))

    @app.post("/api/setup/propose")
    async def setup_propose(body: SetupIn, agent: Agent = Depends(agent_of)) -> dict:
        if not body.instruction.strip() and not body.files:
            raise HTTPException(400, "empty")
        saved = []
        for f in body.files[:5]:
            name = re.sub(r"[^\w.\-]+", "_", f.name.split("/")[-1].split("\\")[-1])[:80] or "fayl"
            if not any(name.lower().endswith(ext) for ext in ALLOWED_UPLOAD):
                raise HTTPException(400, "file_type")
            data = base64.b64decode(f.data_b64.split(",")[-1] or "", validate=False)
            if len(data) > MAX_UPLOAD:
                raise HTTPException(400, "file_big")
            path = agent.rec.settings.media_dir / f"setup_{uuid.uuid4().hex[:6]}_{name}"
            path.write_bytes(data)
            saved.append((name, path))
        return await _propose(agent, body.instruction, saved)

    @app.post("/api/setup/pack")
    def setup_pack(body: PackIn, agent: Agent = Depends(agent_of)) -> dict:
        """Sozlama paketi (YAML) → taklif. Saqlanmaydi: Vakansiyalar sahifasida «Tasdiqlash» bilan saqlanadi."""
        from .. import pack
        if not body.name.lower().endswith(pack.EXTS):
            raise HTTPException(400, "file_type")
        data = base64.b64decode(body.data_b64.split(",")[-1] or "", validate=False)
        if len(data) > pack.MAX_BYTES:
            raise HTTPException(400, "file_big")
        try:
            prop = agent.rec.load_pack(f"web:{agent.workspace}", data.decode("utf-8-sig"))
        except UnicodeDecodeError as e:
            raise HTTPException(400, "Paket fayli UTF-8 matn bo'lishi kerak") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return _proposal(prop)

    @app.post("/api/setup/apply")
    def setup_apply(agent: Agent = Depends(agent_of)) -> dict:
        try:
            return {"ok": True, "message": agent.rec.apply_config(f"web:{agent.workspace}")}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/setup/discard")
    def setup_discard(agent: Agent = Depends(agent_of)) -> dict:
        agent.rec.discard_config(f"web:{agent.workspace}")
        return {"ok": True}

    @app.post("/api/setup/rollback/{name}")
    def setup_rollback(name: str, agent: Agent = Depends(agent_of)) -> dict:
        try:
            configio.rollback(agent.rec.settings.config_dir, agent.rec.settings.history_dir, name)
            agent.rec.reload_config()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, str(e)) from e
        return {"ok": True}

    @app.post("/api/vacancies/{slug}/status")
    def vacancy_status(slug: str, body: VacStatusIn, agent: Agent = Depends(agent_of)) -> dict:
        if slug not in agent.rec.cfg.vacancies or body.status not in ("open", "paused", "closed"):
            raise HTTPException(400, "bad_request")
        _save_cfg(agent, lambda c: setattr(c.vacancies[slug], "status", body.status), f"{slug}: {body.status}")
        return {"ok": True}

    @app.post("/api/vacancies/{slug}")
    def vacancy_update(slug: str, body: VacancyPatch, agent: Agent = Depends(agent_of)) -> dict:
        """Panel formasidan qisman tahrir: yuborilgan maydonlar mavjud vakansiya ustiga yoziladi."""
        old = agent.rec.cfg.vacancy(slug)
        if not old:
            raise HTTPException(404, "not_found")
        patch = body.model_dump(exclude_unset=True, exclude_none=True)
        data = old.model_dump(mode="json")
        for key in ("salary", "thresholds"):
            if key in patch:
                patch[key] = {**data[key], **patch[key]}
        if "must_have" in patch:
            patch["must_have"] = _must_rows(body.must_have or [])
        if "screening" in patch:
            patch["screening"] = _topic_rows(body.screening or [])
        for key in ("duties", "conditions", "aliases"):
            if key in patch:
                patch[key] = _lines(patch[key])
        for key in ("title", "location", "schedule", "description"):
            if key in patch:
                patch[key] = patch[key].strip()
        if "title" in patch and not patch["title"]:
            raise HTTPException(400, "Vakansiya nomi bo'sh bo'lmasligi kerak")
        data.update(patch)
        try:
            new = Vacancy(**data)
        except ValueError as e:
            raise HTTPException(400, f"Vakansiya xato: {e}") from e
        _save_cfg(agent, lambda c: c.vacancies.__setitem__(slug, new), f"{slug}: tahrir")
        return _vac_detail(agent.rec, slug)

    # ------------------------------------------------------------------ buyruq qatori (Probel)
    @app.post("/api/command")
    async def command(body: ChatIn, user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        """Buyruq oynasidan savol — javob "Suhbat" sahifasidagi tarixga ham yoziladi."""
        try:
            r = await panelchat.ask(agent.rec, user["id"], body.text, voice=body.voice)
        except panelchat.ChatError as e:
            raise HTTPException(400, str(e)) from e
        a = panelchat.public(r["agent"])
        return {"text": a["text"], "files": a["files"], "audio": a["audio"], "voice_error": a["voice_error"]}

    # ------------------------------------------------------------------ agent bilan suhbat (panel)
    @app.get("/api/chat")
    def chat_get(user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        return {"messages": [panelchat.public(m) for m in panelchat.history(rec, user["id"])],
                "voice_mode": rec.cfg.company.voice.owner, "voice": rec.cfg.company.voice.voice}

    @app.post("/api/chat")
    async def chat_send(body: ChatIn, user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        try:
            r = await panelchat.ask(agent.rec, user["id"], body.text, voice=body.voice)
        except panelchat.ChatError as e:
            raise HTTPException(400, str(e)) from e
        return {"user": panelchat.public(r["user"]), "agent": panelchat.public(r["agent"])}

    @app.post("/api/chat/action")
    async def chat_action(body: ActionIn, user: dict = Depends(current_user),
                          agent: Agent = Depends(agent_of)) -> dict:
        """Buyruq tugmasi: agent amali AI'siz bajariladi, natija suhbatga yoziladi."""
        try:
            r = await panelchat.run_action(agent.rec, user["id"], body.tool, body.args, body.label, voice=body.voice)
        except panelchat.ChatError as e:
            raise HTTPException(409 if str(e) == "telegram_off" else 400, str(e)) from e
        return {"user": panelchat.public(r["user"]), "agent": panelchat.public(r["agent"])}

    @app.post("/api/chat/voice")
    async def chat_voice(request: Request, live: bool = False, user: dict = Depends(current_user),
                         agent: Agent = Depends(agent_of)) -> dict:
        """Mikrofon yozuvi (xom tana, Content-Type: audio/wav) → matnga o'giriladi → agent javobi.
        live=1 — 3.3.0 jonli suhbat: javob har doim ovoz bilan (rejim «faqat matn» bo'lsa ham)."""
        if int(request.headers.get("content-length") or 0) > panelchat.MAX_AUDIO_BYTES:
            raise HTTPException(413, "chat_audio_big")
        data = await request.body()
        try:
            r = await panelchat.ask_voice(agent.rec, user["id"], data, request.headers.get("content-type", ""),
                                          voice=live)
        except panelchat.ChatError as e:
            raise HTTPException(400, str(e)) from e
        return {"user": panelchat.public(r["user"]), "agent": panelchat.public(r["agent"])}

    @app.post("/api/chat/{mid}/speak")
    async def chat_speak(mid: int, user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        try:
            return panelchat.public(await panelchat.speak_message(agent.rec, user["id"], mid))
        except panelchat.ChatError as e:
            raise HTTPException(404 if str(e) == "not_found" else 400, str(e)) from e

    @app.get("/api/chat/audio/{name}")
    def chat_audio(name: str, user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> FileResponse:
        p = panelchat.audio_path(agent.rec, user["id"], name)
        if p is None:
            raise HTTPException(404, "not_found")
        return FileResponse(p, media_type=panelchat.AUDIO_MIME.get(p.suffix, "application/octet-stream"))

    @app.post("/api/chat/voice_mode")
    def chat_voice_mode(body: dict, agent: Agent = Depends(agent_of)) -> dict:
        """Rahbarga ovozli javob rejimi (Sozlamalar → Ovoz bilan bir xil sozlama)."""
        mode = str(body.get("mode") or "")
        if mode not in ("mirror", "always", "never"):
            raise HTTPException(400, "bad_request")
        agent.rec.set_owner_voice(mode)
        return {"voice_mode": agent.rec.cfg.company.voice.owner}

    @app.post("/api/claude-prompts/{pid}/handoff")
    def claude_prompt_handoff(pid: int, body: dict, request: Request, user: dict = Depends(current_user),
                              agent: Agent = Depends(agent_of)) -> dict:
        """3.4.0: agent yozgan promptni ChatGPT/Claude'da ochish (prompt maydonga yozilgan, Enter — sizda).
        3.9.2: shu kompyuterda ilova bo'lsa — ilovaning o'zi ochiladi (open=true)."""
        from .. import claude_bridge
        from ..skillpacks.handoff import TARGETS
        target = str(body.get("target") or "")
        if target not in TARGETS:
            raise HTTPException(400, "bad_target")
        row = claude_bridge.queue(agent.rec.db).get(pid)
        if not row or row["created_by"] != panelchat.owner_key(user["id"]):   # faqat o'z suhbatidagi prompt
            raise HTTPException(404, "not_found")
        return skills_api.handoff_reply(request, target, row["prompt"], open_now=bool(body.get("open")),
                                        where=str(body.get("where") or "auto")[:10])

    @app.delete("/api/chat")
    def chat_clear(user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        panelchat.clear(agent.rec, user["id"])
        return {"ok": True}

    # ------------------------------------------------------------------ sozlamalar
    @app.get("/api/settings")
    def settings_get(user: dict = Depends(current_user), agent: Agent = Depends(agent_of)) -> dict:
        rec, ws = agent.rec, agent.workspace
        s = rec.settings
        c = rec.cfg.company
        return {
            "ai": {"has_key": bool(s.gemini_api_key), "model": s.model, "chat_model": s.fast_model,
                   "tts_model": s.tts_model, "stt_model": s.gemini_model, "rpm": s.gemini_rpm,
                   "daily_budget": s.daily_budget_usd, "max_task_usd": s.max_task_usd,
                   "report_lang": s.report_lang,
                   "defaults": {"model": DEFAULT_MODEL, "chat_model": DEFAULT_CHAT_MODEL,
                                "tts_model": DEFAULT_TTS_MODEL, "stt_model": DEFAULT_STT_MODEL}},
            "voice": {**c.voice.model_dump(), "voices": {k: list(v) for k, v in media.VOICES.items()}},
            "telegram": {"api_id": s.tg_api_id or "", "has_hash": bool(s.tg_api_hash), "connected": bool(s.tg_session),
                         "state": agent.tg_state, "error": agent.tg_error,
                         "me": agent.tg_me or store.get(ws, "tg_me", {}, inherit=False)},
            "company": _company_json(c),
            "workspace": ws, "is_admin": user["role"] == "admin"}

    @app.post("/api/settings/ai")
    async def settings_ai(body: AiIn, agent: Agent = Depends(agent_of)) -> dict:
        ws = agent.workspace
        if body.api_key is not None:
            key = body.api_key.strip()
            if key and not re.fullmatch(r"[\x21-\x7e]{20,200}", key):
                raise HTTPException(400, "bad_key")
            store.set(ws, "gemini_api_key", key or None)
            if (store.get(ws, "gemini_api_key", inherit=False) or None) != (key or None):
                raise HTTPException(500, "key_not_saved")
            _key_off_sync(ws, "gemini", key)
        for field in ("model", "chat_model", "tts_model", "stt_model"):
            val = getattr(body, field)
            if val is not None:
                val = val.strip()
                ok = valid_chat_model(val) if field in ("model", "chat_model") else GEMINI_MODEL_RE.fullmatch(val)
                if val and not ok:
                    raise HTTPException(400, f"bad_model:{field}")
                store.set(ws, field, val or None)
        if body.rpm is not None:
            store.set(ws, "gemini_rpm", str(body.rpm))
        if body.daily_budget is not None:
            store.set(ws, "daily_budget_usd", str(parse_budget(body.daily_budget)) if body.daily_budget > 0 else None)
        if body.max_task_usd is not None:
            store.set(ws, "max_task_usd", str(parse_budget(body.max_task_usd)) if body.max_task_usd > 0 else None)
        if body.report_lang in LANGS:
            store.set(ws, "report_lang", body.report_lang)
        await rt.restart(ws)
        return {"ok": True}

    @app.post("/api/settings/ai/test")
    async def settings_ai_test(body: AiTestIn, agent: Agent = Depends(agent_of)) -> dict:
        """Kalitni tekshiradi: maydondagi (hali saqlanmagan) kalit bo'lsa — o'sha, aks holda saqlangani.
        Tanlangan modeldan mustaqil: avval models.list, keyin suhbat modeliga 1 tokenlik so'rov."""
        s = agent.rec.settings
        typed = (body.api_key or "").strip()
        key = typed or s.refresh_gemini_key() or ""
        current = {"model": s.model, "chat_model": s.fast_model, "stt_model": s.gemini_model, "tts_model": s.tts_model}
        for f in current:
            v = (getattr(body, f) or "").strip()
            if v:
                current[f] = v
        current = {f: v for f, v in current.items() if v.startswith("gemini-")}   # 3.0: boshqa provayder/auto — bu yerda emas
        res = await gemini.check_key(key, current, transport=app.state.gemini_transport)
        res["source"] = "typed" if typed else ("saved" if key else "none")
        return res

    @app.get("/api/settings/models")
    async def settings_models(agent: Agent = Depends(agent_of)) -> dict:
        """Kalit bilan mavjud Gemini modellari (Google ro'yxati) — tanlash uchun."""
        key = agent.rec.settings.refresh_gemini_key()
        if not key:
            raise HTTPException(409, "no_key")
        res = await gemini.check_key(key, {}, transport=app.state.gemini_transport, ping=False)
        if not res["ok"]:
            raise HTTPException(502, f"{res['code']}: {res['detail']}")
        text, tts = [], []
        for name in res["models"]:
            if any(x in name for x in ("embedding", "image", "live", "native-audio", "robotics", "computer-use")):
                continue
            (tts if "tts" in name else text).append(name)
        return {"text": sorted(set(text), reverse=True), "tts": sorted(set(tts), reverse=True)}

    # ---------------------------------------------------------- 3.0: AI provayderlar
    def _key_off_sync(ws: str, pid: str, key: str) -> None:
        """3.5.0: kalit o'chirilganda umumiy yoki muhitdagi (ANTHROPIC_API_KEY kabi) kalit ham bu agentda
        ishlatilmasin — aks holda panel «o'chirildi» deydi-yu, kalit qoladi. Yangi kalit belgini olib tashlaydi."""
        store.set(ws, key_off_setting(pid), None)
        if key:
            return
        if read_provider_key(pid, ws):
            store.set(ws, key_off_setting(pid), True)
        if read_provider_key(pid, ws):
            raise HTTPException(500, "key_not_removed")

    def _provider(pid: str):
        p = providers.PROVIDERS.get(pid)
        if p is None:
            raise HTTPException(404, "not_found")
        return p

    @app.get("/api/settings/providers")
    def settings_providers(agent: Agent = Depends(agent_of)) -> dict:
        """Provayderlar: kalit bor-yo'qligi (kalitning o'zi emas), havolalar, modellar va rasmiy narxlar."""
        from .. import pricing
        from ..providers import select
        s, llm = agent.rec.settings, agent.rec.llm
        items = []
        for p in providers.PROVIDERS.values():
            key = s.provider_key(p.id)
            models = []
            for m in providers.MODELS:
                if m.provider != p.id:
                    continue
                pr = pricing.price(m.id)
                models.append({"id": m.id, "name": m.name, "tier": m.tier, "vision": m.vision, "docs": m.docs,
                               "verified": m.verified, "in": pr.text_in if pr else None, "out": pr.out if pr else None,
                               "confirmed": bool(pr and pr.confirmed)})
            items.append({"id": p.id, "name": p.name, "kind": p.kind, "key_url": p.key_url,
                          "pricing_url": p.pricing_url, "note": p.note, "has_key": bool(key), "masked": mask_key(key),
                          "source": provider_key_source(p.id, agent.workspace), "env": p.env,
                          "base_url": s.base_urls.get(p.id, "") if p.id == "custom" else p.base_url,
                          "models": models})
        avail = llm.available()
        pick = {role: (m.id if (m := select.cheapest(avail, role)) else None) for role in ("main", "fast")}
        return {"providers": items, "auto": pick, "model": s.model, "chat_model": s.fast_model,
                "max_task_usd": s.max_task_usd, "checked": pricing.OTHER_CHECKED}

    @app.post("/api/settings/providers/{pid}")
    async def settings_provider_save(pid: str, body: ProviderIn, agent: Agent = Depends(agent_of)) -> dict:
        p, ws = _provider(pid), agent.workspace
        if body.api_key is not None:
            key = body.api_key.strip()
            if key and not KEY_RE.fullmatch(key):
                raise HTTPException(400, "bad_key")
            store.set(ws, p.key_setting, key or None)
            if (store.get(ws, p.key_setting, inherit=False) or None) != (key or None):
                raise HTTPException(500, "key_not_saved")
            _key_off_sync(ws, pid, key)
        if body.base_url is not None:
            if pid != "custom":
                raise HTTPException(400, "bad_request")
            url = body.base_url.strip().rstrip("/")
            if url and not valid_base_url(url):
                raise HTTPException(400, "bad_url")
            store.set(ws, "custom_base_url", url or None)
        await rt.restart(ws)
        return {"ok": True}

    @app.post("/api/settings/providers/{pid}/test")
    async def settings_provider_test(pid: str, body: ProviderIn, agent: Agent = Depends(agent_of)) -> dict:
        """Kalitni tekshirish (pul sarflamaydigan modellar ro'yxati so'rovi). Kiritilgan (saqlanmagan) kalit bo'lsa —
        o'sha, aks holda saqlangani. Kalit hech qayerga saqlanmaydi."""
        p, s = _provider(pid), agent.rec.settings
        typed = (body.api_key or "").strip()
        key = typed or s.provider_key(pid) or ""
        if not key:
            return {"ok": False, "code": "no_key", "detail": "", "models": [], "source": "none"}
        if pid != "custom":           # kalit faqat provayderning o'z manziliga yuboriladi
            if body.base_url:
                raise HTTPException(400, "bad_request")
            base = p.base_url or None
        else:
            base = (body.base_url or "").strip().rstrip("/") or s.base_urls.get(pid) or None
            if not (base and valid_base_url(base)):
                raise HTTPException(400, "bad_url")
        res = await providers.check_key(pid, key, base_url=base)
        res["source"] = "typed" if typed else "saved"
        res["models"] = list(res.get("models") or [])[:200]
        return res

    @app.post("/api/settings/voice")
    def settings_voice(body: VoiceIn, agent: Agent = Depends(agent_of)) -> dict:
        from ..config import Voice
        modes = ("mirror", "always", "never")
        if body.replies not in modes or body.voice not in media.VOICES or (body.owner and body.owner not in modes) \
                or (body.speed and body.speed not in tempo.SPEEDS):
            raise HTTPException(400, "bad_request")
        owner = body.owner or agent.rec.cfg.company.voice.owner
        speed = body.speed or agent.rec.cfg.company.voice.speed
        _save_cfg(agent, lambda c: setattr(c.company, "voice", Voice(replies=body.replies, voice=body.voice,
                                                                      owner=owner, speed=speed)), "ovoz")
        return {"ok": True}

    def _live_json(ws: str, rec=None) -> dict:
        from .. import voicecall
        ok = voicecall.available()
        eleven_key, eleven_all = False, False
        if rec is not None:
            try:
                from ..phone.book import PhoneBook
                book = PhoneBook(rec.db, rec.settings.workspace_dir)
                eleven_key = bool(book.api_key())
                eleven_all = book.settings().get("eleven_voice", True) is not False
            except Exception:  # noqa: BLE001
                eleven_key = False
        verr = store.get(ws, voicecall.VOICE_ERROR_KEY, None, inherit=False) or None
        return {**live_settings(ws), "default_model": DEFAULT_LIVE_MODEL, "available": ok,
                "reason": "" if ok else (voicecall._DEPS_ERROR or ""), "eleven_key": eleven_key,
                "eleven_all": eleven_all, "voice_error": verr}

    @app.get("/api/settings/live")
    def settings_live_get(agent: Agent = Depends(agent_of)) -> dict:
        """Jonli Telegram qo'ng'iroqlari (Gemini Live): sozlamalar + kutubxonalar mavjudligi."""
        return _live_json(agent.workspace, agent.rec)

    @app.post("/api/settings/live")
    async def settings_live(body: LiveIn, agent: Agent = Depends(agent_of)) -> dict:
        ws = agent.workspace
        if body.live_max_minutes is not None and not 1 <= body.live_max_minutes <= 60:
            raise HTTPException(400, "Qo'ng'iroq davomiyligi 1 dan 60 daqiqagacha bo'lishi kerak")
        lo, hi = LIVE_SILENCE_RANGE
        if body.live_silence_ms is not None and not lo <= body.live_silence_ms <= hi:
            raise HTTPException(400, f"Javobdan oldingi pauza {lo} dan {hi} ms gacha bo'lishi kerak")
        model = body.live_model.strip() if body.live_model is not None else None
        if body.live_model is not None and not model:
            raise HTTPException(400, "Model nomi bo'sh bo'lmasligi kerak")
        was = live_settings(ws)["live_calls"]
        if body.live_calls is not None:
            store.set(ws, "live_calls", True if body.live_calls else None)
        if model is not None:
            store.set(ws, "live_model", None if model == DEFAULT_LIVE_MODEL else model)
        if body.live_max_minutes is not None:
            store.set(ws, "live_max_minutes", body.live_max_minutes)
        if body.live_silence_ms is not None:
            store.set(ws, "live_silence_ms", body.live_silence_ms)
        if body.live_voice is not None:
            store.set(ws, "live_voice", None if body.live_voice == "auto" else body.live_voice)
        res = _live_json(ws, agent.rec)
        # PyTgCalls faqat TelegramAgent.start() da ishga tushadi — yoqish/o'chirishda agent qayta ulanadi
        res["restarted"] = res["live_calls"] != was
        if res["restarted"]:
            await rt.restart(ws)
        return res

    # ------------------------------------------------------------------ 3.12.0: talaffuz ro'yxati
    def _pronounce_json(agent: Agent) -> dict:
        from .. import branding, pronounce
        its = pronounce.items(agent.workspace)
        c = agent.rec.cfg
        names = [c.company.name, c.company.persona.name, branding.get(store, agent.workspace).get("name", "")]
        return {"items": its, "suggest": pronounce.suggest(names, its), "max": pronounce.MAX_ITEMS}

    @app.get("/api/settings/pronounce")
    def settings_pronounce_get(agent: Agent = Depends(agent_of)) -> dict:
        return _pronounce_json(agent)

    @app.post("/api/settings/pronounce")
    def settings_pronounce(body: PronounceIn, agent: Agent = Depends(agent_of)) -> dict:
        from .. import pronounce
        its = pronounce.clean([x.model_dump() for x in body.items])
        store.set(agent.workspace, pronounce.KEY, its or None)
        return _pronounce_json(agent)

    @app.post("/api/voice/preview")
    async def voice_preview(body: PreviewIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        text = body.text.strip()[:300] or (f"Assalomu alaykum! Men {rec.cfg.company.name} kompaniyasining HR "
                                           "yordamchisiman. Vakansiya bo'yicha bir nechta savol bersam maylimi?")
        if rec.paused:   # 2.6.5: AI pauzada — ovoz yaratilmaydi
            raise HTTPException(409, "chat_paused")
        speed = body.speed if body.speed in tempo.SPEEDS else rec.cfg.company.voice.speed
        res = await media.synthesize(rec.settings, text, body.voice if body.voice in media.VOICES else "Kore", rec.db,
                                     speed=speed)
        if not res:
            raise HTTPException(503, rec.llm.status()["reason"] or "tts_failed")
        return {"audio": "data:audio/wav;base64," + base64.b64encode(media.pcm_to_wav(*res)).decode()}

    @app.post("/api/settings/company")
    def settings_company(body: CompanyIn, agent: Agent = Depends(agent_of)) -> dict:
        """Kompaniya profili (qisman). Manzil o'zgarsa — eski manzil/tuman nusxalari {address} ga tuzatiladi."""
        wh = body.working_hours or HoursIn()
        start = wh.start if wh.start is not None else body.work_start
        end = wh.end if wh.end is not None else body.work_end
        for t in (start, end):
            if t is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise HTTPException(400, "bad_time")
        if body.name is not None and not body.name.strip():
            raise HTTPException(400, "Kompaniya nomi bo'sh bo'lmasligi kerak")
        links = _links(body.links) if body.links is not None else None
        musts = _must_rows(body.common_must_have) if body.common_must_have is not None else None
        topics = _topic_rows(body.common_screening) if body.common_screening is not None else None
        old_address = agent.rec.cfg.company.address
        fixed = {"n": 0}

        def mutate(cfg):
            from ..config import Interview, Link, Requirement, Topic
            c = cfg.company
            for f in ("name", "industry", "about", "address", "contacts", "office_hours", "agent_role", "greeting",
                      "tone", "response_sla"):
                val = getattr(body, f)
                if val is not None:
                    setattr(c, f, val.strip())
            if links is not None:
                c.links = [Link(**x) for x in links]
            if body.policies is not None:
                c.policies = _lines(body.policies)
            if body.notify_rejected is not None:
                c.notify_rejected = body.notify_rejected
            if start is not None:
                c.working_hours.start = start
            if end is not None:
                c.working_hours.end = end
            off = body.utc_offset_hours if body.utc_offset_hours is not None else body.utc_offset
            if off is not None:
                c.utc_offset_hours = off
            if body.interview is not None:
                c.interview = Interview(**{**c.interview.model_dump(),
                                           **{k: v.strip() for k, v in body.interview.model_dump().items()
                                              if v is not None}})
            if musts is not None:
                c.common_must_have = [Requirement(**x) for x in musts]
            if topics is not None:
                c.common_screening = [Topic(**x) for x in topics]
            if c.address.strip() != old_address.strip():
                cfg, fixed["n"] = address.fix_stale(cfg, [old_address])
            return cfg
        _save_cfg(agent, mutate, "kompaniya")
        return {"ok": True, "address_fixed": fixed["n"], "company": _company_json(agent.rec.cfg.company)}

    @app.get("/api/settings/company/address-check")
    def company_address_check(agent: Agent = Depends(agent_of)) -> dict:
        """Joriy manzilga zid (eski manzil yoki boshqa tuman) eslatmalar ro'yxati."""
        rec = agent.rec
        items = address.find_stale(rec.cfg, address.known_addresses(rec.settings.history_dir))
        return {"items": items, "address": rec.cfg.company.address}

    @app.post("/api/settings/company/address-fix")
    def company_address_fix(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        new, n = address.fix_stale(rec.cfg, address.known_addresses(rec.settings.history_dir))
        if n:
            _save_cfg(agent, lambda _c: new, "manzil tuzatildi")
        return {"ok": True, "fixed": n}

    # ------------------------------------------------------------------ Telegram akkaunt (har agentga alohida)
    async def _close_login(ws: str) -> None:
        old = tg_logins.pop(ws, None)
        if old:
            try:
                await old.close()
            except Exception:  # noqa: BLE001
                pass

    def _tg_error(e: Exception) -> HTTPException:
        name = type(e).__name__
        code = {"PhoneNumberInvalidError": "tg_phone_invalid", "PhoneCodeInvalidError": "tg_code_invalid",
                "PhoneCodeExpiredError": "tg_code_expired", "PasswordHashInvalidError": "tg_password_invalid",
                "ApiIdInvalidError": "tg_api_invalid", "FloodWaitError": "tg_flood",
                "PhoneNumberBannedError": "tg_banned"}.get(name, "tg_error")
        return HTTPException(400, f"{code}:{str(e)[:200]}")

    async def _tg_finish(agent: Agent, res: dict) -> dict:
        ws = agent.workspace
        if res.get("status") != "ok":
            return res
        store.set(ws, "tg_session", res["session"])
        store.set(ws, "tg_me", res["me"])
        await _close_login(ws)
        await rt.restart(ws)
        return {"status": "ok", "me": res["me"]}

    @app.post("/api/telegram/code")
    async def tg_code(body: TgCodeIn, agent: Agent = Depends(agent_of)) -> dict:
        from ..telegram_agent import TelegramLogin
        ws = agent.workspace
        await _close_login(ws)
        login = TelegramLogin(body.api_id, body.api_hash.strip())
        try:
            await login.send_code(re.sub(r"[^\d+]", "", body.phone))
        except Exception as e:  # noqa: BLE001
            await login.close()
            raise _tg_error(e) from e
        tg_logins[ws] = login
        store.set(ws, "tg_api_id", str(body.api_id))
        store.set(ws, "tg_api_hash", body.api_hash.strip())
        return {"status": "code_sent"}

    @app.post("/api/telegram/sign_in")
    async def tg_sign_in(body: TgSignIn, agent: Agent = Depends(agent_of)) -> dict:
        login = tg_logins.get(agent.workspace)
        if not login:
            raise HTTPException(409, "tg_no_login")
        try:
            res = await login.sign_in(re.sub(r"\D", "", body.code))
        except Exception as e:  # noqa: BLE001
            raise _tg_error(e) from e
        return await _tg_finish(agent, res)

    @app.post("/api/telegram/password")
    async def tg_password(body: TgPassword, agent: Agent = Depends(agent_of)) -> dict:
        login = tg_logins.get(agent.workspace)
        if not login:
            raise HTTPException(409, "tg_no_login")
        try:
            res = await login.password(body.password)
        except Exception as e:  # noqa: BLE001
            raise _tg_error(e) from e
        return await _tg_finish(agent, res)

    @app.post("/api/telegram/logout")
    async def tg_logout(agent: Agent = Depends(agent_of)) -> dict:
        """Agentni Telegramdan uzish (sessiya o'chiriladi; akkauntning o'zi saqlanadi)."""
        ws = agent.workspace
        await _close_login(ws)
        store.set(ws, "tg_session", None)
        store.set(ws, "tg_me", None)
        await rt.restart(ws)
        return {"ok": True}

    @app.post("/api/telegram/restart")
    async def tg_restart(agent: Agent = Depends(agent_of)) -> dict:
        a = await rt.restart(agent.workspace)
        return a.status()

    # ------------------------------------------------------------------ ilova yangilanishi (butun ilova, admin)
    @app.get("/api/update")
    def update_state(_: dict = Depends(current_user)) -> dict:
        return app.state.updater.state()

    @app.post("/api/update/check")
    async def update_check(_: dict = Depends(admin_only)) -> dict:
        return await app.state.updater.check_now()

    @app.post("/api/update/install")
    async def update_install(_: dict = Depends(admin_only)) -> dict:
        try:
            return await app.state.updater.install_now(reopen_panel=True)
        except updater.CallActive as e:
            raise HTTPException(409, "call_active") from e
        except updater.UpdateError as e:
            code = str(e).split(":")[0]
            raise HTTPException(409 if code in ("not_frozen", "no_update") else 502, str(e)) from e

    @app.post("/api/update/settings")
    def update_settings(body: UpdateSettingsIn, _: dict = Depends(admin_only)) -> dict:
        app.state.updater.set_auto_update(body.auto_update)
        return app.state.updater.state()

    # ------------------------------------------------------------------ keraksiz chatlarni tozalash
    @app.get("/api/cleanup")
    def cleanup_get(agent: Agent = Depends(agent_of)) -> dict:
        return {**cleanup.get_settings(agent.rec), "stages": list(cleanup.STAGES),
                "items": cleanup.eligible(agent.rec)}

    @app.post("/api/cleanup/settings")
    def cleanup_settings(body: CleanupSettingsIn, _: dict = Depends(admin_only),
                         agent: Agent = Depends(agent_of)) -> dict:
        return cleanup.set_settings(agent.rec, enabled=body.enabled, days=body.days)

    @app.post("/api/cleanup/run")
    async def cleanup_run(body: CleanupRunIn, _: dict = Depends(admin_only),
                          agent: Agent = Depends(agent_of)) -> dict:
        if not body.ids:
            raise HTTPException(400, "no_ids")
        return await cleanup.clear(agent.rec, body.ids)

    # ------------------------------------------------------------------ saralash tartibi (2.4.0)
    def _screening_json(agent: Agent) -> dict:
        rec = agent.rec
        s = rec.cfg.company.screening
        fp = screening.form_path(rec.cfg, rec.settings.config_dir)
        from .. import anketa as _ank
        return {**s.model_dump(mode="json"),
                "form": {"name": fp.name, "size": fp.stat().st_size} if fp else None,
                "anketa_sections": [{"id": x["id"], "title": _ank.tr(x["title"], "uz"),
                                     "required": x["id"] in _ank.REQUIRED_SECTIONS} for x in _ank.sections()],
                "anketa_online": bool(rec.form_online()) if s.form_mode == "online" else False,
                "public_url": bool(TUNNEL.public_base()),
                "stage_choices": list(screening.REMINDER_STAGE_CHOICES),
                "live_calls": bool(live_settings(agent.workspace).get("live_calls")),
                "vacancies": [{"slug": v.slug, "title": v.title, "status": v.status,
                               **v.ext_filter.model_dump(mode="json")} for v in rec.cfg.vacancies.values()]}

    @app.get("/api/screening")
    def screening_get(agent: Agent = Depends(agent_of)) -> dict:
        return _screening_json(agent)

    @app.post("/api/screening")
    def screening_save(body: ScreeningIn, agent: Agent = Depends(agent_of)) -> dict:
        from ..config import ExtFilter, ExtTest
        if body.incoming_calls is not None and body.incoming_calls not in ("all", "after_screening", "never"):
            raise HTTPException(400, "bad_request")
        if body.order is not None and body.order not in ("form_first", "filters_first"):
            raise HTTPException(400, "bad_request")
        if body.reminder_after_hours is not None and not 1 <= body.reminder_after_hours <= 720:
            raise HTTPException(400, "bad_hours")
        if body.offtopic_limit is not None and not 1 <= body.offtopic_limit <= 10:
            raise HTTPException(400, "bad_offtopic")
        if body.deadline_hours is not None and not 1 <= body.deadline_hours <= 6:
            raise HTTPException(400, "bad_deadline")
        if body.deadline_max_days is not None and not 1 <= body.deadline_max_days <= 3:
            raise HTTPException(400, "bad_deadline")
        if body.punctual_bonus is not None and not 0 <= body.punctual_bonus <= 10:
            raise HTTPException(400, "bad_points")
        if body.late_penalty is not None and not 0 <= body.late_penalty <= 20:
            raise HTTPException(400, "bad_points")
        if body.form_mode is not None and body.form_mode not in ("online", "file"):
            raise HTTPException(400, "bad_request")
        sections_off = None
        if body.form_sections_off is not None:
            from .. import anketa as _ank
            valid = {x["id"] for x in _ank.sections()} - _ank.REQUIRED_SECTIONS
            sections_off = [x for x in dict.fromkeys(body.form_sections_off) if x in valid]
        head_contact = None
        if body.head_hr_contact is not None:
            head_contact = body.head_hr_contact.strip()
            if head_contact and not (head_contact.isdigit() and len(head_contact) < 11):
                from ..callsched import parse_contact
                try:
                    kind, val = parse_contact(head_contact)
                except ValueError:
                    raise HTTPException(400, "bad_contact") from None
                head_contact = "@" + val if kind == "username" else val
        tests = None
        if body.tests is not None:
            tests, seen = [], set()
            for t in body.tests:
                url, title = t.url.strip(), t.title.strip()
                if not url and not title:
                    continue
                if not re.match(r"https?://\S+$", url):
                    raise HTTPException(400, "bad_url")
                tid = configio.clean_id(t.id.strip() or title or url)
                if tid in seen:
                    raise HTTPException(400, "dup_test")
                seen.add(tid)
                tests.append(ExtTest(id=tid, title=title or url, url=url))
        filters = {}
        for x in body.filters or []:
            if x.slug not in agent.rec.cfg.vacancies:
                raise HTTPException(400, "bad_vacancy")
            if x.min_iq is not None and not 50 <= x.min_iq <= 200:
                raise HTTPException(400, "bad_iq")
            pats = _lines([p.upper() for p in x.personality])
            if any(not re.fullmatch(r"[IESNTFJPX*]{1,4}", p) for p in pats):
                raise HTTPException(400, "bad_type")
            filters[x.slug] = ExtFilter(min_iq=x.min_iq, personality=pats, note=x.note.strip())

        def mutate(cfg):
            s = cfg.company.screening
            for k in ("text_first", "form_enabled", "tests_enabled", "reminder_call", "ignore_unsuitable",
                      "incoming_calls", "order", "reminder_after_hours", "offtopic_limit", "deadlines",
                      "deadline_hours", "deadline_max_days", "punctual_bonus", "late_penalty", "honesty_check",
                      "interview_reminder", "form_mode"):
                val = getattr(body, k)
                if val is not None:
                    setattr(s, k, val)
            for k in ("call_text", "form_message", "tests_message", "honesty_message", "head_hr_name"):
                val = getattr(body, k)
                if val is not None:
                    setattr(s, k, val.strip())
            if head_contact is not None:
                s.head_hr_contact = head_contact
            if tests is not None:
                s.tests = tests
            if sections_off is not None:
                s.form_sections_off = sections_off
            if body.reminder_stages is not None:
                s.reminder_stages = [x for x in screening.REMINDER_STAGE_CHOICES if x in body.reminder_stages]
            for slug, flt in filters.items():
                cfg.vacancies[slug].ext_filter = flt
            return cfg
        _save_cfg(agent, mutate, "saralash")
        return _screening_json(agent)

    @app.post("/api/screening/form")
    def screening_form_upload(body: FormUploadIn, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        try:
            data = base64.b64decode(body.data.split(",", 1)[-1], validate=False)
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "form_empty") from None
        try:
            name = screening.save_form(rec.settings.config_dir, body.name, data)
        except ValueError as e:
            code = str(e)
            raise HTTPException(400, {"form_type": "form_type", "form_too_big": "form_too_big"}.get(code, "form_empty")) \
                from None

        def mutate(cfg):
            cfg.company.screening.form_file = name
            cfg.company.screening.form_enabled = True
            return cfg
        _save_cfg(agent, mutate, "anketa")
        return _screening_json(agent)

    @app.delete("/api/screening/form")
    def screening_form_delete(agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec

        def mutate(cfg):
            cfg.company.screening.form_file = ""
            return cfg
        _save_cfg(agent, mutate, "anketa")
        screening.delete_form(rec.settings.config_dir)
        return _screening_json(agent)

    @app.get("/api/screening/form")
    def screening_form_get(agent: Agent = Depends(agent_of)) -> FileResponse:
        fp = screening.form_path(agent.rec.cfg, agent.rec.settings.config_dir)
        if fp is None:
            raise HTTPException(404, "no_form")
        return FileResponse(fp, filename=fp.name)

    # ------------------------------------------------------------------ 24/7 rejim (Windows)
    @app.get("/api/always-on")
    def always_on_get(_: dict = Depends(current_user)) -> dict:
        return always_on.state()

    @app.post("/api/always-on")
    def always_on_set(body: AlwaysOnIn, _: dict = Depends(admin_only)) -> dict:
        if body.autostart is not None:
            if not always_on.is_windows():
                raise HTTPException(400, "not_windows")
            try:
                always_on.set_autostart(body.autostart)
            except OSError as e:
                raise HTTPException(500, f"autostart_failed: {e}") from e
        if body.keep_awake is not None:
            always_on.set_keep_awake(body.keep_awake)
        return always_on.state()

    # ------------------------------------------------------------------ foydalanuvchilar (admin)
    @app.get("/api/users")
    def users(_: dict = Depends(admin_only)) -> dict:
        names = {ws: workspace_name(ws) for ws in list_workspaces()}
        return {"users": [user_json(u) for u in store.users()], "workspaces": names, "templates": list_templates()}

    @app.post("/api/users")
    def add_user(body: UserIn, _: dict = Depends(admin_only)) -> dict:
        ws = body.workspace.strip()
        if ws and ws not in list_workspaces():
            raise HTTPException(400, "no_workspace")
        if not ws:   # yangi agent — o'z Telegrami, o'z bazasi, o'z vakansiyalari
            company = body.company.strip() or body.name.strip()
            ws = unique_slug(slugify(company) or "agent")
            tpl = resolve_template(body.template)
            create_workspace(ws, template=tpl, company_name=company)
        lang = body.lang if body.lang in LANGS else "uz"
        try:
            u = store.create_user(body.username, body.name, body.password, workspace=ws,
                                  role="admin" if body.role == "admin" else "hr", lang=lang)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        store.set(ws, "report_lang", store.get(ws, "report_lang", None, inherit=False) or lang)
        return {"user": user_json(u)}

    @app.delete("/api/users/{uid}")
    def del_user(uid: int, me_: dict = Depends(admin_only)) -> dict:
        if uid == me_["id"]:
            raise HTTPException(400, "self_delete")
        store.delete_user(uid)
        return {"ok": True}

    # ------------------------------------------------------------------ sinov suhbati (simulyator)
    @app.post("/api/sim/new")
    def sim_new(body: SimNew, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        if not rec.has_config():
            raise HTTPException(409, "no_config")
        c = rec.db.create_candidate("simulator", f"sim-{uuid.uuid4().hex[:10]}", full_name=body.name.strip() or None,
                                    stage="new", source="simulyator")
        if body.vacancy and rec.cfg.vacancy(body.vacancy):
            rec.db.update_candidate(c["id"], vacancy=body.vacancy)
        return {"id": c["id"]}

    @app.post("/api/sim/{cid}/say")
    async def sim_say(cid: int, body: SimSay, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        c = rec.db.get_candidate(cid)
        if not c or c["channel"] != "simulator":
            raise HTTPException(404, "not_found")
        started = now_iso()
        rec.ingest("simulator", c["external_id"], body.text.strip())
        reply = await rec.process(cid, voice=body.voice)
        if reply is None and rec.has_unanswered(cid):
            st = rec.llm.status()
            if not st["ok"]:
                raise HTTPException(503, st["reason"])
            err = next((e for e in rec.db.recent_events(10) if e["kind"] == "ai_error"
                        and e.get("candidate_id") == cid and e["created_at"] >= started), None)
            if err:
                raise HTTPException(502, err.get("detail") or "ai_error")
        out = {"reply": reply, "audio": None, **candidate_payload(rec, cid)}
        if body.voice and reply:
            res = await media.synthesize(rec.settings, reply, rec.cfg.company.voice.voice, rec.db,
                                         speed=rec.cfg.company.voice.speed)
            if res:
                out["audio"] = "data:audio/wav;base64," + base64.b64encode(media.pcm_to_wav(*res)).decode()
        return out

    @app.post("/api/sim/{cid}/finish")
    async def sim_finish(cid: int, agent: Agent = Depends(agent_of)) -> dict:
        rec = agent.rec
        await rec.evaluate_and_notify(cid)
        return candidate_payload(rec, cid)

    return app
