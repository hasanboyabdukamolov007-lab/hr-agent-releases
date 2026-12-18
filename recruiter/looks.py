"""3.5.0: agentning 3D ko'rinishi (model, uslub, ranglar, yuz, bezaklar, harakat).

Panel (static/avatar3d.js) shu ro'yxatlar bo'yicha 3D sahnani quradi. Bu yerda faqat
tekshiruv: noma'lum qiymatlar standartga almashtiriladi, sonlar 0..100 oralig'ida,
ranglar «#rrggbb». Odamga o'xshash avatar yo'q — hammasi AI-agent personajlari.
"""
from __future__ import annotations

import re

MODELS = ("yadro", "robot", "kapsula", "kristall", "jele", "mushuk", "gologramma", "sayyora", "custom")
STYLES = ("yaltiroq", "mat", "metall", "shisha", "multfilm", "neon", "loy")
EYES = ("doira", "oval", "yoy", "piksel", "visor", "bitta")
MOUTHS = ("ekv", "chiziq", "tabassum", "yoq")
EXTRAS = ("antenna", "quloqchin", "halo", "shlyapa", "kozoynak", "toj")
BACKGROUNDS = ("shaffof", "gradient", "tor", "yulduzlar")
SLIDERS = {"size": 60, "round": 60, "shine": 65, "motion": 55, "speed": 50, "eye": 55}
COLORS = {"body": "#5b8cff", "accent": "#ff7ab6", "glow": "#7df9ff"}
MAX_EXTRAS = 3
MAX_MODEL_BYTES = 25 * 1024 * 1024

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def defaults() -> dict:
    return {"model": "yadro", "style": "yaltiroq", "eyes": "doira", "mouth": "ekv", "extras": [],
            "bg": "gradient", **COLORS, **SLIDERS, "custom_v": 0}


def _pick(v, allowed: tuple[str, ...], dflt: str) -> str:
    v = str(v or "").strip().lower()
    return v if v in allowed else dflt


def clean(look: dict | None) -> dict:
    """Paneldan kelgan ko'rinishni tozalaydi. Bo'sh/yaroqsiz bo'lsa — {} (panel agent rangidan o'zi tuzadi)."""
    if not isinstance(look, dict) or not look:
        return {}
    d = defaults()
    out = {
        "model": _pick(look.get("model"), MODELS, d["model"]),
        "style": _pick(look.get("style"), STYLES, d["style"]),
        "eyes": _pick(look.get("eyes"), EYES, d["eyes"]),
        "mouth": _pick(look.get("mouth"), MOUTHS, d["mouth"]),
        "bg": _pick(look.get("bg"), BACKGROUNDS, d["bg"]),
    }
    extras: list[str] = []
    for x in look.get("extras") or []:
        x = str(x or "").strip().lower()
        if x in EXTRAS and x not in extras:
            extras.append(x)
    out["extras"] = extras[:MAX_EXTRAS]
    for k, dflt in COLORS.items():
        v = str(look.get(k) or "").strip()
        out[k] = v.lower() if _HEX.match(v) else dflt
    for k, dflt in SLIDERS.items():
        try:
            n = int(round(float(look.get(k, dflt))))
        except (TypeError, ValueError):
            n = dflt
        out[k] = max(0, min(100, n))
    try:
        out["custom_v"] = max(0, min(10**9, int(look.get("custom_v") or 0)))
    except (TypeError, ValueError):
        out["custom_v"] = 0
    return out


def catalog() -> dict:
    """Panelga ro'yxatlar (nomlari i18n.js da)."""
    return {"models": list(MODELS), "styles": list(STYLES), "eyes": list(EYES), "mouths": list(MOUTHS),
            "extras": list(EXTRAS), "backgrounds": list(BACKGROUNDS), "sliders": dict(SLIDERS),
            "max_extras": MAX_EXTRAS, "max_model_mb": MAX_MODEL_BYTES // (1024 * 1024)}


def check_glb(data: bytes) -> str | None:
    """GLB (glTF 2.0 ikkilik) faylini tekshiradi. Xato kodi yoki None."""
    if len(data) > MAX_MODEL_BYTES:
        return "too_big"
    if len(data) < 20 or data[:4] != b"glTF":
        return "bad_glb"
    version = int.from_bytes(data[4:8], "little")
    length = int.from_bytes(data[8:12], "little")
    if version != 2 or length != len(data):
        return "bad_glb"
    chunk_len = int.from_bytes(data[12:16], "little")
    if data[16:20] != b"JSON" or chunk_len <= 0 or 20 + chunk_len > len(data):
        return "bad_glb"
    return None
