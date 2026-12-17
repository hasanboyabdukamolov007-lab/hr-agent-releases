"""2.13.0: barcha yo'riqnomalar bitta joyda — panelning o'z matnlari + kanallar, telefon va konnektorlar qo'llanmalari.

Har bir yo'riqnoma bir xil ko'rinishda:
    {slug, group, icon, route, title, summary, steps[], links[{title,url}], price, note, checked}
Tashqi qo'llanmalarning qadamlari, narxlari va havolalari o'z modulida (bitta manba) — bu yerda faqat yig'iladi.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from . import content as C

LANGS = ("uz", "uz_cyrl", "ru", "en")

_KEEP_WORDS = (
    "Create API key", "API development tools", "App api_id", "App api_hash", "Google AI Studio", "AI Studio",
    "Model Context Protocol", "Cloudflare Tunnel", "Google", "OpenAI", "Anthropic", "DeepSeek", "Mistral AI",
    "Mistral", "xAI", "Groq", "OpenRouter", "Gemini", "Telegram", "Windows", "Excel", "Notion", "HubSpot",
    "ElevenLabs", "Twilio", "Telnyx", "Zadarma", "WhatsApp", "Instagram", "Facebook", "Messenger", "YouTube",
    "HR-Agent", "API", "AI", "SIM", "MCP", "CRM", "SKILL.md", "ID", "Hash", "base URL", "Direct",
    "recruiter/billing/vendor_keys.txt", "Merchant ID", "Payme", "Click", "HRA1",
)
_KEEP_RE = re.compile(
    r"(https?://\S+|%\w+%|\\[\w.-]+|\b[\w-]+(?:\.[\w-]+)+\b|\b\w+_\w+\b|\bdata\b|/v\d+\b|\$[\d.,]+|"
    + "|".join(re.escape(w) for w in sorted(_KEEP_WORDS, key=len, reverse=True)) + r")")


def cyr(text: str) -> str:
    """O'zbek lotinidan kirillga — havolalar, papka yo'llari, nomlar va tugma nomlari o'zgarmaydi."""
    from ..textutil import to_cyrillic
    return "".join(p if i % 2 else to_cyrillic(p) for i, p in enumerate(_KEEP_RE.split(text)))


def _base(lang: str) -> tuple[str, callable]:
    if lang == "uz_cyrl":
        return "uz", cyr
    return (lang if lang in ("uz", "ru", "en") else "uz"), (lambda s: s)


def _link(x, base: str, conv) -> dict:
    if isinstance(x, str):
        host = urlparse(x).netloc.removeprefix("www.")
        return {"title": host or x, "url": x}
    title = x.get("title", "")
    if isinstance(title, dict):
        title = conv(title[base])
    return {"title": title or urlparse(x["url"]).netloc, "url": x["url"]}


def _own(slug: str, g: dict, base: str, conv) -> dict:
    return {
        "slug": slug, "group": g["group"], "icon": g["icon"], "route": g["route"],
        "title": conv(g["title"][base]), "summary": conv(g["summary"][base]),
        "steps": [conv(s) for s in g["steps"][base]],
        "links": [_link(x, base, conv) for x in g.get("links", [])],
        "price": conv(g["price"][base]) if g.get("price") else "",
        "note": conv(g["note"][base]) if g.get("note") else "",
        "checked": C.CHECKED,
    }


def _meta(slug: str, base: str, conv, **rest) -> dict:
    m = C.META[slug]
    out = {"slug": slug, "group": m["group"], "icon": m["icon"], "route": m["route"],
           "title": conv(m["title"][base]), "summary": conv(m["summary"][base]),
           "steps": [], "links": [], "price": "", "note": "", "checked": C.CHECKED}
    out.update(rest)
    return out


def _all(lang: str) -> list[dict]:
    from ..channels import guides as channel_guides
    from ..connectors import catalog as connector_catalog
    from ..phone import guides as phone_guides

    base, conv = _base(lang)
    out = [_own(slug, g, base, conv) for slug, g in C.OWN.items() if g["group"] == "ai"]

    # Aloqa kanallari: Telegram akkaunt (2.x) + 2.11.0 kanallari + ochiq manzil
    out.append(_own("telegram-account", C.OWN["telegram-account"], base, conv))
    ch = channel_guides.localized(lang)
    for slug, g in ch["channels"].items():
        if slug in C.META:
            out.append(_meta(slug, base, conv, steps=g["steps"], links=[_link(u, base, conv) for u in g["links"]],
                             price=g["price"], note=g["note"], checked=g["checked"]))
    t = ch["tunnel"]
    out.append(_meta("tunnel", base, conv, steps=t["steps"], links=[_link(u, base, conv) for u in t["links"]],
                     price=t["price"], note=t["note"], checked=t["checked"]))

    # Telefon va ovoz (2.12.0)
    ph = phone_guides.localized(lang)
    plans = ", ".join(f'{p["plan"]} {p["price"]}' for p in ph["plans"])
    out.append(_meta("elevenlabs", base, conv, steps=ph["key"]["steps"], links=ph["key"]["links"],
                     price=f'{ph["key"]["price"]} ({plans})', checked=ph["checked"]))
    for o in ph["options"]:
        slug = f'phone-{o["id"]}'
        if slug in C.META:
            out.append(_meta(slug, base, conv, steps=o["steps"], links=o["links"], price=o["price"],
                             note=o["best"], checked=ph["checked"]))
    out.append(_meta("phone-webhook", base, conv, steps=ph["webhook"], checked=ph["checked"]))
    out.append(_meta("phone-legal", base, conv, steps=ph["legal"], checked=ph["checked"]))

    # «Ustoz» (3.0.0), rollar, skillar, plaginlar
    for slug in ("ustoz", "roles", "skills", "video-skill", "plugins"):
        out.append(_own(slug, C.OWN[slug], base, conv))

    # Konnektorlar: umumiy yo'riqnoma + har bir tayyor shablon
    out.append(_own("connectors", C.OWN["connectors"], base, conv))
    for t in connector_catalog.localized(lang):
        name = t["name"] or conv(C.CONNECTOR_CUSTOM[base])
        out.append({"slug": f'cn-{t["slug"]}', "group": "connectors", "icon": C.CONNECTOR_META["icon"],
                    "route": C.CONNECTOR_META["route"], "title": name,
                    "summary": conv(C.CONNECTOR_SUMMARY[base]), "steps": t["steps"],
                    "links": [_link(u, base, conv) for u in t["links"]], "price": t["price"], "note": t["note"],
                    "checked": t["checked"]})

    out.append(_own("contacts", C.OWN["contacts"], base, conv))
    out.append(_own("backup", C.OWN["backup"], base, conv))
    out.append(_own("tariffs", C.OWN["tariffs"], base, conv))
    return out


def groups(lang: str) -> list[dict]:
    base, conv = _base(lang)
    return [{"id": g, "title": conv(C.GROUP_TITLES[g][base])} for g in C.GROUPS]


def list_guides(lang: str) -> list[dict]:
    """Ro'yxat uchun qisqa ko'rinish (qadamlarsiz)."""
    return [{k: g[k] for k in ("slug", "group", "icon", "route", "title", "summary")} | {"steps": len(g["steps"])}
            for g in _all(lang)]


def get(slug: str, lang: str) -> dict | None:
    for g in _all(lang):
        if g["slug"] == slug:
            return g
    return None


def slugs() -> list[str]:
    return [g["slug"] for g in _all("uz")]


def words(lang: str) -> dict:
    base, conv = _base(lang)
    return {k: conv(v[base]) for k, v in C.WORDS.items()}
