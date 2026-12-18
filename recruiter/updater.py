"""Avtomatik yangilanish: GitHub Releases'dan yangi versiyani topadi, yuklab oladi (sha256 tekshiruvi bilan)
va Inno Setup o'rnatuvchisini jim rejimda ishga tushiradi. O'rnatuvchi ilovani yopadi, yangilaydi va qayta ochadi.

Reliz: tag vX.Y.Z, fayllar HR-Agent-Setup-X.Y.Z.exe va HR-Agent-Setup-X.Y.Z.exe.sha256 (hex dayjest).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from . import __version__
from .settings import data_root, get_store

log = logging.getLogger("recruiter.updater")

REPO = "hasanboyabdukamolov007-lab/hr-agent-releases"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = "HR-Agent-Updater"
TIMEOUT = 15.0
MAX_BYTES = 300 * 1024 * 1024
FIRST_DELAY = 60                 # ilova ochilgandan keyin birinchi tekshiruv (soniya)
INTERVAL = 15 * 60               # keyingi tekshiruvlar oralig'i (GitHub: IP boshiga soatiga 60 so'rov)
CALL_RETRY = 10 * 60             # jonli qo'ng'iroq tugashini kutish
SILENT_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/FORCECLOSEAPPLICATIONS",
               "/AUTORELAUNCH"]
EXIT_GRACE = 20                  # o'rnatuvchi ilova yopilishini 30 s kutadi: shundan oldin jarayon albatta tugaydi
REOPEN_MARKER = "reopen_panel"   # paneldan bosilgan yangilanish: yangi versiya oynasi bilan ochiladi
SETTING = "auto_update"          # AppStore, "_global" doirasi (butun ilova uchun)
GLOBAL = "_global"
NOT_FROZEN = ("not_frozen: yangilanish faqat o'rnatilgan Windows ilovasida (HR-Agent.exe) o'rnatiladi; "
              "dasturchi rejimida (python) o'rnatuvchini qo'lda ishga tushiring")
_VER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_HEX_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")


class UpdateError(RuntimeError):
    """Kod (masalan, 'not_frozen', 'sha256_mismatch') — panel uni tarjima qiladi."""


@dataclass
class Release:
    version: str                  # "2.1.0"
    tag: str
    available: bool               # joriy versiyadan yangimi
    exe_name: str = ""
    exe_url: str = ""
    exe_size: int = 0
    sha_url: str = ""
    notes: str = ""


def parse_version(s: str | None) -> tuple[int, int, int] | None:
    """'v2.1.0' → (2, 1, 0). Prerelease/qo'shimchali teglar ('2.1.0-rc1') → None (e'tiborsiz)."""
    m = _VER_RE.match((s or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def is_newer(candidate: str | None, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


def _client(transport: httpx.AsyncBaseTransport | None, timeout: float = TIMEOUT) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=True,
                             headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})


async def check(current: str = __version__, *, transport: httpx.AsyncBaseTransport | None = None) -> Release | None:
    """Oxirgi relizni o'qiydi. None — mos reliz yo'q (draft/prerelease/noto'g'ri teg).
    Tarmoq xatosi → UpdateError."""
    try:
        async with _client(transport) as c:
            r = await c.get(API_URL)
    except httpx.HTTPError as e:
        raise UpdateError(f"network: {e.__class__.__name__}") from e
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise UpdateError(f"http_{r.status_code}")
    try:
        d = r.json()
    except ValueError as e:
        raise UpdateError("bad_response") from e
    if not isinstance(d, dict) or d.get("draft") or d.get("prerelease"):
        return None
    tag = str(d.get("tag_name") or "")
    ver = parse_version(tag)
    if ver is None:
        return None
    version = ".".join(map(str, ver))
    rel = Release(version=version, tag=tag, available=is_newer(version, current), notes=str(d.get("body") or "")[:2000])
    if not rel.available:
        return rel
    exe = f"HR-Agent-Setup-{version}.exe"
    assets = {str(a.get("name")): a for a in d.get("assets") or [] if isinstance(a, dict)}
    a_exe, a_sha = assets.get(exe), assets.get(exe + ".sha256")
    if not a_exe or not a_sha:
        raise UpdateError("no_assets")
    rel.exe_name, rel.exe_url = exe, str(a_exe.get("browser_download_url") or "")
    rel.exe_size, rel.sha_url = int(a_exe.get("size") or 0), str(a_sha.get("browser_download_url") or "")
    if not rel.exe_url.startswith("https://") or not rel.sha_url.startswith("https://"):
        raise UpdateError("no_assets")
    return rel


def updates_dir() -> Path:
    return data_root() / "updates"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


async def download(rel: Release, dest: Path | None = None, *,
                   transport: httpx.AsyncBaseTransport | None = None) -> Path:
    """O'rnatuvchini yuklab oladi va sha256 ni aniq tekshiradi. Mos kelmasa — fayl o'chiriladi (UpdateError)."""
    if not rel.available or not rel.exe_url:
        raise UpdateError("no_update")
    dest = dest or updates_dir()
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / Path(rel.exe_name).name
    part = target.with_name(target.name + ".part")
    try:
        async with _client(transport, timeout=TIMEOUT) as c:
            r = await c.get(rel.sha_url)
            m = _HEX_RE.search(r.text) if r.status_code == 200 else None
            if not m:
                raise UpdateError("bad_checksum_file")
            expected = m.group(1).lower()
            if target.exists() and _sha256(target) == expected:
                return target                       # avval yuklangan, butun
            if rel.exe_size > MAX_BYTES:
                raise UpdateError("too_large")
            h, n = hashlib.sha256(), 0
            async with c.stream("GET", rel.exe_url) as resp:
                if resp.status_code != 200:
                    raise UpdateError(f"http_{resp.status_code}")
                if int(resp.headers.get("content-length") or 0) > MAX_BYTES:
                    raise UpdateError("too_large")
                with open(part, "wb") as f:
                    async for chunk in resp.aiter_bytes(1 << 16):
                        n += len(chunk)
                        if n > MAX_BYTES:
                            raise UpdateError("too_large")
                        h.update(chunk)
                        f.write(chunk)
    except httpx.HTTPError as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"network: {e.__class__.__name__}") from e
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if h.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise UpdateError("sha256_mismatch")
    os.replace(part, target)
    return target


def can_apply() -> bool:
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def install_log(path: Path) -> Path:
    """O'rnatuvchi jurnali (Inno Setup /LOG=): yangilanish o'tmasa sababi shu yerda."""
    return Path(path).with_suffix(".log")


def reopen_marker() -> Path:
    return updates_dir() / REOPEN_MARKER


def consume_reopen_marker(max_age: float = 3600.0) -> bool:
    """Yangilanishdan keyingi birinchi ishga tushish paneldan bosilgan yangilanishdanmi? Belgi bir marta o'qiladi."""
    p = reopen_marker()
    try:
        fresh = (time.time() - p.stat().st_mtime) <= max_age
    except OSError:
        return False
    p.unlink(missing_ok=True)
    return fresh


def _hard_exit() -> None:
    log.warning("Ilova %s soniyada muloyim yopilmadi — yangilanish uchun majburan yopilmoqda", EXIT_GRACE)
    logging.shutdown()
    os._exit(0)


def apply(path: Path, shutdown: Callable[[], None] | None = None, *, reopen_panel: bool = False,
          popen: Callable = subprocess.Popen, exit_after: float | None = EXIT_GRACE) -> None:
    """O'rnatuvchini jim rejimda alohida jarayon sifatida ishga tushiradi va ilovani yopadi.
    O'rnatuvchi ilova jarayoni tugashini kutadi, yangilaydi va HR-Agent.exe ni qayta ochadi (/AUTORELAUNCH).

    Muloyim yopilish (Telegram, qo'ng'iroqlar, panel ulanishlari) osilib qolsa ham jarayon EXIT_GRACE soniyada
    majburan tugaydi: aks holda o'rnatuvchi band fayllarni almashtira olmaydi va yangilanish jimgina o'tmaydi."""
    if not can_apply():
        raise UpdateError(NOT_FROZEN)
    path = Path(path)
    if not path.is_file():
        raise UpdateError("no_installer")
    marker = reopen_marker()
    if reopen_panel:
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(path.name, encoding="utf-8")
        except OSError:
            log.warning("Qayta ochish belgisi yozilmadi", exc_info=True)
    else:
        marker.unlink(missing_ok=True)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    args = [str(path), *SILENT_ARGS, f"/LOG={install_log(path)}"]
    from .instance import instance_id
    if instance_id():          # 3.10.0: alohida o'rnatilgan nusxa o'z papkasida yangilansin
        args.append(f"/INSTANCE={instance_id()}")
    try:
        popen(args, creationflags=flags, close_fds=True,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        marker.unlink(missing_ok=True)
        raise UpdateError(f"installer_start: {e.__class__.__name__}") from e
    log.info("Yangilanish o'rnatuvchisi ishga tushdi: %s — ilova yopilmoqda", path.name)
    if exit_after is not None:
        t = threading.Timer(exit_after, _hard_exit)
        t.daemon = True
        t.start()
    if shutdown is not None:
        shutdown()


class CallActive(UpdateError):
    pass


class Updater:
    """Holat + fon sikli. Panel API shu obyekt orqali ishlaydi."""

    def __init__(self, *, calls_active: Callable[[], bool] = lambda: False,
                 shutdown: Callable[[], None] | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, current: str = __version__):
        self.calls_active = calls_active
        self.shutdown = shutdown
        self.transport = transport
        self.current = current
        self.status = "idle"     # idle|checking|up_to_date|available|downloading|installing|error
        self.latest: str | None = None
        self.release: Release | None = None
        self.last_check: str | None = None
        self.error = ""
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ sozlama
    @property
    def auto_update(self) -> bool:
        return bool(get_store().get(GLOBAL, SETTING, True))

    def set_auto_update(self, on: bool) -> None:
        get_store().set(GLOBAL, SETTING, bool(on))

    def state(self) -> dict:
        return {"version": self.current, "latest": self.latest,
                "available": bool(self.release and self.release.available),
                "auto_update": self.auto_update, "status": self.status, "last_check": self.last_check,
                "error": self.error, "can_install": can_apply()}

    # ------------------------------------------------------------------ amallar
    async def check_now(self) -> dict:
        from .db import now_iso
        async with self._lock:
            self.status, self.error = "checking", ""
            try:
                rel = await check(self.current, transport=self.transport)
            except UpdateError as e:
                self.status, self.error = "error", str(e)
                log.warning("Yangilanishni tekshirib bo'lmadi: %s", e)
            else:
                self.release = rel
                self.latest = rel.version if rel else None
                self.status = "available" if rel and rel.available else "up_to_date"
                if rel and rel.available:
                    log.info("Yangi versiya bor: %s (joriy %s)", rel.version, self.current)
            self.last_check = now_iso()
        return self.state()

    async def install_now(self, reopen_panel: bool = False) -> dict:
        """Yuklab olish + o'rnatish. Jonli qo'ng'iroq bo'lsa — CallActive.
        reopen_panel: paneldan bosilgan — yangi versiya oynasi bilan ochiladi (avtomatik yangilanish — fonda)."""
        if self.calls_active():
            raise CallActive("call_active")
        if not can_apply():
            raise UpdateError(NOT_FROZEN)
        if not (self.release and self.release.available):
            await self.check_now()
        rel = self.release
        if not (rel and rel.available):
            raise UpdateError(self.error or "no_update")
        async with self._lock:
            self.status, self.error = "downloading", ""
            try:
                path = await download(rel, transport=self.transport)
                if self.calls_active():            # yuklab olish paytida qo'ng'iroq boshlangan bo'lishi mumkin
                    self.status = "available"
                    raise CallActive("call_active")
                self.status = "installing"
                apply(path, self.shutdown, reopen_panel=reopen_panel)
            except CallActive:
                raise
            except UpdateError as e:
                self.status, self.error = "error", str(e)
                log.warning("Yangilanish o'rnatilmadi: %s", e)
                raise
        return self.state()

    async def tick(self) -> float:
        """Bitta sikl: tekshirish, kerak bo'lsa avtomatik o'rnatish. Keyingi tekshiruvgacha soniya qaytaradi."""
        await self.check_now()
        if not (self.release and self.release.available) or not self.auto_update or not can_apply():
            return INTERVAL
        if self.calls_active():
            log.info("Yangilanish %s kutmoqda: jonli qo'ng'iroq davom etmoqda", self.release.version)
            return CALL_RETRY
        try:
            await self.install_now()
        except CallActive:
            return CALL_RETRY
        except UpdateError:
            return INTERVAL
        return INTERVAL

    async def run(self, first_delay: float = FIRST_DELAY) -> None:
        await asyncio.sleep(first_delay)
        while True:
            try:
                delay = await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — fon sikli ilovani hech qachon yiqitmaydi
                self.status, self.error = "error", str(e)[:300]
                log.warning("Yangilanish siklida xato: %s", e)
                delay = INTERVAL
            await asyncio.sleep(delay)
