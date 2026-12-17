"""2.9.0: maket faylini tekshirish (AI'siz): o'lcham, piksel, DPI, rang rejimi, shaffoflik.

Ikki xil maqsad:
- bosma: eni×bo'yi mm (+ obrez/bleed mm) va minimal DPI (odatda 300; katta format bannerlar uchun 72–150);
- ekran/ijtimoiy tarmoq: eni×bo'yi px (masalan, 1080×1350).

Natijadagi har bir muammo kod + parametrlar bilan qaytadi — panel uni foydalanuvchi tilida ko'rsatadi.
Darajalar: ok | warn | fail.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

MAX_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 300_000_000              # ~ 17320×17320; undan kattasi — "zip-bomba" himoyasi
RATIO_TOL = 0.01                      # 1% gacha nisbat farqi — mos
FORMATS = {"PNG", "JPEG", "WEBP", "TIFF", "GIF", "BMP"}


class ImageCheckError(ValueError):
    pass


@dataclass
class Target:
    width_mm: float = 0
    height_mm: float = 0
    bleed_mm: float = 0
    min_dpi: int = 300
    width_px: int = 0
    height_px: int = 0

    @property
    def print_mode(self) -> bool:
        return self.width_mm > 0 and self.height_mm > 0

    @property
    def screen_mode(self) -> bool:
        return self.width_px > 0 and self.height_px > 0


def _ratio_diff(a: float, b: float) -> float:
    return abs(a - b) / b if b else 1.0


def check_image(data: bytes, target: Target) -> dict:
    if len(data) > MAX_BYTES:
        raise ImageCheckError("too_big")
    if not (target.print_mode or target.screen_mode):
        raise ImageCheckError("no_target")
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()                         # buzilgan faylni aniqlash
        img = Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise ImageCheckError("not_image") from e
    except Image.DecompressionBombError as e:
        raise ImageCheckError("too_many_pixels") from e
    fmt = (img.format or "").upper()
    if fmt not in FORMATS:
        raise ImageCheckError("not_image")
    w, h = img.size
    mode = img.mode
    alpha = mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in img.info)
    dpi_meta = None
    if img.info.get("dpi"):
        try:
            dpi_meta = round(float(img.info["dpi"][0]))
        except (TypeError, ValueError, IndexError):
            dpi_meta = None
    issues: list[dict] = []
    out: dict = {"format": fmt, "width_px": w, "height_px": h, "mode": mode, "alpha": alpha,
                 "dpi_meta": dpi_meta, "issues": issues}

    if target.print_mode:
        tw = target.width_mm + 2 * target.bleed_mm
        th = target.height_mm + 2 * target.bleed_mm
        out["target_mm"] = [round(tw, 2), round(th, 2)]
        straight = _ratio_diff(w / h, tw / th)
        rotated = _ratio_diff(w / h, th / tw)
        if straight > RATIO_TOL:
            if rotated <= RATIO_TOL:
                issues.append({"code": "rotated", "level": "warn", "params": {}})
                tw, th = th, tw
            else:
                issues.append({"code": "ratio", "level": "fail",
                               "params": {"file": f"{w}×{h}", "need": f"{tw:g}×{th:g}",
                                          "diff": round(straight * 100, 1)}})
        dpi_x = w / (tw / 25.4)
        dpi_y = h / (th / 25.4)
        eff = round(min(dpi_x, dpi_y))
        out["effective_dpi"] = eff
        need_w = round(tw / 25.4 * target.min_dpi)
        need_h = round(th / 25.4 * target.min_dpi)
        out["need_px"] = [need_w, need_h]
        if eff < target.min_dpi:
            level = "fail" if eff < target.min_dpi * 2 / 3 else "warn"
            issues.append({"code": "dpi_low", "level": level,
                           "params": {"dpi": eff, "min": target.min_dpi, "need": f"{need_w}×{need_h}"}})
        if dpi_meta is not None and dpi_meta < target.min_dpi and eff >= target.min_dpi:
            issues.append({"code": "dpi_meta", "level": "warn", "params": {"dpi": dpi_meta, "min": target.min_dpi}})
        if mode not in ("CMYK",):
            issues.append({"code": "not_cmyk", "level": "warn", "params": {"mode": mode}})
        if alpha:
            issues.append({"code": "alpha_print", "level": "warn", "params": {}})
        if fmt in ("GIF", "WEBP"):
            issues.append({"code": "format_print", "level": "warn", "params": {"format": fmt}})
    else:
        tw, th = target.width_px, target.height_px
        out["target_px"] = [tw, th]
        if _ratio_diff(w / h, tw / th) > RATIO_TOL:
            issues.append({"code": "ratio", "level": "fail",
                           "params": {"file": f"{w}×{h}", "need": f"{tw}×{th}",
                                      "diff": round(_ratio_diff(w / h, tw / th) * 100, 1)}})
        if w < tw or h < th:
            issues.append({"code": "px_small", "level": "fail", "params": {"file": f"{w}×{h}", "need": f"{tw}×{th}"}})
        elif w > tw * 2 or h > th * 2:
            issues.append({"code": "px_big", "level": "warn", "params": {"file": f"{w}×{h}", "need": f"{tw}×{th}"}})
        if mode == "CMYK":
            issues.append({"code": "cmyk_screen", "level": "warn", "params": {}})
    levels = {i["level"] for i in issues}
    out["level"] = "fail" if "fail" in levels else "warn" if "warn" in levels else "ok"
    return out
