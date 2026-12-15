"""Kompaniya manzili: {address} o'rniga joriy manzilni qo'yish va eskirgan manzil/tuman nusxalarini topish/tuzatish.

Manzil company.address da BIR joyda turadi. Boshqa matnlarda (skrining savoli, suhbat joyi, vakansiya joyi, rubrika)
uni takrorlash o'rniga {address} yoziladi — prompt tuzilayotganda shu yerda joriy manzil bilan almashtiriladi.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from .config import AppConfig, Company, Vacancy

PLACEHOLDER = "{address}"
# "Olmazor tumani", "Olmazor tumanidan", "Олмазор тумани" — tuman nomi + "tumani" (qo'shimchalari bilan)
DISTRICT_RE = re.compile(r"([^\W\d_][\w'ʻʼ‘’`-]*)\s+(tuman[iі]\w*|туман[иі]\w*)", re.IGNORECASE)
TRAILING_NOTE_RE = re.compile(r"\s*(\([^()]*\))\s*$")
# Skanerlanmaydigan maydonlar (identifikatorlar, tanlovlar)
SKIP_KEYS = {"id", "slug", "status", "playbook", "kind", "language", "currency", "url"}


def district(text: str) -> str | None:
    m = DISTRICT_RE.search(text or "")
    return m.group(1) if m else None


def fill(text: str, address: str) -> str:
    """{address} -> joriy manzil. str.replace — matndagi boshqa qavslar ({...}) buzilmaydi."""
    return text.replace(PLACEHOLDER, address.strip() or "ofis") if PLACEHOLDER in text else text


# ------------------------------------------------------------------ obxod
def _walk(node, path: str, skip_top: set[str] = frozenset()):
    """(yo'l, konteyner, kalit, qiymat) — barcha matn barglari."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k in SKIP_KEYS or k in skip_top:
                continue
            p = f"{path}.{k}" if path else k
            if isinstance(v, str):
                yield p, node, k, v
            else:
                yield from _walk(v, p)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            label = v.get("id") if isinstance(v, dict) and v.get("id") else i
            p = f"{path}[{label}]"
            if isinstance(v, str):
                yield p, node, i, v
            else:
                yield from _walk(v, p)


def _dumps(cfg: AppConfig) -> tuple[dict, dict[str, dict]]:
    return cfg.company.model_dump(mode="json"), {s: v.model_dump(mode="json") for s, v in cfg.vacancies.items()}


def _leaves(company: dict, vacancies: dict[str, dict]):
    # (yo'l, konteyner, kalit, qiymat, joy maydonimi)
    for p, cont, k, val in _walk(company, "company", skip_top={"address", "name"}):
        yield p, cont, k, val, p == "company.interview.place"
    for slug, vd in vacancies.items():
        for p, cont, k, val in _walk(vd, f"vacancy:{slug}"):
            yield p, cont, k, val, p == f"vacancy:{slug}.location"


def _rebuild(cfg: AppConfig, company: dict, vacancies: dict[str, dict]) -> AppConfig:
    return AppConfig(company=Company(**company), vacancies={s: Vacancy(**v) for s, v in vacancies.items()},
                     sources=cfg.sources, knowledge=cfg.knowledge, knowledge_files=cfg.knowledge_files)


# ------------------------------------------------------------------ prompt uchun ko'rinish
def render(cfg: AppConfig) -> AppConfig:
    """Prompt/nomzodga ko'rinadigan nusxa: {address} -> joriy manzil; bo'sh suhbat joyi va vakansiya joyi -> manzil.
    Asl sozlama o'zgarmaydi (panel va YAML'da {address} saqlanadi)."""
    addr = cfg.company.address.strip()
    company, vacancies = _dumps(cfg)
    for _, cont, k, val, _loc in _leaves(company, vacancies):
        cont[k] = fill(val, addr)
    if not company["interview"]["place"].strip():
        company["interview"]["place"] = addr
    for vd in vacancies.values():
        if not vd["location"].strip():
            vd["location"] = addr
    return _rebuild(cfg, company, vacancies)


# ------------------------------------------------------------------ tekshiruv va tuzatish
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _stale_reason(text: str, current: str | None, old_addresses: list[str]) -> bool:
    low = _norm(text)
    if any(_norm(a) in low for a in old_addresses):
        return True
    cur = (current or "").lower()
    return any(m.group(1).lower() != cur for m in DISTRICT_RE.finditer(text))


def _olds(cfg: AppConfig, old_addresses) -> list[str]:
    cur = _norm(cfg.company.address)
    return [a for a in dict.fromkeys(a.strip() for a in old_addresses or []) if a and _norm(a) != cur]


def find_stale(cfg: AppConfig, old_addresses=()) -> list[dict]:
    """Joriy manzildagi tumandan boshqa tumanni yoki eski manzilni eslatgan matn maydonlari."""
    current = district(cfg.company.address)
    olds = _olds(cfg, old_addresses)
    company, vacancies = _dumps(cfg)
    return [{"where": p, "text": val} for p, _c, _k, val, _loc in _leaves(company, vacancies)
            if _stale_reason(val, current, olds)]


def _fix_text(text: str, current: str | None, olds: list[str], location: bool) -> str:
    if location:
        note = TRAILING_NOTE_RE.search(text)
        return PLACEHOLDER + (f" {note.group(1)}" if note else "")
    for a in sorted(olds, key=len, reverse=True):
        text = re.sub(re.escape(a.strip()).replace(r"\ ", r"\s+"), PLACEHOLDER, text, flags=re.IGNORECASE)

    def sub(m: re.Match) -> str:
        if current and m.group(1).lower() == current.lower():
            return m.group(0)
        return f"{current} {m.group(2)}" if current else PLACEHOLDER
    return DISTRICT_RE.sub(sub, text)


def fix_stale(cfg: AppConfig, old_addresses=()) -> tuple[AppConfig, int]:
    """Eskirgan eslatmalarni tuzatadi: joy maydonlari -> {address} (oxiridagi "(sex)" kabi izoh saqlanadi);
    boshqa matnlarda eski manzil -> {address}, eski "X tumani" -> joriy "Y tumani". Natija: (yangi sozlama, soni)."""
    current = district(cfg.company.address)
    olds = _olds(cfg, old_addresses)
    company, vacancies = _dumps(cfg)
    count = 0
    for _p, cont, k, val, loc in list(_leaves(company, vacancies)):
        if not _stale_reason(val, current, olds):
            continue
        new = _fix_text(val, current, olds, loc)
        if new != val:
            cont[k] = new
            count += 1
    return (_rebuild(cfg, company, vacancies), count) if count else (cfg, 0)


def known_addresses(history_dir: Path) -> list[str]:
    """Tarix nusxalaridagi (config/history/*/company.yaml) avvalgi manzillar."""
    out: list[str] = []
    if not history_dir.is_dir():
        return out
    for p in sorted(history_dir.glob("*/company.yaml")):
        try:
            a = str((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("address") or "").strip()
        except Exception:  # noqa: BLE001 — buzilgan nusxa e'tiborsiz
            continue
        if a and a not in out:
            out.append(a)
    return out
