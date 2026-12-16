"""Workspace sozlamasini yaratish, o'zgartirish (patch), YAML'ga yozish, tarix va orqaga qaytarish."""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

import yaml

from .config import (AppConfig, Company, Criterion, Interview, Requirement, Salary, Sources, TestQuestion,
                     Thresholds, Topic, Vacancy, WorkingHours, load_config)
from .schemas import CompanyD, ConfigPatch, SourcesD, VacancyD

ID_RE = re.compile(r"[^a-z0-9_]+")
TEMPLATE_FAQ = Path(__file__).resolve().parent / "templates" / "_namuna_faq.md"
HEADERS = {
    "company": "# KOMPANIYA SOZLAMALARI — AI-rekruter shu ma'lumotlar asosida gapiradi.\n"
               "# Agent bu yerda YOZILMAGAN faktni nomzodga aytmaydi. Tahrirlash: shu faylda yoki sozlash ustasida.\n",
    "sources": "# NOMZOD MANBALARI — kuzatiladigan Telegram kanal/guruhlari, outreach limitlari, kunlik hisobot.\n",
    "vacancy": "# VAKANSIYA. must_have — majburiy talablar (bajarilmasa rad); criteria — baholash mezonlari\n"
               "# (vazn, 0–5 rubrika); test — amaliy savollar (ideal javob nomzodga ko'rinmaydi).\n",
}


def clean_id(raw: str, fallback: str = "x") -> str:
    from .textutil import to_latin
    s = ID_RE.sub("_", to_latin(raw).replace("'", "")).strip("_")
    return s[:40] or fallback


# ======================================================================= workspace
def create_config(config_dir: Path, name: str) -> Path:
    """Bo'sh kompaniya profili (vakansiyalarsiz) — keyin panelda to'ldiriladi."""
    (config_dir / "vacancies").mkdir(parents=True, exist_ok=True)
    (config_dir / "knowledge").mkdir(parents=True, exist_ok=True)
    _dump(config_dir / "company.yaml", HEADERS["company"], Company(name=name).model_dump(mode="json"))
    _dump(config_dir / "sources.yaml", HEADERS["sources"], Sources().model_dump(mode="json"))
    if TEMPLATE_FAQ.exists():
        shutil.copy(TEMPLATE_FAQ, config_dir / "knowledge" / "_namuna_faq.md")
    return config_dir


def knowledge_docs(config_dir: Path) -> dict[str, str]:
    folder = config_dir / "knowledge"
    if not folder.is_dir():
        return {}
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))
            if not p.name.startswith("_")}


# ======================================================================= patch
def _company(d: CompanyD, base: Company | None) -> Company:
    data = base.model_dump() if base else {}
    data.update(
        name=d.name, about=d.about, address=d.address, contacts=d.contacts, language=d.language,
        agent_role=d.agent_role or "HR bo'limining AI-yordamchisi", greeting=d.greeting, tone=d.tone,
        response_sla=d.response_sla or "1–2 ish kuni", policies=[p for p in d.policies if p.strip()],
        notify_rejected=d.notify_rejected,
        common_must_have=[Requirement(id=clean_id(r.id), text=r.text, ask=r.ask) for r in d.common_must_have],
        common_screening=[Topic(id=clean_id(t.id), ask=t.ask) for t in d.common_screening],
        interview=Interview(**d.interview.model_dump()),
        working_hours=WorkingHours(start=_hhmm(d.working_start, "09:00"), end=_hhmm(d.working_end, "20:00")),
        utc_offset_hours=d.utc_offset_hours, phone_country_code=re.sub(r"\D", "", d.phone_country_code) or "998",
    )
    return Company(**data)


def _vacancy(d: VacancyD) -> Vacancy:
    total = sum(max(c.weight, 0) for c in d.criteria) or 1
    criteria = [Criterion(id=clean_id(c.id, f"c{i}"), title=c.title, rubric=c.rubric,
                          weight=round(max(c.weight, 0.5) * 100 / total, 1)) for i, c in enumerate(d.criteria, 1)]
    return Vacancy(
        slug=clean_id(d.slug, "vakansiya"), title=d.title, status=d.status, playbook=d.playbook,
        aliases=[a for a in d.aliases if a.strip()], location=d.location, schedule=d.schedule,
        salary=Salary(**d.salary.model_dump()), duties=d.duties, conditions=d.conditions, description=d.description,
        must_have=[Requirement(id=clean_id(r.id, f"m{i}"), text=r.text, ask=r.ask) for i, r in enumerate(d.must_have, 1)],
        screening=[Topic(id=clean_id(t.id, f"s{i}"), ask=t.ask) for i, t in enumerate(d.screening, 1)],
        criteria=criteria,
        test=[TestQuestion(id=clean_id(t.id, f"t{i}"), question=t.question, ideal=t.ideal, kind=t.kind)
              for i, t in enumerate(d.test, 1)],
        test_weight=min(max(d.test_weight, 0.0), 0.6) if d.test else 0.0,
        thresholds=Thresholds(shortlist=d.thresholds.shortlist, reserve=min(d.thresholds.reserve, d.thresholds.shortlist)),
    )


def check_vacancy(d: VacancyD, common_ids: set[str]) -> str | None:
    """Bitta vakansiyani tekshiradi; xato bo'lsa tushunarli matn qaytaradi (modelga tuzatish uchun)."""
    try:
        v = _vacancy(d)
    except Exception as e:  # noqa: BLE001
        return str(e)
    if not v.criteria:
        return "kamida bitta baholash mezoni kerak"
    own = [m.id for m in v.must_have] + [t.id for t in v.screening]
    clash = sorted(set(own) & common_ids)
    if clash:
        return f"bu id lar umumiy kompaniya savollari bilan takrorlanmoqda: {clash} — ularni vakansiyadan olib tashla"
    if len(own) != len(set(own)):
        return "must_have va screening id lari takrorlanmoqda"
    return None


def _sources(d: SourcesD, base: Sources) -> Sources:
    data = base.model_dump()
    data.update(monitor_chats=d.monitor_chats, keywords=d.keywords or base.keywords,
                min_match_score=max(0, min(100, d.min_match_score)), auto_outreach=d.auto_outreach,
                daily_outreach_limit=max(0, min(50, d.daily_outreach_limit)),
                daily_report_time=_hhmm(d.daily_report_time, "") if d.daily_report_time else "")
    return Sources(**data)


def _hhmm(v: str, default: str) -> str:
    m = re.match(r"^\s*(\d{1,2})[:.](\d{2})\s*$", v or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return default
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def apply_patch(cfg: AppConfig | None, docs: dict[str, str], patch: ConfigPatch,
                fallback_name: str = "Kompaniya") -> tuple[AppConfig, dict[str, str], list[str]]:
    """Patch'ni joriy sozlamaga qo'llaydi. Natija: (yangi sozlama, bilimlar fayllari, o'zgarishlar ro'yxati).
    Validatsiya xatosi bo'lsa ValueError ko'taradi."""
    changes: list[str] = []
    base_company = cfg.company if cfg else Company(name=fallback_name)
    company = _company(patch.company, base_company) if patch.company else base_company
    if patch.company:
        changes.append("kompaniya sozlamalari")
    vacancies = dict(cfg.vacancies) if cfg else {}
    for slug in patch.vacancies_remove:
        if vacancies.pop(clean_id(slug), None) is not None:
            changes.append(f"o'chirildi: {slug}")
    for d in patch.vacancies_upsert:
        try:
            v = _vacancy(d)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"Vakansiya '{d.slug}': {e}") from e
        if v.slug in vacancies:   # AI patch'ida test filtri yo'q — rahbar sozlagan IQ/shaxsiyat filtri saqlanadi
            v = v.model_copy(update={"ext_filter": vacancies[v.slug].ext_filter})
        changes.append(("yangilandi: " if v.slug in vacancies else "qo'shildi: ") + v.title)
        vacancies[v.slug] = v
    sources = _sources(patch.sources, cfg.sources if cfg else Sources()) if patch.sources else (
        cfg.sources if cfg else Sources())
    if patch.sources:
        changes.append("manbalar va hisobot sozlamalari")
    docs = dict(docs)
    for name in patch.knowledge_remove:
        if docs.pop(clean_id(name), None) is not None:
            changes.append(f"bilimlar bazasidan o'chirildi: {name}")
    for k in patch.knowledge_upsert:
        if k.text.strip():
            docs[clean_id(k.name, "faq")] = k.text.strip() + "\n"
            changes.append(f"bilimlar bazasi: {k.name}")
    knowledge = "\n\n".join(f"### {n}\n{t.strip()}" for n, t in docs.items())
    new = AppConfig(company=company, vacancies=vacancies, sources=sources, knowledge=knowledge,
                    knowledge_files=[f"{n}.md" for n in docs])
    for v in new.vacancies.values():
        ids = [m.id for m in new.must_haves(v)] + [t.id for t in new.topics(v)]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{v.slug}: umumiy va vakansiya savollari id lari takrorlanmoqda: "
                             f"{sorted({i for i in ids if ids.count(i) > 1})}")
    return new, docs, changes


# ======================================================================= yozish
def _dump(path: Path, header: str, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110, default_flow_style=False)
    path.write_text(header + "\n" + body, encoding="utf-8")


def backup(config_dir: Path, history_dir: Path, label: str = "") -> Path | None:
    if not config_dir.exists():
        return None
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = history_dir / (stamp + (f"_{clean_id(label)}" if label else ""))
    n = 1
    while dest.exists():  # bir soniyada ikki saqlash (panel) — nom to'qnashmasin
        n += 1
        dest = history_dir / (stamp + (f"_{clean_id(label)}" if label else "") + f"_{n}")
    shutil.copytree(config_dir, dest)
    snaps = sorted(history_dir.iterdir())
    for old in snaps[:-30]:  # oxirgi 30 ta nusxa saqlanadi
        shutil.rmtree(old, ignore_errors=True)
    return dest


def write_config(config_dir: Path, history_dir: Path, cfg: AppConfig, docs: dict[str, str], label: str = "") -> Path | None:
    snap = backup(config_dir, history_dir, label)
    _dump(config_dir / "company.yaml", HEADERS["company"], cfg.company.model_dump(mode="json"))
    _dump(config_dir / "sources.yaml", HEADERS["sources"], cfg.sources.model_dump(mode="json"))
    vdir = config_dir / "vacancies"
    vdir.mkdir(parents=True, exist_ok=True)
    keep = set()
    for v in cfg.vacancies.values():
        _dump(vdir / f"{v.slug}.yaml", HEADERS["vacancy"], v.model_dump(mode="json"))
        keep.add(f"{v.slug}.yaml")
    for p in vdir.glob("*.yaml"):
        if p.name not in keep:
            p.unlink()
    kdir = config_dir / "knowledge"
    kdir.mkdir(parents=True, exist_ok=True)
    for p in kdir.glob("*.md"):
        if not p.name.startswith("_") and p.stem not in docs:
            p.unlink()
    for name, text in docs.items():
        (kdir / f"{name}.md").write_text(text, encoding="utf-8")
    load_config(config_dir, allow_empty=True)  # yozilganini qayta o'qib tekshiramiz
    return snap


def list_history(history_dir: Path) -> list[str]:
    return sorted((p.name for p in history_dir.iterdir() if p.is_dir()), reverse=True) if history_dir.is_dir() else []


def rollback(config_dir: Path, history_dir: Path, name: str) -> None:
    src = history_dir / name
    if not src.is_dir() or src.parent != history_dir:
        raise ValueError("Bunday nusxa topilmadi")
    load_config(src, allow_empty=True)  # buzilgan nusxaga qaytmaslik uchun
    backup(config_dir, history_dir, "qaytarishdan_oldin")
    shutil.rmtree(config_dir)
    shutil.copytree(src, config_dir)


# ======================================================================= ko'rinish
def describe(cfg: AppConfig, patch: ConfigPatch, changes: list[str]) -> str:
    """Rahbarga ko'rsatiladigan taklif: nima tayyorlandi/o'zgaradi, savollar, taxminlar."""
    lines = [patch.summary.strip(), ""]
    if changes:
        lines.append("O'zgarishlar: " + "; ".join(changes))
    if patch.company:
        c = cfg.company
        lines.append(f"\n🏢 {c.name} — {c.about[:160]}")
        if c.policies:
            lines.append("Ish tartibi:\n" + "\n".join(f"  • {p}" for p in c.policies))
        lines.append(f"Rad etilganlarga xabar: {'ha' if c.notify_rejected else 'yo`q'} · "
                     f"Nomzodga yozish vaqti: {c.working_hours.start}–{c.working_hours.end}")
    for d in patch.vacancies_upsert:
        v = cfg.vacancies.get(clean_id(d.slug))
        if not v:
            continue
        lines.append(f"\n📌 {v.title} ({v.slug}) — {v.salary.text()}; {v.schedule or 'grafik ko`rsatilmagan'}")
        lines.append("  Majburiy: " + ("; ".join(m.text for m in cfg.must_haves(v)) or "—"))
        lines.append("  Mezonlar: " + " · ".join(f"{c.title} {c.weight:g}" for c in v.criteria))
        lines.append(f"  Test ({len(v.test)} ta, ulushi {v.test_weight:.0%}): " +
                     " | ".join(t.question for t in v.test))
        lines.append(f"  Saralash ≥ {v.thresholds.shortlist:g}, zaxira ≥ {v.thresholds.reserve:g}"
                     + (f" · metodika: {v.playbook}" if v.playbook else ""))
    if patch.open_questions:
        lines.append("\n❓ Aniqlashtirish kerak:\n" + "\n".join(f"  {i}. {q}" for i, q in enumerate(patch.open_questions, 1)))
    if patch.assumptions:
        lines.append("\nℹ️ Taxminlar:\n" + "\n".join(f"  • {a}" for a in patch.assumptions))
    return "\n".join(lines).strip()


def to_yaml_preview(cfg: AppConfig) -> dict[str, str]:
    out = {"company.yaml": yaml.safe_dump(cfg.company.model_dump(mode="json"), allow_unicode=True, sort_keys=False)}
    for v in cfg.vacancies.values():
        out[f"vacancies/{v.slug}.yaml"] = yaml.safe_dump(v.model_dump(mode="json"), allow_unicode=True, sort_keys=False)
    return out


def config_json(cfg: AppConfig | None, docs: dict[str, str]) -> str:
    """Joriy sozlama — sozlash ustasiga kontekst sifatida."""
    if cfg is None:
        return "Yo'q — yangi kompaniya."
    import json
    data = {"company": cfg.company.model_dump(mode="json"), "sources": cfg.sources.model_dump(mode="json"),
            "vacancies": [v.model_dump(mode="json") for v in cfg.vacancies.values()],
            "knowledge": docs}
    return json.dumps(data, ensure_ascii=False, indent=1)
