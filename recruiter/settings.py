"""Ilova sozlamalari, agentlar (workspace) va fayl yo'llari.

Har bir panel foydalanuvchisining o'z agenti (workspace) bor: o'z Telegram akkaunti, vakansiyalari, nomzodlar bazasi.
    <DATA>/app.db                         foydalanuvchilar, sessiyalar, sozlamalar (store.py)
    <DATA>/workspaces/<slug>/config/      kompaniya, vakansiyalar, bilimlar bazasi (YAML/MD)
    <DATA>/workspaces/<slug>/skills/      (ixtiyoriy) kompaniyaga xos metodika
    <DATA>/<slug>/                        recruiter.db, media, nomzod fayllari, hisobotlar
<DATA> — Windows'da %LOCALAPPDATA%\\HR-Agent (o'rnatilgan dastur papkasiga hech narsa yozilmaydi).
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import instance

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent
TEMPLATES_DIR = PACKAGE_DIR / "templates" / "workspaces"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
APP_NAME = "HR-Agent"

# Gemini modellari (2026-yil dekabr holatiga ko'ra Google hujjatlarida yangi loyihalar uchun tavsiya etilganlar)
DEFAULT_MODEL = "gemini-3.8-flash"            # baholash, vakansiya tuzish, rahbar buyruqlari — sifat
DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite"  # nomzod bilan yozishma, kanal postlarini saralash — tez va arzon
DEFAULT_STT_MODEL = "gemini-3.5-flash-lite"   # ovozli xabar → matn
DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"    # matn → ovoz (o'zbek, rus, ingliz)
DEFAULT_LIVE_MODEL = "gemini-4-live"          # jonli ovozli qo'ng'iroq (Gemini Live, nutq → nutq)
DEFAULT_LIVE_MAX_MINUTES = 10                 # bitta qo'ng'iroqning eng uzoq davomiyligi
DEFAULT_LIVE_SILENCE_MS = 700                 # suhbatdosh shuncha jim tursa — agent javob beradi (Gemini VAD; 3.13.0 da 1000 → 700)
LEGACY_LIVE_SILENCE_MS = 2000                 # 2.3.0 gacha standart edi; saqlangan shu qiymat bir marta yangisiga o'tadi
LIVE_SILENCE_MIGRATED = "live_silence_v230"
PREV_LIVE_SILENCE_MS = 1000                   # 2.3.0–3.12.x standarti; 3.13.0 da saqlangan shu qiymat bir marta yangisiga o'tadi
LIVE_SILENCE_MIGRATED_3130 = "live_silence_v3130"
LIVE_SILENCE_RANGE = (500, 5000)


class WorkspaceError(ValueError):
    pass


def _default_data_root() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / instance.app_name()
    return Path.home() / ".local" / "share" / instance.app_name().lower()


def data_root() -> Path:
    return Path(os.environ.get("HR_AGENT_DATA") or os.environ.get("DATA_DIR") or _default_data_root()).expanduser()


def workspaces_dir() -> Path:
    return data_root() / "workspaces"


_STORE = None


def get_store():
    """Jarayon uchun yagona AppStore (data_root o'zgarsa — yangisi)."""
    global _STORE
    from .store import AppStore
    path = data_root() / "app.db"
    if _STORE is None or _STORE.path != path:
        _STORE = AppStore(path)
    return _STORE


def slugify(name: str) -> str:
    from .textutil import to_latin
    s = re.sub(r"[^a-z0-9]+", "-", to_latin(name).replace("'", "")).strip("-")
    return (s or "agent")[:40].strip("-")


# 3.10.0: namuna shablonlar neytral nomlandi; eski nomlar ham ishlayveradi (eski skriptlar/testlar uchun).
TEMPLATE_ALIASES = {"alcana": "reklama-poligrafiya", "gift-master": "korporativ-sovgalar"}


def resolve_template(name: str | None) -> str | None:
    """Shablon nomi (yoki eski taxallusi) -> mavjud shablon papkasi nomi; topilmasa None."""
    name = TEMPLATE_ALIASES.get(name or "", name or "")
    return name if name and (TEMPLATES_DIR / name / "config" / "company.yaml").exists() else None


def list_templates() -> list[str]:
    if not TEMPLATES_DIR.is_dir():
        return []
    return sorted(p.name for p in TEMPLATES_DIR.iterdir() if (p / "config" / "company.yaml").exists())


def list_workspaces() -> list[str]:
    d = workspaces_dir()
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir()
                  if p.is_dir() and not p.name.startswith(("_", ".")) and (p / "config" / "company.yaml").exists())


def create_workspace(slug: str, *, template: str | None = None, company_name: str | None = None) -> Path:
    """Yangi agent papkasi: shablondan (masalan, reklama-poligrafiya) nusxa yoki bo'sh kompaniya profili."""
    if not SLUG_RE.match(slug):
        raise WorkspaceError(f"Noto'g'ri agent kodi: '{slug}'")
    ws = workspaces_dir() / slug
    if (ws / "config" / "company.yaml").exists():
        return ws
    ws.mkdir(parents=True, exist_ok=True)
    template = resolve_template(template)
    src = TEMPLATES_DIR / template if template else None
    if src and (src / "config").is_dir():
        shutil.copytree(src / "config", ws / "config", dirs_exist_ok=True)
        if (src / "skills").is_dir():
            shutil.copytree(src / "skills", ws / "skills", dirs_exist_ok=True)
        if company_name:
            import yaml
            p = ws / "config" / "company.yaml"
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            if data.get("name") != company_name:
                data["name"] = company_name
                p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8")
    else:
        from .configio import create_config
        create_config(ws / "config", company_name or slug)
    return ws


def unique_slug(base: str) -> str:
    base = slugify(base) or "agent"
    if len(base) < 2:
        base = f"{base}-agent"
    existing = set(list_workspaces())
    slug, n = base, 2
    while slug in existing:
        slug = f"{base}-{n}"
        n += 1
    return slug


def _ids(raw) -> list[int]:
    if isinstance(raw, list):
        raw = ",".join(str(x) for x in raw)
    out: list[int] = []
    for part in str(raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.append(int(part))
    return out


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


@dataclass
class Settings:
    workspace: str
    workspace_dir: Path
    model: str
    fast_model: str
    data_dir: Path
    tg_api_id: int | None
    tg_api_hash: str | None
    tg_owner_ids: list[int]
    tg_report_chat: str | None
    tg_handle_existing: bool
    transcriber: str
    gemini_api_key: str | None
    gemini_model: str
    gemini_rpm: int
    tts_model: str
    whisper_model: str
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    web_token: str = ""
    report_lang: str = "uz"                  # baholash/hisobot matnlari tili (HR paneli tili)
    tg_session: str | None = None             # Telethon StringSession (maxfiy)
    live_calls: bool = False                  # Telegram qo'ng'iroqlariga jonli AI javobi (ixtiyoriy, standart — o'chiq)
    live_model: str = DEFAULT_LIVE_MODEL
    live_max_minutes: int = DEFAULT_LIVE_MAX_MINUTES
    live_silence_ms: int = DEFAULT_LIVE_SILENCE_MS
    live_voice: str = "auto"          # 3.11.0/3.12.1: jonli qo'ng'iroqdagi ovoz — auto | gemini | eleven
    daily_budget_usd: float = 0.0             # kunlik AI xarajati chegarasi (USD, taxminiy); 0 — chegara yo'q
    max_task_usd: float = 0.0                 # 3.0: bitta vazifa (so'rov yoki vositali ish) chegarasi; 0 — yo'q
    base_urls: dict = field(default_factory=dict)   # 3.0: "custom" (o'z serveringiz) kabi provayder manzillari
    extra: dict = field(default_factory=dict)

    @property
    def config_dir(self) -> Path:
        return self.workspace_dir / "config"

    @property
    def skills_dir(self) -> Path:
        return self.workspace_dir / "skills"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "recruiter.db"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def history_dir(self) -> Path:
        return self.workspace_dir / "config_history"

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.tg_api_id and self.tg_api_hash and self.tg_session)

    def provider_key(self, provider_id: str) -> str | None:
        """3.0: istalgan provayder kaliti — har chaqiruvda ombordan (panelda kiritilsa darhol ishlaydi)."""
        if provider_id == "gemini":
            return self.refresh_gemini_key()
        return read_provider_key(provider_id, self.workspace)

    def refresh_gemini_key(self) -> str | None:
        """Kalit panelda qo'shilsa yoki almashtirilsa — qayta ishga tushirmasdan ishlaydi."""
        key = read_gemini_key(self.workspace)
        if key:
            self.gemini_api_key = key
        elif key_off(self.workspace, "gemini"):   # 3.5.0: panelda o'chirilgan kalit eslab qolinmaydi
            self.gemini_api_key = None
        return self.gemini_api_key


def key_off_setting(provider_id: str) -> str:
    """3.5.0: agent kalitni panelda o'chirgan belgisi. Umumiy sozlamadagi yoki kompyuter muhitidagi
    (masalan, ANTHROPIC_API_KEY) kalit ham bu agentga ishlatilmaydi — «o'chirish» haqiqatan o'chiradi."""
    return f"key_off.{provider_id}"


def key_off(workspace: str | None, provider_id: str) -> bool:
    try:
        return bool(get_store().get(workspace or "_global", key_off_setting(provider_id), inherit=False))
    except Exception:  # noqa: BLE001
        return False


def provider_key_source(provider_id: str, workspace: str | None = None) -> str:
    """Kalit qayerdan olinayapti: agent | global | env | "" (yo'q)."""
    from .providers import PROVIDERS
    if key_off(workspace, provider_id):
        return ""
    setting = "gemini_api_key" if provider_id == "gemini" else getattr(PROVIDERS.get(provider_id), "key_setting", None)
    env = "GEMINI_API_KEY" if provider_id == "gemini" else getattr(PROVIDERS.get(provider_id), "env", "")
    if not setting:
        return ""
    try:
        st = get_store()
        if st.get(workspace or "_global", setting, inherit=False):
            return "agent"
        if workspace and workspace != "_global" and st.get("_global", setting, inherit=False):
            return "global"
    except Exception:  # noqa: BLE001
        pass
    return "env" if env and _env(env) else ""


def read_gemini_key(workspace: str | None = None) -> str | None:
    if key_off(workspace, "gemini"):
        return None
    try:
        key = get_store().get(workspace or "_global", "gemini_api_key")
    except Exception:  # noqa: BLE001
        key = None
    return (key or _env("GEMINI_API_KEY")) or None


def read_provider_key(provider_id: str, workspace: str | None = None) -> str | None:
    """Provayder kaliti: panel ombori (agent → umumiy) → muhit o'zgaruvchisi (masalan, OPENAI_API_KEY)."""
    if provider_id == "gemini":
        return read_gemini_key(workspace)
    from .providers import PROVIDERS
    p = PROVIDERS.get(provider_id)
    if p is None or key_off(workspace, provider_id):
        return None
    try:
        key = get_store().get(workspace or "_global", p.key_setting)
    except Exception:  # noqa: BLE001
        key = None
    return (key or _env(p.env)) or None


def _minutes(raw) -> int:
    try:
        return min(60, max(1, int(raw)))
    except (TypeError, ValueError):
        return DEFAULT_LIVE_MAX_MINUTES


def _silence_ms(raw) -> int:
    try:
        return min(LIVE_SILENCE_RANGE[1], max(LIVE_SILENCE_RANGE[0], int(raw)))
    except (TypeError, ValueError):
        return DEFAULT_LIVE_SILENCE_MS


def live_settings(workspace: str) -> dict:
    """Jonli qo'ng'iroq sozlamalari — har chaqiruvda ombordan yangidan o'qiladi (panelda o'zgarsa darhol kuchga kiradi).
    Kalitlar (app.db, agent doirasida): live_calls (bool), live_model (str), live_max_minutes (int),
    live_silence_ms (int, javobdan oldingi pauza)."""
    try:
        store = get_store()
        raw = {k: store.get(workspace, k) for k in ("live_calls", "live_model", "live_max_minutes",
                                                       "live_silence_ms", "live_voice")}
        if not store.get(workspace, LIVE_SILENCE_MIGRATED):
            # Eski standart (2000 ms) panelda saqlanib qolgan bo'lsa — bir marta yangi, tezroq standartga o'tkazamiz.
            # Foydalanuvchi keyin o'zi 2000 ni tanlasa — u saqlanadi (belgi qo'yilgan).
            try:
                if raw.get("live_silence_ms") is not None and int(raw["live_silence_ms"]) == LEGACY_LIVE_SILENCE_MS:
                    store.set(workspace, "live_silence_ms", DEFAULT_LIVE_SILENCE_MS)
                    raw["live_silence_ms"] = DEFAULT_LIVE_SILENCE_MS
            except (TypeError, ValueError):
                pass
            store.set(workspace, LIVE_SILENCE_MIGRATED, True)
        if not store.get(workspace, LIVE_SILENCE_MIGRATED_3130):
            # 3.13.0: «agent juda sekin javob beryapti» — eski standart (1000 ms) bir marta 700 ms ga o'tadi.
            # Rahbar keyin o'zi 1000 ni tanlasa — u saqlanadi (belgi qo'yilgan).
            try:
                if raw.get("live_silence_ms") is not None and int(raw["live_silence_ms"]) == PREV_LIVE_SILENCE_MS:
                    store.set(workspace, "live_silence_ms", DEFAULT_LIVE_SILENCE_MS)
                    raw["live_silence_ms"] = DEFAULT_LIVE_SILENCE_MS
            except (TypeError, ValueError):
                pass
            store.set(workspace, LIVE_SILENCE_MIGRATED_3130, True)
    except Exception:  # noqa: BLE001
        raw = {}
    on = raw.get("live_calls")
    return {"live_calls": on is True or str(on).strip().lower() in ("1", "true", "yes", "on"),
            "live_model": str(raw.get("live_model") or _env("GEMINI_LIVE_MODEL") or DEFAULT_LIVE_MODEL),
            "live_max_minutes": _minutes(raw.get("live_max_minutes") or DEFAULT_LIVE_MAX_MINUTES),
            "live_silence_ms": _silence_ms(raw.get("live_silence_ms") or DEFAULT_LIVE_SILENCE_MS),
            # 3.11.0: qo'ng'iroqdagi ovoz — "gemini" (Gemini Live o'z ovozi) yoki "eleven" (ElevenLabs ovozi).
            # 3.12.1: "auto" (standart) — «Barcha ovozli javoblar ElevenLabs ovozida» tugmasiga qaraydi
            "live_voice": raw.get("live_voice") if raw.get("live_voice") in ("gemini", "eleven") else "auto"}


def missing_key_message() -> str:
    return ("Gemini API kaliti kiritilmagan. Sozlamalar → AI bo'limida kalitni kiriting "
            "(aistudio.google.com → Get API key). Kalit saqlangach agent bir daqiqa ichida o'zi ishlay boshlaydi.")


def load_settings(workspace: str | None = None) -> Settings:
    """Agent sozlamalari: panel ombori (app.db) → muhit o'zgaruvchilari (ishlab chiquvchi uchun) → standart."""
    store = get_store()
    existing = list_workspaces()
    slug = (workspace or _env("RECRUITER_WORKSPACE") or "").strip()
    if not slug:
        if len(existing) == 1:
            slug = existing[0]
        elif not existing:
            raise WorkspaceError("Hali birorta agent yaratilmagan — panelda ro'yxatdan o'ting.")
        else:
            raise WorkspaceError("Bir nechta agent bor — tanlang: -w <kod>. Mavjud: " + ", ".join(existing))
    if not SLUG_RE.match(slug):
        raise WorkspaceError(f"Noto'g'ri agent kodi: '{slug}'")
    ws_dir = workspaces_dir() / slug
    if not (ws_dir / "config" / "company.yaml").exists():
        raise WorkspaceError(f"'{slug}' agenti topilmadi (mavjud: {', '.join(existing) or 'yo`q'})")
    data_dir = ws_dir / "data"
    for d in (data_dir, data_dir / "media", data_dir / "files", data_dir / "reports"):
        d.mkdir(parents=True, exist_ok=True)

    def g(key: str, env: str = "", default=None):
        v = store.get(slug, key)
        if v in (None, ""):
            v = _env(env) if env else None
        return v if v not in (None, "") else default

    api_id = str(g("tg_api_id", "TG_API_ID", "") or "")
    rpm = str(g("gemini_rpm", "GEMINI_RPM", "") or "")
    budget = parse_budget(g("daily_budget_usd", "DAILY_BUDGET_USD", ""))
    custom_url = str(g("custom_base_url", "CUSTOM_BASE_URL", "") or "").strip()
    return Settings(
        workspace=slug,
        workspace_dir=ws_dir,
        model=g("model", "RECRUITER_MODEL", DEFAULT_MODEL),
        fast_model=g("chat_model", "RECRUITER_FAST_MODEL", DEFAULT_CHAT_MODEL),
        data_dir=data_dir,
        tg_api_id=int(api_id) if api_id.isdigit() else None,
        tg_api_hash=g("tg_api_hash", "TG_API_HASH"),
        tg_owner_ids=_ids(g("tg_owner_ids", "TG_OWNER_IDS", "")),
        tg_report_chat=g("tg_report_chat", "TG_REPORT_CHAT"),
        tg_handle_existing=bool(g("tg_handle_existing", "", False)),
        transcriber=str(g("transcriber", "TRANSCRIBER", "auto")).lower(),
        gemini_api_key=read_gemini_key(slug),
        gemini_model=g("stt_model", "GEMINI_MODEL", DEFAULT_STT_MODEL),
        gemini_rpm=int(rpm) if rpm.isdigit() and int(rpm) > 0 else 10,
        tts_model=g("tts_model", "GEMINI_TTS_MODEL", DEFAULT_TTS_MODEL),
        whisper_model=g("whisper_model", "WHISPER_MODEL", "small"),
        report_lang=g("report_lang", "", "uz"),
        tg_session=store.get(slug, "tg_session", None, inherit=False),   # 3.2.0: akkaunt faqat shu agentniki
        **live_settings(slug),
        daily_budget_usd=budget,
        max_task_usd=parse_budget(g("max_task_usd", "MAX_TASK_USD", "")),
        base_urls={"custom": custom_url} if custom_url else {},
        extra={"ai_paused": bool(g("ai_paused", "", False))},
    )


def parse_budget(raw) -> float:
    """Kunlik chegara qiymati (USD): "3", "2.5", "2,5" → float; bo'sh/noto'g'ri/manfiy — 0 (chegara yo'q)."""
    try:
        v = float(str(raw or "").strip().replace(",", ".") or 0)
    except ValueError:
        return 0.0
    return round(v, 2) if 0 < v < 100000 else 0.0


def workspace_name(slug: str) -> str:
    """Agent (kompaniya) nomi — company.yaml dan."""
    import yaml
    p = workspaces_dir() / slug / "config" / "company.yaml"
    try:
        return str((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("name") or slug)
    except Exception:  # noqa: BLE001
        return slug
