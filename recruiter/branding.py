"""3.8.1: panel nomi va kompaniya logosi (har bir kompaniya o'zi uchun).

Saqlanadi: kompaniyaning asosiy agenti (foydalanuvchining «workspace»i) sozlamasida, kalit «brand»:
  {"name": "Nur Print HR", "logo": "data:image/png;base64,..."}
Kirish oynasi uchun oxirgi saqlangani umumiy («_global») sozlamada ham turadi — hali hech kim kirmagan payt.
Logo panelda <img> orqali ko'rsatiladi; faqat PNG, JPEG, WEBP (SVG emas) va 400 KB gacha.
"""
from __future__ import annotations

import base64
import re

from .store import GLOBAL

KEY = "brand"
LOGIN_KEY = "brand_login"
MAX_NAME = 40
MAX_LOGO = 400 * 1024                  # dekodlangan bayt
_DATA_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)$")
_MAGIC = {"png": (b"\x89PNG\r\n\x1a\n",), "jpeg": (b"\xff\xd8\xff",), "webp": (b"RIFF",)}


class BrandError(ValueError):
    """Kod: brand_bad_logo, brand_logo_big."""


def clean_name(name: str | None) -> str:
    s = re.sub(r"\s+", " ", str(name or ""))
    return re.sub(r"[\x00-\x1f<>]", "", s).strip()[:MAX_NAME]


def check_logo(logo: str | None) -> str:
    if not logo:
        return ""
    m = _DATA_RE.match(logo.strip())
    if not m:
        raise BrandError("brand_bad_logo")
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except ValueError as e:
        raise BrandError("brand_bad_logo") from e
    if len(raw) > MAX_LOGO:
        raise BrandError("brand_logo_big")
    if not any(raw.startswith(sig) for sig in _MAGIC[m.group(1)]) or (m.group(1) == "webp" and raw[8:12] != b"WEBP"):
        raise BrandError("brand_bad_logo")
    return logo.strip()


def get(store, workspace: str | None) -> dict:
    v = store.get(workspace, KEY, None, inherit=False) if workspace else None
    if not isinstance(v, dict):
        v = store.get(GLOBAL, LOGIN_KEY, None, inherit=False) if not workspace else None
    v = v if isinstance(v, dict) else {}
    return {"name": clean_name(v.get("name")), "logo": str(v.get("logo") or "")}


def save(store, workspace: str, *, name: str | None, logo: str | None, keep_logo: bool) -> dict:
    cur = get(store, workspace)
    out = {"name": clean_name(name), "logo": cur["logo"] if keep_logo else check_logo(logo)}
    store.set(workspace, KEY, out)
    store.set(GLOBAL, LOGIN_KEY, out)
    return out


def login_name(store) -> str:
    return get(store, None)["name"]
