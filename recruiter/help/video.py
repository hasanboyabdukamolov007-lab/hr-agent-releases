"""2.13.0: video yo'riqnoma — slaydlar (har qadam bitta slayd) + ovoz + subtitr, mijozning kompyuterida yig'iladi.

Bu ekranni yozib olish emas: har bir slaydda qadam matni katta harflar bilan, ovoz o'sha qadamni o'qiydi, pastda
subtitr bor. Slayd vaqti — o'sha qadam ovozining uzunligi. Natija: MP4 (H.264 + AAC + mov_text subtitr).
Pillow faqat desktop yig'masida bor (requirements-desktop.txt), shuning uchun kech import qilinadi.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path

from . import center, narrate

log = logging.getLogger(__name__)

W, H = 1280, 720
BG = (238, 241, 245)
PANEL = (255, 255, 255)
SIDE = (22, 33, 58)
SIDE_TEXT = (201, 210, 227)
TEXT = (23, 32, 51)
TEXT_2 = (58, 69, 88)
TEXT_3 = (86, 97, 115)
ACCENT = (31, 87, 195)
ACCENT_2 = (231, 238, 251)
MARK = (63, 182, 232)
LINE = (213, 219, 227)

STATIC_FONTS = Path(__file__).resolve().parent.parent / "web" / "static" / "fonts"
SYSTEM_FONTS = {
    400: [r"C:\Windows\Fonts\segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
          "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"],
    600: [r"C:\Windows\Fonts\seguisb.ttf", r"C:\Windows\Fonts\segoeuib.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
          "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"],
}
# Panel shriftining bo'laklari (har biri o'z harflar oralig'ini qamraydi)
SUBSETS = (
    ("latin", ((0x0000, 0x00FF), (0x0131, 0x0131), (0x0152, 0x0153), (0x02BB, 0x02BC), (0x02C6, 0x02C6),
               (0x02DA, 0x02DA), (0x02DC, 0x02DC), (0x2000, 0x206F), (0x20AC, 0x20AC), (0x2122, 0x2122),
               (0x2212, 0x2212))),
    ("latin-ext", ((0x0100, 0x024F), (0x0259, 0x0259), (0x1E00, 0x1EFF), (0x20A0, 0x20AB), (0x20AD, 0x20CF))),
    ("cyrillic", ((0x0400, 0x045F), (0x0490, 0x0491), (0x04B0, 0x04B1), (0x2116, 0x2116))),
    ("cyrillic-ext", ((0x0460, 0x052F),)),
)
SUBSTITUTE = {"→": "›", "↗": "", "←": "‹"}


class VideoError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- shrift
class Font:
    """Bir yoki bir nechta shrift fayli: harf qaysi faylda bo'lsa, o'shanisi bilan chiziladi."""

    def __init__(self, size: int, weight: int = 400):
        try:
            from PIL import ImageFont
        except ImportError as e:  # pragma: no cover — desktop yig'masida bor
            raise VideoError("no_pillow") from e
        self.parts: list[tuple[object, tuple | None]] = []
        for path in SYSTEM_FONTS[600 if weight >= 600 else 400]:
            if os.path.exists(path):
                try:
                    self.parts = [(ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC), None)]
                    break
                except OSError:
                    continue
        if not self.parts:
            w = 600 if weight >= 600 else 400
            for name, ranges in SUBSETS:
                path = STATIC_FONTS / f"ibm-plex-sans-{name}-{w}-normal.woff2"
                try:
                    self.parts.append((ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC),
                                       ranges))
                except OSError:
                    continue
        if not self.parts:
            raise VideoError("no_font")
        self.size = size

    def _which(self, ch: str):
        if self.parts[0][1] is None:
            return self.parts[0][0]
        cp = ord(ch)
        for font, ranges in self.parts:
            if any(a <= cp <= b for a, b in ranges):
                return font
        return None

    def runs(self, text: str) -> list[tuple[object, str]]:
        out: list[tuple[object, str]] = []
        for ch in text:
            font = self._which(ch)
            if font is None:
                ch = SUBSTITUTE.get(ch, "")
                font = self._which(ch) if ch else None
                if font is None:
                    continue
            if out and out[-1][0] is font:
                out[-1] = (font, out[-1][1] + ch)
            else:
                out.append((font, ch))
        return out

    def width(self, text: str) -> float:
        return sum(f.getlength(t) for f, t in self.runs(text))

    def draw(self, d, xy: tuple[float, float], text: str, fill) -> None:
        x, y = xy
        for f, t in self.runs(text):
            d.text((x, y), t, font=f, fill=fill)
            x += f.getlength(t)

    def wrap(self, text: str, max_w: float) -> list[str]:
        lines: list[str] = []
        for para in text.split("\n"):
            cur = ""
            for word in para.split():
                trial = f"{cur} {word}".strip()
                if self.width(trial) <= max_w or not cur:
                    cur = trial
                else:
                    lines.append(cur)
                    cur = word
            if cur:
                lines.append(cur)
        return lines


def _fit(text: str, max_w: int, max_h: int, sizes: tuple[int, ...], weight: int = 400) -> tuple[Font, list[str]]:
    """Matn sig'adigan eng katta shrift o'lchami."""
    for s in sizes:
        f = Font(s, weight)
        lines = f.wrap(text, max_w)
        if len(lines) * s * 1.3 <= max_h:
            return f, lines
    f = Font(sizes[-1], weight)
    lines = f.wrap(text, max_w)
    keep = max(1, int(max_h // (sizes[-1] * 1.3)))
    if len(lines) > keep:
        lines = lines[:keep]
        lines[-1] = lines[-1].rstrip(" .,") + "…"
    return f, lines


# ---------------------------------------------------------------- slaydlar
def _frame(header: str, index: int, total: int):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 64), fill=SIDE)
    Font(24, 600).draw(d, (40, 17), "HR-Agent", (255, 255, 255))
    Font(22).draw(d, (180, 19), header, SIDE_TEXT)
    d.rectangle((0, 64, W, 70), fill=(36, 49, 79))
    if total:
        d.rectangle((0, 64, int(W * index / total), 70), fill=MARK)
    return img, d


def _intro(g: dict, group: str, n_steps: int, w: dict):
    img, d = _frame(group, 0, n_steps + 1)
    d.rounded_rectangle((60, 120, W - 60, H - 70), radius=18, fill=PANEL, outline=LINE)
    f, lines = _fit(g["title"], W - 220, 170, (60, 54, 48, 42), 600)
    y = 170
    for line in lines:
        f.draw(d, (110, y), line, TEXT)
        y += int(f.size * 1.25)
    f2, lines2 = _fit(g["summary"], W - 220, 170, (34, 30, 28))
    y += 24
    for line in lines2:
        f2.draw(d, (110, y), line, TEXT_2)
        y += int(f2.size * 1.35)
    tag = w["step"].format(n=n_steps).replace(str(n_steps), "").strip(" -") if n_steps else ""
    count = f"{n_steps} × {tag}" if tag else str(n_steps)
    fc = Font(26, 600)
    tw = fc.width(count) + 40
    d.rounded_rectangle((110, H - 150, 110 + tw, H - 106), radius=22, fill=ACCENT_2)
    fc.draw(d, (130, H - 145), count, ACCENT)
    return img


def _step(g: dict, group: str, i: int, n_steps: int, text: str, w: dict):
    img, d = _frame(f'{group} · {g["title"]}', i, n_steps + 1)
    d.rounded_rectangle((60, 110, W - 60, H - 60), radius=18, fill=PANEL, outline=LINE)
    d.ellipse((100, 150, 196, 246), fill=ACCENT)
    fn = Font(46, 600)
    num = str(i)
    fn.draw(d, (148 - fn.width(num) / 2, 170), num, (255, 255, 255))
    Font(24, 600).draw(d, (220, 182), w["step"].format(n=i) + f" / {n_steps}", TEXT_3)
    f, lines = _fit(text, W - 300, H - 330, (46, 42, 38, 34, 30, 26))
    y = 280
    for line in lines:
        f.draw(d, (150, y), line, TEXT)
        y += int(f.size * 1.32)
    return img


def _outro(g: dict, group: str, n_steps: int, text: str, w: dict):
    img, d = _frame(f'{group} · {g["title"]}', n_steps + 1, n_steps + 1)
    d.rounded_rectangle((60, 110, W - 60, H - 60), radius=18, fill=PANEL, outline=LINE)
    f, lines = _fit(text, W - 220, 150, (34, 30, 28, 24))
    y = 150
    for line in lines:
        f.draw(d, (110, y), line, TEXT)
        y += int(f.size * 1.3)
    y += 20
    if g.get("links"):
        Font(26, 600).draw(d, (110, y), w["links"], TEXT_2)
        y += 40
        fl, fu = Font(24, 600), Font(22)
        for link in g["links"][:4]:
            fl.draw(d, (130, y), link["title"], ACCENT)
            fu.draw(d, (130 + fl.width(link["title"]) + 16, y + 2), link["url"], TEXT_3)
            y += 36
    if g.get("price") and y < H - 140:
        price = g["price"] if g["price"].lower().startswith(w["price"].lower()) else f'{w["price"]}: {g["price"]}'
        fp, lines = _fit(price, W - 220, H - 110 - y - 30, (24, 22, 20))
        y += 12
        for line in lines:
            fp.draw(d, (110, y), line, TEXT_2)
            y += int(fp.size * 1.3)
    Font(20).draw(d, (110, H - 100), w["checked"].format(d=g.get("checked", "")), TEXT_3)
    return img


def slides(guide: dict, lang: str, texts: list[str]) -> list:
    """Bo'laklar soniga teng slaydlar: kirish, har qadam, yakun."""
    w = center.words(lang)
    group = next((x["title"] for x in center.groups(lang) if x["id"] == guide["group"]), "")
    n = len(guide["steps"])
    out = [_intro(guide, group, n, w)]
    for i in range(1, n + 1):
        out.append(_step(guide, group, i, n, guide["steps"][i - 1], w))
    out.append(_outro(guide, group, n, texts[-1] if texts else "", w))
    return out


# ---------------------------------------------------------------- yig'ish
def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def srt(parts: list[dict]) -> str:
    out, t = [], 0.0
    for i, p in enumerate(parts, 1):
        end = t + float(p["seconds"])
        out.append(f"{i}\n{_srt_time(t)} --> {_srt_time(max(t, end - narrate.GAP_SEC + 0.1))}\n{p['text']}\n")
        t = end
    return "\n".join(out)


def _render(guide: dict, lang: str, info: dict, audio: Path, out: Path) -> None:
    from ..media import ffmpeg_exe
    import subprocess

    parts = info["segments"]
    imgs = slides(guide, lang, [p["text"] for p in parts])
    if len(imgs) != len(parts):
        raise VideoError("mismatch")
    tmp = Path(tempfile.mkdtemp(prefix="hr-help-"))
    try:
        lines = []
        for i, (img, p) in enumerate(zip(imgs, parts)):
            name = f"s{i:03}.png"
            img.save(tmp / name)
            lines += [f"file '{name}'", f"duration {float(p['seconds']):.3f}"]
        lines.append(f"file 's{len(imgs) - 1:03}.png'")       # concat: oxirgi rasm takrorlanadi
        (tmp / "list.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (tmp / "sub.srt").write_text(srt(parts), encoding="utf-8")
        cmd = [ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
               "-f", "concat", "-safe", "0", "-i", "list.txt", "-i", str(audio), "-i", "sub.srt",
               "-map", "0:v", "-map", "1:a", "-map", "2:s",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "25", "-tune", "stillimage",
               "-c:a", "aac", "-b:a", "96k", "-c:s", "mov_text",
               "-metadata:s:s:0", f"language={ {'uz': 'uzb', 'uz_cyrl': 'uzb', 'ru': 'rus', 'en': 'eng'}[lang] }",
               # -shortest subtitr oqimi bilan ffmpeg'ni qotirib qo'yadi — uzunlikni o'zimiz beramiz
               "-t", f"{sum(float(p['seconds']) for p in parts):.3f}",
               "-movflags", "+faststart", str(tmp / "out.mp4")]
        r = subprocess.run(cmd, cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        if r.returncode != 0 or not (tmp / "out.mp4").exists():
            log.warning("Video yig'ilmadi: %s", r.stderr.decode("utf-8", "replace")[-400:])
            raise VideoError("ffmpeg_failed")
        shutil.move(str(tmp / "out.mp4"), str(out))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def build(settings, db, slug: str, lang: str) -> dict:
    """Ovoz bo'lmasa avval uni yaratadi (narrate.build), keyin videoni yig'adi. Natija: yangilangan ma'lumot."""
    info = await narrate.build(settings, db, slug, lang)
    folder = narrate.folder(settings, lang)
    audio = folder / info["file"]
    out = audio.with_suffix(".mp4")
    lock = narrate._locks.setdefault(f"video/{lang}/{slug}", asyncio.Lock())
    async with lock:
        if info.get("video") and out.exists():
            return info
        guide = center.get(slug, lang)
        if guide is None:
            raise VideoError("not_found")
        await asyncio.to_thread(_render, guide, lang, info, audio, out)
        info["video"] = out.name
        narrate.save_meta(settings, info)
    log.info("Yo'riqnoma videosi tayyor: %s/%s", lang, slug)
    return info
