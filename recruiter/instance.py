"""3.10.0: bir kompyuterda bir nechta alohida o'rnatilgan agent dasturi.

Har bir o'rnatish o'z «nusxa kodi» (instance id) bilan ishlaydi: o'rnatuvchi (packaging/hr_agent.iss) uni
/INSTANCE=<kod> parametridan yoki yonidagi agent paketi (.hragent) nomidan oladi va dastur papkasiga
instance.txt qilib yozadi. Dastur shu fayldan o'qiydi va o'ziga alohida:
  - ma'lumot papkasi:     %LOCALAPPDATA%\\HR-Agent-<kod>
  - «ishlayapti» mutexi:   HR-Agent-App-Running-<kod>   (o'rnatuvchi faqat shu nusxani kutadi/yopadi)
  - Windows bilan birga:   Run qiymati HR-Agent-<kod>
  - panel porti, sessiya cookie'si, oyna/belgi nomi
oladi. Kod bo'lmasa (oddiy o'rnatish) — hammasi avvalgidek, nomlar o'zgarmaydi (eski o'rnatishlar ham shunday
yangilanadi).
"""
from __future__ import annotations

import os
import re
import sys
import zlib
from functools import lru_cache
from pathlib import Path

FILE_NAME = "instance.txt"
ENV = "HR_AGENT_INSTANCE"
BASE = "HR-Agent"
MAX_LEN = 30


def clean(raw: str | None) -> str:
    """Erkin matn -> xavfsiz kod: kichik lotin harf, raqam va '-' (bo'sh bo'lishi mumkin).
    O'rnatuvchidagi SanitizeId bilan bir xil qoida."""
    s = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return s[:MAX_LEN].strip("-")


def _exe_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def read_id(exe_dir: Path | None = None, env: dict | None = None) -> str:
    env = os.environ if env is None else env
    if ENV in env:
        return clean(env.get(ENV))
    try:
        return clean((exe_dir or _exe_dir()).joinpath(FILE_NAME).read_text(encoding="utf-8-sig"))
    except OSError:
        return ""


@lru_cache(maxsize=1)
def instance_id() -> str:
    return read_id()


def suffix(iid: str | None = None) -> str:
    iid = instance_id() if iid is None else iid
    return f"-{iid}" if iid else ""


def app_name(iid: str | None = None) -> str:
    """Papka, mutex va Run qiymati uchun nom: HR-Agent yoki HR-Agent-<kod>."""
    return BASE + suffix(iid)


def default_port(base: int, iid: str | None = None) -> int:
    """Har nusxaga barqaror alohida port (oddiy o'rnatish — base). Band bo'lsa desktop bo'sh port oladi."""
    iid = instance_id() if iid is None else iid
    if not iid:
        return base
    return base + 1 + zlib.crc32(iid.encode()) % 400
