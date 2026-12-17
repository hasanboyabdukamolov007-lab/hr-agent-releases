"""Tariflar shabloni. Sotuvchi panelda tahrirlaydi; litsenziya chiqarilganda tarif cheklovlari kalit ichiga
imzolab yoziladi. Shuning uchun mijoz o'z kompyuteridagi shablonni o'zgartirsa ham cheklovi o'zgarmaydi."""
from __future__ import annotations

import copy
import re
from typing import Any

UNLIMITED = -1
LIMIT_KEYS = ("roles", "channels", "ai_requests", "phone")
NAME_LANGS = ("uz", "ru", "en")
PLANS_KEY = "billing_plans"
MAX_PLANS = 12
MAX_PRICE = 10_000_000_000          # so'm
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")

DEFAULT_PLANS: list[dict[str, Any]] = [
    {"id": "start", "name": {"uz": "Start", "ru": "Старт", "en": "Start"},
     "roles": 1, "channels": 2, "ai_requests": 1000, "phone": False, "price_month": 0, "price_year": 0},
    {"id": "biznes", "name": {"uz": "Biznes", "ru": "Бизнес", "en": "Business"},
     "roles": 5, "channels": 5, "ai_requests": 10000, "phone": True, "price_month": 0, "price_year": 0},
    {"id": "korporativ", "name": {"uz": "Korporativ", "ru": "Корпоративный", "en": "Corporate"},
     "roles": UNLIMITED, "channels": UNLIMITED, "ai_requests": UNLIMITED, "phone": True,
     "price_month": 0, "price_year": 0},
]


class PlanError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _int(v: Any, lo: int, hi: int, field: str) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise PlanError("bad_plan", field) from None
    if n < lo or n > hi:
        raise PlanError("bad_plan", field)
    return n


def normalize_limits(raw: dict) -> dict:
    """Cheklovlar: son (-1 — cheksiz) va telefon (ha/yo'q)."""
    out = {}
    for k in ("roles", "channels", "ai_requests"):
        out[k] = _int(raw.get(k, UNLIMITED), UNLIMITED, 10_000_000, k)
    out["phone"] = bool(raw.get("phone", False))
    return out


def normalize_plan(raw: dict) -> dict:
    pid = str(raw.get("id", "")).strip().lower()
    if not _ID.match(pid):
        raise PlanError("bad_plan", "id")
    name_raw = raw.get("name") or {}
    if isinstance(name_raw, str):
        name_raw = {lang: name_raw for lang in NAME_LANGS}
    names = {lang: str(name_raw.get(lang) or "").strip()[:40] for lang in NAME_LANGS}
    first = next((n for n in names.values() if n), "")
    if not first:
        raise PlanError("bad_plan", "name")
    names = {lang: n or first for lang, n in names.items()}
    plan = {"id": pid, "name": names, **normalize_limits(raw)}
    plan["price_month"] = _int(raw.get("price_month", 0), 0, MAX_PRICE, "price_month")
    plan["price_year"] = _int(raw.get("price_year", 0), 0, MAX_PRICE, "price_year")
    return plan


def normalize_plans(items: list) -> list[dict]:
    if not isinstance(items, list) or not items:
        raise PlanError("bad_plan", "empty")
    if len(items) > MAX_PLANS:
        raise PlanError("bad_plan", "too_many")
    plans = [normalize_plan(p if isinstance(p, dict) else {}) for p in items]
    ids = [p["id"] for p in plans]
    if len(set(ids)) != len(ids):
        raise PlanError("bad_plan", "duplicate_id")
    return plans


def load(store) -> list[dict]:
    from ..store import GLOBAL
    raw = store.get(GLOBAL, PLANS_KEY)
    if raw:
        try:
            return normalize_plans(raw)
        except PlanError:
            pass
    return copy.deepcopy(DEFAULT_PLANS)


def save(store, items: list) -> list[dict]:
    from ..store import GLOBAL
    plans = normalize_plans(items)
    store.set(GLOBAL, PLANS_KEY, plans)
    return plans


def reset(store) -> list[dict]:
    from ..store import GLOBAL
    store.set(GLOBAL, PLANS_KEY, None)
    return copy.deepcopy(DEFAULT_PLANS)


def find(plans: list[dict], pid: str) -> dict | None:
    return next((p for p in plans if p["id"] == pid), None)


def title(plan: dict, lang: str) -> str:
    base = "uz" if lang.startswith("uz") else lang
    return plan["name"].get(base) or plan["name"].get("uz") or plan["id"]


def limits_of(plan: dict) -> dict:
    return {k: plan[k] for k in LIMIT_KEYS}
