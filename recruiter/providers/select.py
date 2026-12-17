""""auto" rejimi: kaliti bor provayderlar ichidan vazifaga yetadigan eng arzon model.

Qoidalar (sodda va oldindan aytib bo'ladigan):
- faqat katalogda `verified=True` va narxi ma'lum modellar; narxi rasmiy manbadan tasdiqlangan
  (pricing.Price.confirmed) modellar oldin, tasdiqlanmagani (masalan, matbuotdan) — faqat ulardan keyin;
- rol: "fast" (suhbat, qisqa javoblar) — kamida "lite"; "main" (baholash, reja, vositalar) — kamida "standard";
- imkoniyat: xabarda rasm bo'lsa — vision, PDF bo'lsa — docs, vositalar bo'lsa — tools;
- narx: aralash narx = (3 × kirish + chiqish) / 4 (odatiy so'rovda kirish chiqishdan ~3 baravar ko'p);
- sxema/JSON xatosida bir pog'ona yuqori modelga ko'tariladi (`escalate`).

Vazifa narxi chegarasi (`max_task_usd`): so'rovdan oldin taxminiy narx (`estimate_usd`) hisoblanadi. "auto" rejimida
chegaraga sig'adigan arzonroq model olinadi; qo'lda tanlangan model chegaradan oshsa so'rov yuborilmaydi.
"""
from __future__ import annotations

from typing import Iterable

from .. import pricing
from .catalog import MODELS, Model, model_info, tier_rank
from .common import rough_tokens

ROLE_MIN_TIER = {"fast": "lite", "main": "standard"}
TYPICAL_OUTPUT = 4000        # oldindan baholashda chiqish tokenlari shundan oshmaydi deb hisoblanadi


def blended(model_id: str) -> float | None:
    """1 mln token uchun aralash narx (USD). Narxi noma'lum — None."""
    p = pricing.price(model_id)
    if p is None:
        return None
    return (3 * p.text_in + p.out) / 4


def candidates(providers: Iterable[str], role: str = "main", needs: Iterable[str] = (), *,
               min_tier: str | None = None) -> list[Model]:
    """Shartga mos modellar — arzonidan qimmatiga. providers — kaliti bor provayderlar."""
    have = set(providers)
    need = set(needs)
    floor = tier_rank(min_tier or ROLE_MIN_TIER.get(role, "standard"))
    out: list[tuple[int, float, int, Model]] = []
    for m in MODELS:
        if m.provider not in have or not m.verified or tier_rank(m.tier) < floor:
            continue
        if ("vision" in need and not m.vision) or ("docs" in need and not m.docs) or ("tools" in need and not m.tools):
            continue
        p = pricing.price(m.id)
        if p is None:
            continue
        out.append((0 if p.confirmed else 1, (3 * p.text_in + p.out) / 4, tier_rank(m.tier), m))
    out.sort(key=lambda t: t[:3])
    return [t[3] for t in out]


def cheapest(providers: Iterable[str], role: str = "main", needs: Iterable[str] = ()) -> Model | None:
    found = candidates(providers, role, needs)
    return found[0] if found else None


def escalate(model_id: str, providers: Iterable[str], needs: Iterable[str] = ()) -> str | None:
    """Bir pog'ona yuqori eng arzon model (sxema/JSON xatosidan keyin). Yuqorisi yo'q — None."""
    info = model_info(model_id)
    rank = tier_rank(info.tier) if info else 1
    if rank + 1 >= 3:
        return None
    nxt = candidates(providers, "main", needs, min_tier=("lite", "standard", "pro")[rank + 1])
    nxt = [m for m in nxt if m.id != model_id]
    return nxt[0].id if nxt else None


def estimate_usd(model_id: str, system: str, messages: list[dict], max_tokens: int) -> float:
    """So'rovning taxminiy narxi (USD), yuborishdan oldin. Narxi noma'lum model — 0 (chegara tekshirilmaydi)."""
    p = pricing.price(model_id)
    if p is None:
        return 0.0
    inp = rough_tokens(system, messages)
    out = min(max_tokens, TYPICAL_OUTPUT)
    return (inp * p.text_in + out * p.out) / 1_000_000


def within_cap(providers: Iterable[str], role: str, needs: Iterable[str], system: str, messages: list[dict],
               max_tokens: int, cap: float) -> Model | None:
    """Chegaraga sig'adigan eng arzon mos model (yo'q bo'lsa None)."""
    for m in candidates(providers, role, needs):
        if estimate_usd(m.id, system, messages, max_tokens) <= cap:
            return m
    return None
