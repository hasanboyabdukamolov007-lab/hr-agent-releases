"""3.7.0: agentni alohida dasturga aylantirish (topshirish).

Panelda yaratilgan agent bitta arxivga yig'iladi: HR-Agent o'rnatuvchisi + agent paketi (.hragent) + qisqa yo'riqnoma.
Boshqa kompyuterda arxiv ochilib o'rnatuvchi ishga tushirilsa, o'rnatuvchi paketni %LOCALAPPDATA%\\HR-Agent\\import
papkasiga ko'chiradi; ilova birinchi ochilishda uni o'qiydi va «faqat shu agent» rejimida ishlaydi:
oyna nomi agent nomida, yangi agent yaratish va boshqa agentlar yo'q, panelda faqat shu agent.

Paket tarkibi (zip):
  manifest.json   — format, agent nomi, roli, versiya, nima qo'shilgani
  settings.json   — agent sozlamalari (Telegram sessiyasi hech qachon qo'shilmaydi; kalitlar faqat ruxsat bilan)
  ws/...          — agent papkasi: config, skillar, 3D model; ixtiyoriy: nomzodlar bazasi va fayllari
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .settings import SLUG_RE, data_root, list_workspaces, slugify, unique_slug, workspace_name, workspaces_dir
from .store import GLOBAL, is_secret

log = logging.getLogger("recruiter.handover")

EXT = ".hragent"
KIND = "hr-agent-package"
FORMAT = 1
LOCK_KEY = "locked_agent"                 # AppStore, _global: {"workspace", "name", "role_title", ...}
MAX_FILES = 200_000
MAX_UNPACKED = 8 * 1024 ** 3              # 8 GB: zip-bomba himoyasi
MAX_UPLOAD = 2 * 1024 ** 3
# Hech qachon ko'chirilmaydi: Telegram akkaunti (boshqa kompyuterda o'z akkaunti ulanadi), pauza,
# agentlar ro'yxati, faol agent belgisi, «Ustoz» sinov belgisi (yangi joyda qayta sinash kerak).
NEVER = {"tg_session", "tg_me", "tg_report_chat", "ai_paused", "agents", "ustoz_test_ok", "ustoz_dismissed"}
SKIP_DIRS = {"config_history", "__pycache__", "backups"}
DATA_DIRS = ("files", "media", "reports")


class HandoverError(ValueError):
    """Kod (panel tarjima qiladi): bad_package, too_big, has_users, locked, not_found."""


# ------------------------------------------------------------------ holat
def locked(store) -> dict | None:
    v = store.get(GLOBAL, LOCK_KEY, None, inherit=False)
    if isinstance(v, dict) and v.get("workspace") in list_workspaces():
        return v
    return None


def import_dir() -> Path:
    return data_root() / "import"


def exports_dir() -> Path:
    return data_root() / "exports"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ eksport
def _add_tree(z: zipfile.ZipFile, src: Path, arc: str, skip_top: set[str]) -> None:
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if rel.parts and (rel.parts[0] in skip_top or any(x in SKIP_DIRS for x in rel.parts)):
            continue
        if p.is_file() and not p.name.endswith((".session", ".session-journal", ".part", ".tmp")):
            z.write(p, f"{arc}/{rel.as_posix()}")


def settings_for(store, ws: str, *, include_keys: bool) -> dict:
    out = {}
    for key, value in store.scope_items(ws).items():
        if key in NEVER or key.startswith("active_agent:") or key.startswith("handover_"):
            continue
        if is_secret(key) and not include_keys:
            continue
        out[key] = value
    if include_keys:
        # Kalit ko'pincha umumiy («_global») sozlamada yoki muhit o'zgaruvchisida turadi — agentga meros bo'lgan
        # AI kalitlari ham paketga qo'shiladi, aks holda yangi kompyuterda agent kalitsiz qolardi.
        try:
            from .providers import PROVIDERS
            from .settings import read_provider_key
            ids = ["gemini", *[pid for pid in PROVIDERS if pid != "gemini"]]
            for pid in ids:
                setting = "gemini_api_key" if pid == "gemini" else getattr(PROVIDERS.get(pid), "key_setting", None)
                if not setting or setting in out:
                    continue
                val = read_provider_key(pid, ws)
                if val:
                    out[setting] = val
        except Exception:  # noqa: BLE001
            log.warning("Umumiy AI kalitlarini paketga qo'shib bo'lmadi", exc_info=True)
    return out


def build_package(store, ws: str, dest: Path, *, name: str, role_title: str = "", db=None,
                  include_data: bool = False, include_keys: bool = False, export_id: str = "",
                  usage: dict | None = None) -> Path:
    """Agent paketini (.hragent) yozadi. db — ishlab turgan agent bazasi (izchil nusxa uchun).
    usage — 3.8.0: egasining hisobot boti (berilgan nusxa egasiga ish holatini yuboradi)."""
    src = workspaces_dir() / ws
    if not (src / "config" / "company.yaml").exists():
        raise HandoverError("not_found")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    manifest = {"kind": KIND, "format": FORMAT, "version": __version__, "created": _now(), "workspace": ws,
                "name": name, "role_title": role_title, "company": workspace_name(ws),
                "data": bool(include_data), "keys": bool(include_keys), "export_id": export_id,
                "reports": bool(usage)}
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
            z.writestr("settings.json", json.dumps({"ws": settings_for(store, ws, include_keys=include_keys),
                                                    "usage": usage or None}, ensure_ascii=False))
            _add_tree(z, src, "ws", {"data"})
            if include_data:
                data = src / "data"
                with tempfile.TemporaryDirectory() as td:
                    snap = Path(td) / "recruiter.db"
                    if db is not None:
                        db.backup_to(snap)
                    elif (data / "recruiter.db").exists():
                        con, out = sqlite3.connect(str(data / "recruiter.db")), sqlite3.connect(str(snap))
                        try:
                            con.backup(out)
                        finally:
                            out.close()
                            con.close()
                    if snap.exists():
                        z.write(snap, "ws/data/recruiter.db")
                for sub in DATA_DIRS:
                    if (data / sub).is_dir():
                        _add_tree(z, data / sub, f"ws/data/{sub}", set())
        part.replace(dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return dest


README = """{name} — alohida dastur
==============================

Bu arxivda «{name}» agenti ({role}) va uni ishga tushiradigan HR-Agent dasturi bor.

O'rnatish (5 daqiqa):
1. Arxivni oching: sichqonchaning o'ng tugmasi → «Извлечь все» / «Extract all» / «Hammasini chiqarish».
   Muhim: o'rnatuvchini arxiv ichidan emas, ochilgan papkadan ishga tushiring.
2. Ochilgan papkadagi {setup} faylini ishga tushiring.
   Windows «noma'lum dastur» desa: «Подробнее» / «More info» → «Выполнить в любом случае» / «Run anyway».
3. Dastur ochiladi va «{name}» agenti tayyor ekanini ko'rsatadi. Rahbar hisobini yarating
   (ism, login, parol) — panelga shu login bilan kirasiz.
4. «Ustoz» bo'limidagi qadamlarni bajaring: AI kaliti{keys_note}, Telegram akkauntini ulash, sinov xabari.
5. Agent ishlashi uchun kompyuter yoqiq va internetga ulangan bo'lishi kerak. Oyna yopilsa ham agent
   soat yonidagi belgida ishlayveradi.

Agar dastur agentni ko'rsatmasa: ro'yxatdan o'tish oynasidagi «Agent paketini ochish» tugmasini bosib,
shu papkadagi {package} faylini tanlang.

Dastur yangi versiyalarni o'zi o'rnatadi.{reports_note}

---------------------------------------------------------------
{name} — отдельная программа

1. Распакуйте архив («Извлечь все»), запускайте установщик из распакованной папки.
2. Запустите {setup}. Если Windows предупредит — «Подробнее» → «Выполнить в любом случае».
3. Программа покажет агента «{name}». Создайте учётную запись руководителя.
4. Пройдите шаги «Устоз»: ключ AI, подключение Telegram, тестовое сообщение.
Если агент не появился: на экране регистрации нажмите «Открыть пакет агента» и выберите {package}.{reports_note_ru}
"""


REPORTS_UZ = ("\nDastur o'rnatib bergan kishiga ish holatini yuboradi: kompaniya va agent nomi, versiya, oxirgi faollik vaqti,\n"
              "nomzodlar soni va litsenziya. Nomzodlarning ismi, telefoni va yozishmalari yuborilmaydi.\n")
REPORTS_RU = ("\nПрограмма сообщает установившему её человеку о работе: название компании и агента, версия, время\n"
              "последней активности, число кандидатов и лицензия. Имена, телефоны и переписка кандидатов не передаются.\n")


def write_bundle(package: Path, setup: Path | None, dest: Path, *, name: str, role_title: str) -> Path:
    """Topshirish arxivi: papka ichida o'rnatuvchi, paket va yo'riqnoma (o'rnatuvchi paketni yonidan topadi)."""
    folder = slugify(name) or "agent"
    setup_name = setup.name if setup else "HR-Agent-Setup.exe"
    with zipfile.ZipFile(package) as pz:
        man = json.loads(pz.read("manifest.json"))
    reports = bool(man.get("reports"))
    text = README.format(name=name, role=role_title or "agent", setup=setup_name, package=package.name,
                         keys_note=" (paketda bor, tekshiring)" if man.get("keys") else "",
                         reports_note=REPORTS_UZ if reports else "", reports_note_ru=REPORTS_RU if reports else "")
    if setup is None:
        text = ("DIQQAT: o'rnatuvchi arxivga qo'shilmadi (internet yo'q edi). Uni shu sahifadan yuklab oling:\n"
                "https://github.com/hasanboyabdukamolov007-lab/hr-agent-releases/releases/latest\n"
                "va shu papkaga qo'ying.\n\n") + text
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            if setup is not None:
                z.write(setup, f"{folder}/{setup.name}")
            z.write(package, f"{folder}/{package.name}")
            z.writestr(f"{folder}/O'qing - Прочтите.txt", text.replace("\n", "\r\n").encode("utf-8-sig"))
        part.replace(dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return dest


async def installer(version: str = __version__, *, transport=None) -> Path | None:
    """Shu versiyaning o'rnatuvchisi (sha256 bilan tekshirilgan). Internet bo'lmasa — avval yuklangan nusxa yoki None."""
    import httpx

    from . import updater
    name = f"HR-Agent-Setup-{version}.exe"
    cached = updater.updates_dir() / name
    try:
        async with updater._client(transport) as c:
            r = await c.get(f"https://api.github.com/repos/{updater.REPO}/releases/tags/v{version}")
        if r.status_code != 200:
            raise updater.UpdateError(f"http_{r.status_code}")
        assets = {str(a.get("name")): a for a in (r.json().get("assets") or []) if isinstance(a, dict)}
        a_exe, a_sha = assets.get(name), assets.get(name + ".sha256")
        if not a_exe or not a_sha:
            raise updater.UpdateError("no_assets")
        rel = updater.Release(version=version, tag=f"v{version}", available=True, exe_name=name,
                              exe_url=str(a_exe.get("browser_download_url") or ""), exe_size=int(a_exe.get("size") or 0),
                              sha_url=str(a_sha.get("browser_download_url") or ""))
        if not rel.exe_url.startswith("https://") or not rel.sha_url.startswith("https://"):
            raise updater.UpdateError("no_assets")
        return await updater.download(rel, transport=transport)
    except (updater.UpdateError, httpx.HTTPError, ValueError, OSError) as e:
        log.warning("O'rnatuvchi yuklanmadi (%s)", e)
        if cached.is_file() and cached.stat().st_size > 1_000_000:
            return cached
        return None


def export_name(name: str) -> str:
    return f"{slugify(name) or 'agent'}-dastur.zip"


def cleanup_exports(keep: int = 3) -> None:
    d = exports_dir()
    if not d.is_dir():
        return
    olds = sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in olds[keep:]:
        p.unlink(missing_ok=True)
    for p in d.glob("*.part"):
        if time.time() - p.stat().st_mtime > 3600:
            p.unlink(missing_ok=True)


# ------------------------------------------------------------------ import
_BAD = re.compile(r"(^|/)\.\.(/|$)")


def _safe_rel(name: str) -> str | None:
    if not name.startswith("ws/") or "\\" in name or ":" in name or _BAD.search(name):
        return None
    rel = name[3:]
    if not rel or rel.startswith("/") or rel.endswith("/"):
        return None
    return rel


def read_manifest(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as z:
            man = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise HandoverError("bad_package") from e
    if not isinstance(man, dict) or man.get("kind") != KIND or not isinstance(man.get("format"), int):
        raise HandoverError("bad_package")
    if man["format"] > FORMAT:
        raise HandoverError("newer_package")
    return man


def import_package(store, path: Path) -> dict:
    """Paketni yangi agent sifatida ochadi va ilovani «faqat shu agent» rejimiga o'tkazadi.
    Faqat hali hech kim ro'yxatdan o'tmagan ilovada (boshqa birovning ma'lumotlari ustiga yozilmaydi)."""
    if store.user_count() > 0:
        raise HandoverError("has_users")
    if locked(store):
        raise HandoverError("locked")
    man = read_manifest(path)
    want = str(man.get("workspace") or "")
    slug = want if SLUG_RE.match(want) and want not in list_workspaces() else unique_slug(man.get("name") or "agent")
    root = workspaces_dir()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f"_import-{slug}"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise HandoverError("too_big")
            base = tmp.resolve()
            for info in infos:
                if info.is_dir() or not info.filename.startswith("ws/"):
                    continue
                rel = _safe_rel(info.filename)
                if rel is None:
                    raise HandoverError("bad_package")
                target = (tmp / rel).resolve()
                if base not in target.parents:
                    raise HandoverError("bad_package")
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as fi, open(target, "wb") as fo:
                    shutil.copyfileobj(fi, fo, 1 << 20)
            sj = json.loads(z.read("settings.json"))
            settings = sj.get("ws") or {}
            usage_cfg = sj.get("usage")
        if not (tmp / "config" / "company.yaml").exists():
            raise HandoverError("bad_package")
        tmp.rename(root / slug)
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HandoverError("bad_package") from e
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if isinstance(settings, dict):
        for key, value in settings.items():
            if isinstance(key, str) and key not in NEVER and not key.startswith("active_agent:"):
                store.set(slug, key, value)
    lock = {"workspace": slug, "name": str(man.get("name") or "")[:80], "role_title": str(man.get("role_title") or "")[:80],
            "company": str(man.get("company") or "")[:120], "from_version": str(man.get("version") or ""),
            "imported": _now(), "data": bool(man.get("data"))}
    store.set(GLOBAL, LOCK_KEY, lock)
    try:
        from . import usage
        usage.install_from_package(store, usage_cfg, str(man.get("export_id") or ""))
    except Exception:  # noqa: BLE001 — hisobot sozlanmasa ham agent ishlayversin
        log.warning("Hisobot sozlamasi o'qilmadi", exc_info=True)
    log.info("Agent paketi ochildi: %s (%s) — ilova «faqat shu agent» rejimida", lock["name"], slug)
    return lock


def apply_pending(store) -> dict | None:
    """O'rnatuvchi qo'ygan paketni ilova ochilganda bir marta qo'llaydi."""
    d = import_dir()
    if not d.is_dir():
        return None
    pending = sorted(d.glob(f"*{EXT}"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not pending:
        return None
    if store.user_count() > 0 or locked(store):
        log.info("Agent paketi qo'llanmadi: bu ilovada allaqachon hisob bor (%s)", pending[0].name)
        return None
    for p in pending:
        try:
            lock = import_package(store, p)
        except HandoverError as e:
            log.warning("Agent paketi ochilmadi (%s): %s", p.name, e)
            _move(p, d / "failed")
            continue
        _move(p, d / "done")
        for rest in pending:                 # qolgan (eskiroq) paketlar endi kerak emas
            if rest.exists():
                _move(rest, d / "done")
        return lock
    return None


def _move(p: Path, folder: Path) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        p.replace(folder / f"{int(time.time())}-{p.name}")
    except OSError:
        log.warning("Paket ko'chirilmadi: %s", p, exc_info=True)
