"""Ochiq manzil: Meta (WhatsApp/Instagram/Messenger) va sayt chati kompyuteringizga xabar yetkaza olishi uchun.

Uch usul (hammasi bepul):
  • quick  — Cloudflare «Quick Tunnel»: ro'yxatdan o'tmasdan, darhol. Manzil (…trycloudflare.com) har ishga
             tushganda o'zgaradi — Meta webhook manzilini yangilash kerak bo'ladi. Sinov uchun.
  • token  — Cloudflare Tunnel (o'z domeningiz, doimiy manzil). Cloudflare panelida tunnel yaratib tokenni qo'yasiz.
  • manual — o'zingizning ochiq manzilingiz (server, boshqa xizmat).
Dastur cloudflared'ni o'zi yuklab olmaydi va o'rnatmaydi — faqat kompyuterda bor-yo'qligini tekshiradi.
Tashqaridan faqat /hook/... va /w/... manzillari ochiq; panelning qolgan qismi tunnel orqali yopiq (app.py darvozasi).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from ..settings import get_store
from ..store import GLOBAL

log = logging.getLogger("recruiter.channels.tunnel")
QUICK_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
MODES = ("quick", "token", "manual")


def find_binary() -> str | None:
    custom = get_store().get(GLOBAL, "tunnel_binary") or ""
    if custom and Path(custom).is_file():
        return str(custom)
    found = shutil.which("cloudflared")
    if found:
        return found
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            if base:
                p = Path(base) / "cloudflared" / "cloudflared.exe"
                if p.is_file():
                    return str(p)
    return None


def clean_public_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.path not in ("", "/") or u.query or u.username:
        raise ValueError("bad_public_url")
    return f"https://{u.hostname}" + (f":{u.port}" if u.port else "")


class Tunnel:
    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.url = ""
        self.error = ""
        self.lines: deque[str] = deque(maxlen=40)
        self._reader: asyncio.Task | None = None

    # ------------------------------------------------------------------ sozlamalar
    @staticmethod
    def settings() -> dict:
        st = get_store()
        return {"mode": st.get(GLOBAL, "tunnel_mode") or "quick",
                "public_url": st.get(GLOBAL, "tunnel_public_url") or "",
                "token_set": bool(st.get(GLOBAL, "tunnel_secret")),
                "autostart": bool(st.get(GLOBAL, "tunnel_autostart"))}

    @staticmethod
    def save(mode: str | None = None, public_url: str | None = None, token: str | None = None) -> None:
        st = get_store()
        if mode is not None:
            if mode not in MODES:
                raise ValueError("bad_mode")
            st.set(GLOBAL, "tunnel_mode", mode)
        if public_url is not None:
            st.set(GLOBAL, "tunnel_public_url", clean_public_url(public_url))
        if token is not None and token.strip():
            tok = token.strip()
            if len(tok) > 2000 or any(c.isspace() for c in tok):
                raise ValueError("bad_token")
            st.set(GLOBAL, "tunnel_secret", tok)

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def public_base(self) -> str:
        s = self.settings()
        if s["mode"] == "quick":
            return self.url if self.running else ""
        if s["mode"] == "token":
            return s["public_url"] if self.running else ""
        return s["public_url"]

    def public_host(self) -> str:
        base = self.public_base() or self.settings()["public_url"]
        return (urlsplit(base).hostname or "").lower() if base else ""

    def status(self) -> dict:
        binary = find_binary()
        return {**self.settings(), "installed": bool(binary), "binary": binary or "", "running": self.running,
                "url": self.url, "public_base": self.public_base(), "error": self.error,
                "log": list(self.lines)[-12:]}

    # ------------------------------------------------------------------ ishga tushirish
    async def start(self, port: int) -> dict:
        await self.stop(remember=False)
        s = self.settings()
        self.error = ""
        self.url = ""
        if s["mode"] == "manual":
            if not s["public_url"]:
                raise ValueError("bad_public_url")
            get_store().set(GLOBAL, "tunnel_autostart", True)
            return self.status()
        binary = find_binary()
        if not binary:
            raise ValueError("no_cloudflared")
        env = dict(os.environ)
        args = [binary, "tunnel", "--no-autoupdate"]
        if s["mode"] == "token":
            tok = get_store().get(GLOBAL, "tunnel_secret") or ""
            if not tok:
                raise ValueError("bad_token")
            if not s["public_url"]:
                raise ValueError("bad_public_url")
            env["TUNNEL_TOKEN"] = tok           # buyruq qatorida ko'rinmasin
            args += ["run"]
        else:
            args += ["--url", f"http://127.0.0.1:{int(port)}"]
        kw: dict = {}
        if sys.platform == "win32":
            kw["creationflags"] = 0x08000000    # CREATE_NO_WINDOW — qora oyna chiqmasin
        self.proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
                                                         stdout=asyncio.subprocess.DEVNULL,
                                                         stderr=asyncio.subprocess.PIPE, env=env, **kw)
        self._reader = asyncio.create_task(self._read())
        get_store().set(GLOBAL, "tunnel_autostart", True)
        get_store().set(GLOBAL, "tunnel_port", int(port))
        if s["mode"] == "quick":
            for _ in range(60):                 # manzil odatda 3–10 soniyada chiqadi
                if self.url or not self.running:
                    break
                await asyncio.sleep(0.5)
            if not self.url:
                self.error = self.error or "Quick Tunnel manzili chiqmadi"
        else:
            await asyncio.sleep(2)
            if not self.running:
                self.error = self.error or "cloudflared to'xtab qoldi"
        return self.status()

    async def _read(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").strip()
            text = re.sub(r"(?i)(token[=: ]+)\S+", r"\1***", text)[:300]
            self.lines.append(text)
            m = QUICK_RE.search(text)
            if m and not self.url and "api.trycloudflare.com" not in m.group(0):
                self.url = m.group(0)
            if " ERR " in f" {text} " and not self.error:
                self.error = text[-200:]
        rc = await self.proc.wait()
        if rc and not self.error:
            self.error = f"cloudflared chiqdi (kod {rc})"

    async def stop(self, remember: bool = True) -> dict:
        if remember:
            get_store().set(GLOBAL, "tunnel_autostart", False)
        p = self.proc
        if p is not None and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 5)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()
        if self._reader:
            self._reader.cancel()
            self._reader = None
        self.proc = None
        self.url = ""
        return self.status()

    async def autostart(self) -> None:
        st = get_store()
        if not st.get(GLOBAL, "tunnel_autostart"):
            return
        try:
            await self.start(int(st.get(GLOBAL, "tunnel_port") or 8765))
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            log.warning("Tunnel avtomatik ishga tushmadi: %s", e)


TUNNEL = Tunnel()
