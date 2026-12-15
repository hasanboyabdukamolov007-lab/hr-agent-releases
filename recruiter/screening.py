"""Nomzod bilan ishlash tartibi (2.4.0): API tejash, anketa, onlayn testlar, eslatma qo'ng'iroq.

Sozlamalar company.yaml → screening (panel: Sozlamalar → Saralash tartibi).
- Dastlabki saralash faqat matnda: ovozli javob va qo'ng'iroq faqat kerak bo'lganda (API tejash).
- Anketa fayli config/forms/ da saqlanadi (repoga emas) va nomzodga Telegram orqali yuboriladi.
  To'ldirilgan anketa AI'ga yuborilmaydi — faqat nomzod kartochkasida saqlanadi (HR o'qiydi).
- Onlayn testlar (Mensa IQ, 16Personalities): natija — skrinshot yoki havola; vakansiya filtri bo'yicha tekshiriladi.
- Mos nomzod uzoq javob bermasa — bitta eslatma qo'ng'iroq (jonli qo'ng'iroqlar yoqilgan bo'lsa).
- Rad etilganlar: xabari o'qilmaydi (o'qildi belgisi ham qo'yilmaydi), AI javob bermaydi, fayllari ochilmaydi.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from .db import parse_iso

if TYPE_CHECKING:
    from .config import AppConfig, Vacancy
    from .core import Recruiter

log = logging.getLogger("recruiter.screening")

FORMS_DIR = "forms"
FORM_EXTS = (".doc", ".docx", ".pdf", ".rtf", ".odt", ".txt", ".xls", ".xlsx", ".jpg", ".jpeg", ".png")
MAX_FORM_BYTES = 10 * 1024 * 1024
UNSUITABLE_STAGES = ("rejected", "not_candidate")
EARLY_STAGES = ("lead", "new", "screening", "testing")          # matn bilan saralash bosqichlari
SCREENED_STAGES = ("testing", "shortlisted", "reserve", "interview", "hired")   # matnli saralashdan o'tgan
REMINDER_STAGE_CHOICES = ("screening", "testing", "shortlisted", "reserve", "interview")
PHASE_TURN_LIMIT = 3     # anketa/test bosqichida shuncha xabardan keyin ham kelmasa — keyingi qadamga o'tiladi


# ------------------------------------------------------------------ anketa fayli
def forms_dir(config_dir: Path) -> Path:
    return config_dir / FORMS_DIR


def form_path(cfg: "AppConfig", config_dir: Path) -> Path | None:
    """Yuklangan anketa fayli (yo'q yoki o'chirilgan bo'lsa — None)."""
    name = (cfg.company.screening.form_file or "").strip()
    if not name:
        return None
    p = forms_dir(config_dir) / Path(name).name
    return p if p.is_file() else None


def safe_name(name: str) -> str:
    base = Path((name or "").replace("\\", "/")).name.strip()
    base = re.sub(r"[^\w.\- ()]+", "_", base, flags=re.UNICODE).strip(" .")
    return base[:120] or "anketa"


def save_form(config_dir: Path, name: str, data: bytes) -> str:
    """Anketa faylini saqlaydi (eskisini almashtiradi) → fayl nomi. Xato — ValueError(kod)."""
    fname = safe_name(name)
    if Path(fname).suffix.lower() not in FORM_EXTS:
        raise ValueError("form_type")
    if not data:
        raise ValueError("form_empty")
    if len(data) > MAX_FORM_BYTES:
        raise ValueError("form_too_big")
    d = forms_dir(config_dir)
    d.mkdir(parents=True, exist_ok=True)
    for old in d.iterdir():
        if old.is_file():
            old.unlink()
    (d / fname).write_bytes(data)
    return fname


def delete_form(config_dir: Path) -> None:
    d = forms_dir(config_dir)
    if d.is_dir():
        for old in d.iterdir():
            if old.is_file():
                old.unlink()


# ------------------------------------------------------------------ qoidalar
def ignored(cfg: "AppConfig", cand: dict) -> bool:
    """Mos bo'lmagan (rad etilgan) nomzod: xabari o'qilmaydi va AI javob bermaydi."""
    return bool(cfg.company.screening.ignore_unsuitable) and cand.get("stage") in UNSUITABLE_STAGES


def voice_allowed(cfg: "AppConfig", cand: dict) -> bool:
    """Ovozli javob (TTS): matnli saralash bosqichida yo'q — faqat saralashdan keyin."""
    return not (cfg.company.screening.text_first and cand.get("stage") in EARLY_STAGES)


def call_allowed(cfg: "AppConfig", cand: dict) -> bool:
    """Nomzodning kiruvchi qo'ng'irog'ini agent ko'taradimi."""
    mode = cfg.company.screening.incoming_calls
    if mode == "all":
        return True
    if mode == "never":
        return False
    return cand.get("stage") in SCREENED_STAGES


async def after_ignored_call(rec: "Recruiter", cand: dict) -> bool:
    """Ko'tarilmagan qo'ng'iroqdan keyin bir marta qisqa matn (AI'siz, API sarflanmaydi)."""
    text = (rec.cfg.company.screening.call_text or "").strip()
    prog = dict(cand.get("progress") or {})
    if not text or prog.get("call_text_sent") or cand.get("opted_out") or ignored(rec.cfg, cand):
        return False
    prog["call_text_sent"] = True
    rec.db.update_candidate(cand["id"], progress=prog)
    try:
        await rec.deliver(cand, text)
    except Exception:  # noqa: BLE001
        log.exception("Qo'ng'iroqdan keyingi xabar yuborilmadi #%s", cand["id"])
        return False
    return True


# ------------------------------------------------------------------ onlayn test natijalari
_IQ_RE = re.compile(r"(?<!\d)(\d{2,3})(?!\d)")
_TYPE_RE = re.compile(r"\b([IE][SN][TF][JP])(?:[-–]?([AT]))?\b", re.IGNORECASE)


def parse_iq(text: str) -> int | None:
    for m in _IQ_RE.finditer(text or ""):
        n = int(m.group(1))
        if 50 <= n <= 200:
            return n
    return None


def parse_type(text: str) -> str | None:
    m = _TYPE_RE.search(text or "")
    return m.group(1).upper() if m else None


def type_matches(ptype: str, patterns: list[str]) -> bool:
    """"ENTJ" — aniq tur; "xNTx" — x istalgan harf; "E" yoki "NT" — shu harflar bor bo'lsa."""
    ptype = ptype.upper()
    for raw in patterns:
        p = re.sub(r"[^A-Za-z*]", "", raw or "").upper()
        if not p:
            continue
        if len(p) == 4:
            if all(a in ("X", "*") or a == b for a, b in zip(p, ptype)):
                return True
        elif all(ch in ptype for ch in p if ch not in ("X", "*")):
            return True
    return False


def ext_results(cand: dict) -> dict[str, str]:
    return dict((cand.get("progress") or {}).get("ext_results") or {})


def find_result(cfg: "AppConfig", results: dict[str, str], kind: str) -> str | None:
    """kind: "iq" yoki "personality" — mos test natijasi (id yoki nomi bo'yicha)."""
    keys = ("iq", "mensa") if kind == "iq" else ("16p", "personal", "16person")
    titles = {t.id: t.title.lower() for t in cfg.company.screening.tests}
    for tid, val in results.items():
        name = f"{tid} {titles.get(tid, '')}".lower()
        if any(k in name for k in keys):
            return val
    return None


def filter_check(cfg: "AppConfig", v: "Vacancy", cand: dict) -> tuple[list[str], list[str]]:
    """Vakansiya filtri → (bajarilmagan shartlar, aniqlanmagan shartlar)."""
    f = v.ext_filter
    res = ext_results(cand)
    fails, unknown = [], []
    if f.min_iq:
        raw = find_result(cfg, res, "iq")
        iq = parse_iq(raw or "")
        if iq is None:
            unknown.append(f"IQ natijasi (kamida {f.min_iq})")
        elif iq < f.min_iq:
            fails.append(f"IQ {iq} < {f.min_iq}")
    pats = [p for p in f.personality if p.strip()]
    if pats:
        raw = find_result(cfg, res, "personality")
        ptype = parse_type(raw or "")
        if ptype is None:
            unknown.append("16Personalities turi (" + ", ".join(pats) + ")")
        elif not type_matches(ptype, pats):
            fails.append(f"Shaxsiyat turi {ptype} mos emas (kerak: {', '.join(pats)})")
    return fails, unknown


def filter_text(v: "Vacancy") -> str:
    f = v.ext_filter
    parts = []
    if f.min_iq:
        parts.append(f"Mensa IQ kamida {f.min_iq}")
    pats = [p for p in f.personality if p.strip()]
    if pats:
        parts.append("16Personalities turi: " + ", ".join(pats))
    if f.note.strip():
        parts.append(f.note.strip())
    return "; ".join(parts)


# ------------------------------------------------------------------ eslatma qo'ng'iroq
def reminder_candidates(rec: "Recruiter", now: datetime | None = None) -> list[dict]:
    """Mos nomzod bizning oxirgi xabarimizga reminder_after_hours dan beri javob bermagan — bir marta qo'ng'iroq."""
    s = rec.cfg.company.screening
    if not s.reminder_call:
        return []
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=s.reminder_after_hours)
    stages = [x for x in s.reminder_stages if x in REMINDER_STAGE_CHOICES]
    if not stages:
        return []
    busy = {r.get("candidate_id") for r in rec.db.list_scheduled_calls(upcoming_only=True)}
    owners = {str(x) for x in (rec.settings.tg_owner_ids or [])}
    out = []
    for c in rec.db.list_candidates(channel="telegram", stages=stages, limit=2000, order="updated"):
        if c["ai_paused"] or c["opted_out"] or c["id"] in busy or str(c.get("external_id")) in owners:
            continue
        last = rec.db.last_message(c["id"])
        if not last or last["role"] not in ("agent", "hr"):
            continue
        at = parse_iso(last["created_at"])
        if at is None or at > cutoff:
            continue
        if (c.get("progress") or {}).get("reminder_call_for") == last["id"]:
            continue                                   # shu xabar uchun allaqachon qo'ng'iroq qilingan
        out.append({**c, "_last_msg": last})
    return out


def reminder_purpose(rec: "Recruiter", cand: dict) -> str:
    hours = rec.cfg.company.screening.reminder_after_hours
    last = (cand.get("_last_msg") or {}).get("text", "")
    return (f"Eslatma qo'ng'iroq: nomzod {hours:g} soatdan beri Telegramdagi xabarimizga javob bermadi. Qisqa va "
            "muloyim gaplash: ahvolini so'ra, yozishmani davom ettirishni iltimos qil va nima kutilayotganini eslat "
            f"(oxirgi xabarimiz: \"{last[:300]}\"). Qo'ng'iroqni cho'zma — 1–2 daqiqa.")


async def reminder_calls(rec: "Recruiter", now: datetime | None = None) -> int:
    """Eslatma qo'ng'iroqlarini navbatga qo'yadi (callsched bajaradi). → qo'yilganlar soni."""
    from . import callsched
    n = 0
    for c in reminder_candidates(rec, now):
        last = c.pop("_last_msg")
        prog = dict(c.get("progress") or {})
        prog["reminder_call_for"] = last["id"]           # oldin yozamiz: xato bo'lsa ham qayta-qayta urinmaslik
        rec.db.update_candidate(c["id"], progress=prog)
        try:
            callsched.schedule(rec, target="candidate", when="hozir", candidate_id=c["id"],
                               purpose=reminder_purpose(rec, {**c, "_last_msg": last}), created_by="eslatma")
        except ValueError as e:
            log.info("Eslatma qo'ng'iroq qo'yilmadi #%s: %s", c["id"], e)
            continue
        rec.db.log(c["id"], "reminder_call", f"{rec.cfg.company.screening.reminder_after_hours:g} soat javob yo'q")
        n += 1
    return n
