"""Sozlama paketi (YAML): rahbar ko'rsatmalarini panelda bir bosishda sozlama taklifi sifatida yuklash.

Paket AI'siz, aynan yozilganidek qo'llanadi va darhol saqlanmaydi: Vakansiyalar sahifasida taklif bo'lib
chiqadi, rahbar ko'rib «Tasdiqlash»ni bosadi (yoki bekor qiladi). Saqlashdan oldingi holat tarixda qoladi.

Format (hamma bo'limlar ixtiyoriy, faqat hr_agent_pack: 1 majburiy):

    hr_agent_pack: 1
    summary: Paket nima haqida (rahbarga ko'rinadi)
    company:
      policies_add: [...]          # ish tartibi qoidalariga qo'shiladi (borlari saqlanadi)
      screening: {order: filters_first, form_enabled: true, tests_enabled: true, ...}
      interview: {place: ..., slots: ...}
    vacancies:                     # slug bo'yicha: bor vakansiya — berilgan maydonlar yangilanadi,
      - slug: sotuvchi             #   yo'q bo'lsa — yangi vakansiya (to'liq: title, criteria ...)
        description: ...
    all_vacancies:
      ext_filter: {min_iq: 100}    # barcha vakansiyalarga (IQ / shaxsiyat filtri)
    knowledge:                     # bilimlar bazasi fayllari (nomzod savollariga javob uchun)
      faq: "..."
    open_questions: [...]          # rahbar aniqlashtirishi kerak bo'lgan savollar
    assumptions: [...]
"""
from __future__ import annotations

from typing import Any

import yaml

from . import configio
from .config import AppConfig, Company, ExtFilter, Interview, Screening, Sources, Vacancy
from .intake import Proposal
from .schemas import ConfigPatch

FORMAT = 1
MAX_BYTES = 512 * 1024
EXTS = (".yaml", ".yml")
COMPANY_KEYS = {"policies_add", "screening", "interview"}
TOP_KEYS = {"hr_agent_pack", "summary", "company", "vacancies", "all_vacancies", "knowledge",
            "open_questions", "assumptions"}
MERGE_KEYS = ("salary", "thresholds", "ext_filter")   # bor vakansiyada lug'at maydonlari qo'shib yangilanadi


def parse(text: str) -> dict:
    """YAML matn → paket lug'ati. Xato bo'lsa — tushunarli ValueError."""
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Paket fayli juda katta (512 KB gacha)")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"Paket fayli o'qilmadi (YAML xato): {e}") from e
    if not isinstance(data, dict) or data.get("hr_agent_pack") != FORMAT:
        raise ValueError("Bu HR-Agent sozlama paketi emas (faylda «hr_agent_pack: 1» qatori bo'lishi kerak)")
    extra = sorted(set(data) - TOP_KEYS)
    if extra:
        raise ValueError(f"Paketda noma'lum bo'limlar: {', '.join(extra)}")
    comp = data.get("company") or {}
    if not isinstance(comp, dict) or set(comp) - COMPANY_KEYS:
        raise ValueError("company bo'limida faqat policies_add, screening, interview bo'lishi mumkin")
    if not isinstance(data.get("vacancies") or [], list):
        raise ValueError("vacancies ro'yxat bo'lishi kerak")
    if not isinstance(data.get("knowledge") or {}, dict):
        raise ValueError("knowledge «nom: matn» ko'rinishida bo'lishi kerak")
    return data


def _strs(items: Any) -> list[str]:
    return [str(x).strip() for x in (items or []) if str(x).strip()]


def _company(base: Company, comp: dict, changes: list[str]) -> Company:
    data = base.model_dump()
    added = [p for p in _strs(comp.get("policies_add")) if p not in data["policies"]]
    if added:
        data["policies"] = [*data["policies"], *added]
        changes.append(f"ish tartibiga {len(added)} ta qoida qo'shildi")
    scr = dict(comp.get("screening") or {})
    if scr:
        scr.pop("form_file", None)        # anketa fayli faqat Sozlamalarda yuklanadi
        data["screening"] = Screening(**{**data["screening"], **scr}).model_dump()
        changes.append("saralash tartibi: " + ", ".join(sorted(scr)))
    itv = dict(comp.get("interview") or {})
    if itv:
        data["interview"] = Interview(**{**data["interview"], **itv}).model_dump()
        changes.append("suhbat (intervyu) ma'lumotlari")
    return Company(**data)


def _vacancy(raw: Any, vacancies: dict[str, Vacancy], changes: list[str]) -> Vacancy:
    if not isinstance(raw, dict) or not str(raw.get("slug") or "").strip():
        raise ValueError("Har bir vakansiyada slug bo'lishi kerak")
    slug = configio.clean_id(str(raw["slug"]), "vakansiya")
    old = vacancies.get(slug)
    try:
        if old is None:
            v = Vacancy(**{**raw, "slug": slug})
        else:
            data = old.model_dump(mode="json")
            for key, val in raw.items():
                if key in MERGE_KEYS and isinstance(val, dict):
                    data[key] = {**data[key], **val}
                else:
                    data[key] = val
            data["slug"] = slug
            v = Vacancy(**data)
    except Exception as e:  # noqa: BLE001 — pydantic xatosi vakansiya nomi bilan
        raise ValueError(f"Vakansiya '{slug}': {e}") from e
    if not v.criteria:
        raise ValueError(f"Vakansiya '{slug}': kamida bitta baholash mezoni kerak")
    changes.append(("yangilandi: " if old else "qo'shildi: ") + v.title)
    return v


def build(cfg: AppConfig | None, docs: dict[str, str], pack: dict, fallback_name: str = "Kompaniya") -> Proposal:
    """Paketni joriy (yoki tasdiq kutayotgan) sozlamaga qo'llaydi → saqlanmagan taklif."""
    changes: list[str] = []
    company = cfg.company if cfg else Company(name=fallback_name)
    if pack.get("company"):
        company = _company(company, pack["company"], changes)
    vacancies = dict(cfg.vacancies) if cfg else {}
    touched: list[str] = []
    for raw in pack.get("vacancies") or []:
        v = _vacancy(raw, vacancies, changes)
        vacancies[v.slug] = v
        touched.append(v.slug)
    flt = (pack.get("all_vacancies") or {}).get("ext_filter")
    if flt:
        if not isinstance(flt, dict):
            raise ValueError("all_vacancies.ext_filter lug'at bo'lishi kerak (masalan min_iq: 100)")
        for slug, v in list(vacancies.items()):
            merged = ExtFilter(**{**v.ext_filter.model_dump(), **flt})
            vacancies[slug] = v.model_copy(update={"ext_filter": merged})
        changes.append("barcha vakansiyalar uchun test filtri: "
                       + ", ".join(f"{k}={val}" for k, val in flt.items()))
    docs = dict(docs)
    for name, text in (pack.get("knowledge") or {}).items():
        if str(text or "").strip():
            key = configio.clean_id(str(name), "faq")
            docs[key] = str(text).strip() + "\n"
            changes.append(f"bilimlar bazasi: {key}")
    knowledge = "\n\n".join(f"### {n}\n{t.strip()}" for n, t in docs.items())
    new = AppConfig(company=company, vacancies=vacancies, sources=cfg.sources if cfg else Sources(),
                    knowledge=knowledge, knowledge_files=[f"{n}.md" for n in docs])
    for v in new.vacancies.values():
        ids = [m.id for m in new.must_haves(v)] + [t.id for t in new.topics(v)]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{v.slug}: umumiy va vakansiya savollari id lari takrorlanmoqda: "
                             f"{sorted({i for i in ids if ids.count(i) > 1})}")
    if not changes:
        raise ValueError("Paketda o'zgarish yo'q")
    patch = ConfigPatch(summary=str(pack.get("summary") or "Sozlama paketi").strip(), company=None, sources=None,
                        vacancies_upsert=[], vacancies_remove=[], knowledge_upsert=[], knowledge_remove=[],
                        open_questions=_strs(pack.get("open_questions")), assumptions=_strs(pack.get("assumptions")))
    return Proposal(patch=patch, config=new, docs=docs, changes=changes, text=describe(new, patch, changes, touched))


def describe(cfg: AppConfig, patch: ConfigPatch, changes: list[str], touched: list[str]) -> str:
    """Rahbarga (Telegram/panel) ko'rsatiladigan qisqa tavsif."""
    lines = [patch.summary, "", "O'zgarishlar: " + "; ".join(changes)]
    s = cfg.company.screening
    lines.append(f"Saralash tartibi: {'avval birlamchi savollar, keyin testlar, keyin anketa' if s.order == 'filters_first' else 'avval anketa, keyin testlar, keyin birlamchi savollar'}")
    for slug in touched:
        v = cfg.vacancies[slug]
        lines.append(f"\n📌 {v.title} ({v.slug}) — {v.salary.text()}; {v.schedule or 'grafik ko`rsatilmagan'}")
        lines.append("  Majburiy: " + ("; ".join(m.text for m in cfg.must_haves(v)) or "—"))
        f = v.ext_filter
        if f.min_iq or f.personality:
            lines.append(f"  Test filtri: IQ ≥ {f.min_iq or '—'}; turlar: {', '.join(f.personality) or 'shart yo`q'}")
    if patch.open_questions:
        lines.append("\n❓ Aniqlashtirish kerak:\n" + "\n".join(f"  {i}. {q}" for i, q in enumerate(patch.open_questions, 1)))
    if patch.assumptions:
        lines.append("\nℹ️ Taxminlar:\n" + "\n".join(f"  • {a}" for a in patch.assumptions))
    return "\n".join(lines).strip()
