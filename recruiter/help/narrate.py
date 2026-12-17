"""2.13.0: yo'riqnomani ovozga aylantirish — mijozning o'z kaliti bilan, bir marta yaratiladi va keshda saqlanadi.

Ovoz manbai:
  * ElevenLabs — Qo'ng'iroqlar sahifasida kalit va ovoz tanlangan bo'lsa (o'zbek tilini yaxshi biladi);
  * aks holda Gemini TTS (AI kaliti bilan; xarajat panelning «AI xarajati» jadvaliga yoziladi).
Fayl: <ishchi papka>/help/<til>/<slug>-<hash>.ogg + .json (bo'laklar va ularning davomiyligi — video uchun).
Matn o'zgarsa, hash o'zgaradi va yangi fayl yaratiladi; eskisi o'chiriladi.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path

from . import center

log = logging.getLogger(__name__)

GAP_SEC = 0.5                     # bo'laklar orasidagi sukunat
CHARS_PER_SEC = 14.0              # o'rtacha nutq tezligi (taxmin uchun)
GEMINI_TOKENS_PER_SEC = 25        # Gemini TTS: 1 soniya audio ≈ 25 token
ELEVEN_LANG = {"uz": "uz", "uz_cyrl": "uz", "ru": "ru", "en": "en"}
GEMINI_VOICE = "Kore"

_locks: dict[str, asyncio.Lock] = {}


class NarrateError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- matn
_URL = re.compile(r"https?://\S+")
_PATH = re.compile(r"\S*[\\%]\S*")


def _speakable(text: str, lang: str) -> str:
    w = center.words(lang)
    text = _URL.sub("", text)
    text = _PATH.sub(w["path"], text)
    while f'{w["path"]} {w["path"]}' in text:        # bo'shliqli yo'l ikki bo'lakka bo'linadi
        text = text.replace(f'{w["path"]} {w["path"]}', w["path"])
    text = text.replace("↗", "").replace("→", ", ").replace("«", "").replace("»", "").replace("“", "").replace("”", "")
    text = re.sub(r"\s+([,.:;])", r"\1", text)
    text = re.sub(r"(,\s*){2,}", ", ", text)
    return re.sub(r"\s{2,}", " ", text).strip(" ,")


def segments(guide: dict, lang: str) -> list[str]:
    """Ovoz va video uchun bo'laklar: kirish, har bir qadam, yakun."""
    w = center.words(lang)
    out = [_speakable(f'{guide["title"]}. {guide["summary"]}', lang)]
    for i, step in enumerate(guide["steps"], 1):
        out.append(_speakable(f'{w["step"].format(n=i)}. {step}', lang))
    out.append(_speakable(guide.get("note") or w["done"], lang))
    return [s for s in out if s]


# ---------------------------------------------------------------- manba
def engine(settings, db) -> dict:
    """Qaysi ovoz ishlatiladi: {"engine": "eleven"|"gemini"|"", "voice": ...}. Kalit bo'lmasa engine bo'sh."""
    try:
        from ..phone.book import PhoneBook
        book = PhoneBook(db, settings.workspace_dir)
        cfg = book.settings()
        if cfg.get("voice_id") and book.api_key():
            return {"engine": "eleven", "voice": str(cfg["voice_id"])}
    except Exception:  # noqa: BLE001 — telefon sozlanmagan
        pass
    key = getattr(settings, "gemini_api_key", "") or ""
    if not key:
        refresh = getattr(settings, "refresh_gemini_key", None)
        key = refresh() if callable(refresh) else ""
    return {"engine": "gemini", "voice": GEMINI_VOICE} if key else {"engine": "", "voice": ""}


def estimate(guide: dict, lang: str, eng: dict) -> dict:
    """Yaratishdan oldin taxminiy hajm va narx (panelda ko'rsatiladi)."""
    segs = segments(guide, lang)
    chars = sum(len(s) for s in segs)
    seconds = chars / CHARS_PER_SEC + GAP_SEC * len(segs)
    usd = None
    if eng.get("engine") == "gemini":
        from ..media import TTS_FALLBACKS
        from ..pricing import price
        p = price(TTS_FALLBACKS[0])
        if p and p.audio_out:
            usd = round(seconds * GEMINI_TOKENS_PER_SEC * p.audio_out / 1_000_000, 4)
    return {"engine": eng.get("engine", ""), "chars": chars, "seconds": round(seconds), "usd": usd,
            "segments": len(segs)}


def _digest(lang: str, slug: str, segs: list[str], eng: dict) -> str:
    raw = json.dumps([lang, slug, segs, eng.get("engine"), eng.get("voice")], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _versions(dirp: Path, slug: str) -> list[Path]:
    """Shu yo'riqnomaning barcha fayllari (`<slug>-<12 belgi>.<kengaytma>`), eng yangisi oxirida."""
    rx = re.compile(rf"^{re.escape(slug)}-[0-9a-f]{{12}}\.(json|ogg|mp4)$")
    if not dirp.is_dir():
        return []
    return sorted((p for p in dirp.iterdir() if rx.match(p.name)), key=lambda p: p.stat().st_mtime)


def folder(settings, lang: str) -> Path:
    if lang not in center.LANGS:
        raise NarrateError("bad_lang")
    return Path(settings.workspace_dir) / "help" / lang


def cached(settings, db, slug: str, lang: str) -> dict | None:
    """Tayyor ovoz bo'lsa — uning ma'lumoti (fayl nomi, davomiyligi), aks holda None."""
    guide = center.get(slug, lang)
    if guide is None:
        return None
    eng = engine(settings, db)
    d = _digest(lang, slug, segments(guide, lang), eng)
    meta = folder(settings, lang) / f"{slug}-{d}.json"
    if not meta.exists() or not meta.with_suffix(".ogg").exists():
        # Ovoz manbai o'zgargan bo'lishi mumkin — oldingi tayyor faylni ham ko'rsatamiz
        old = [p for p in _versions(folder(settings, lang), slug) if p.suffix == ".json"]
        if not old or not old[-1].with_suffix(".ogg").exists():
            return None
        meta = old[-1]
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    info["current"] = meta.stem.endswith(d)       # False — matn yoki ovoz o'zgargan, qayta yaratish mumkin
    if info.get("video") and not (meta.parent / info["video"]).exists():
        info["video"] = ""
    return info


async def _say(settings, db, text: str, lang: str, eng: dict) -> tuple[bytes, int]:
    from .. import media
    if eng["engine"] == "eleven":
        from ..phone.book import PhoneBook
        from ..phone.eleven import ElevenClient, PhoneError
        try:
            pcm = await ElevenClient(PhoneBook(db, settings.workspace_dir).api_key(), timeout=60).tts(
                eng["voice"], text, language=ELEVEN_LANG.get(lang, ""))
        except PhoneError as e:
            raise NarrateError(f"eleven_{e.code}") from e
        if not pcm:
            raise NarrateError("tts_failed")
        return media.polish_pcm(pcm, 24000), 24000
    got = await media.synthesize(settings, text, eng["voice"], db=db)
    if not got:
        raise NarrateError("tts_failed")
    return got


async def build(settings, db, slug: str, lang: str) -> dict:
    """Ovozli yo'riqnomani yaratadi (tayyor bo'lsa — keshdan). Natija: json ma'lumot."""
    from .. import media
    from ..llm_errors import owner_paused

    guide = center.get(slug, lang)
    if guide is None:
        raise NarrateError("not_found")
    eng = engine(settings, db)
    if not eng["engine"]:
        raise NarrateError("no_voice")
    segs = segments(guide, lang)
    d = _digest(lang, slug, segs, eng)
    dirp = folder(settings, lang)
    meta_path = dirp / f"{slug}-{d}.json"
    lock = _locks.setdefault(f"{lang}/{slug}", asyncio.Lock())
    async with lock:
        if meta_path.exists() and meta_path.with_suffix(".ogg").exists():
            return json.loads(meta_path.read_text(encoding="utf-8"))
        if owner_paused(db):
            raise NarrateError("ai_paused")
        if eng["engine"] == "gemini" and media.over_budget(settings, db):
            raise NarrateError("over_budget")
        pcm_all, rate, parts = b"", 24000, []
        for text in segs:
            pcm, r = await _say(settings, db, text, lang, eng)
            if r != rate:   # boshqacha chastota — 24 kHz ga keltiramiz
                pcm = media._ffmpeg(["-f", "s16le", "-ar", str(r), "-ac", "1", "-i", "pipe:0",
                                     "-f", "s16le", "-ar", str(rate), "-ac", "1", "pipe:1"], pcm)
            gap = b"\x00\x00" * int(rate * GAP_SEC)
            pcm_all += pcm + gap
            parts.append({"text": text, "seconds": round(media.pcm_seconds(pcm + gap, rate), 3)})
        ogg = await asyncio.to_thread(media.pcm_to_ogg_opus, pcm_all, rate)
        dirp.mkdir(parents=True, exist_ok=True)
        for old in _versions(dirp, slug):           # eski versiyalar (matn yoki ovoz o'zgargan)
            if old.stem != f"{slug}-{d}":
                old.unlink(missing_ok=True)
        meta_path.with_suffix(".ogg").write_bytes(ogg)
        info = {"slug": slug, "lang": lang, "file": f"{slug}-{d}.ogg", "engine": eng["engine"],
                "chars": sum(len(s) for s in segs), "seconds": round(sum(p["seconds"] for p in parts), 1),
                "segments": parts, "video": ""}
        meta_path.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        log.info("Yo'riqnoma ovozi tayyor: %s/%s (%s, %d belgi, %.0f s)", lang, slug, eng["engine"],
                 info["chars"], info["seconds"])
        return info


def save_meta(settings, info: dict) -> None:
    keep = {k: v for k, v in info.items() if k != "current"}
    path = folder(settings, info["lang"]) / info["file"].replace(".ogg", ".json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
