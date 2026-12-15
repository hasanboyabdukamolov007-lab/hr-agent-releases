"""Sozlash ustasi: rahbarning erkin ko'rsatmasi (+ vakansiya fayllari) → professional sozlama.

Rekruting agentligidagi "intake meeting" kabi: rahbar kompaniya, vakansiyalar va ish tartibini o'z so'zlari
bilan aytadi; ustoz-rekruter (AI + skillar) talablar, baholash shkalasi, testlar va ish tartibi
qoidalarini tuzadi, yetishmayotgan muhim narsalarni so'raydi. Natija saqlanishidan oldin ko'rsatiladi.

Ikki bosqich (tuzilmali javob grammatikasi chegarasi tufayli va tezlik uchun):
  1) reja: kompaniya / ish tartibi / FAQ / manbalar + qaysi vakansiyalarni yozish kerak;
  2) har bir vakansiya alohida, parallel, to'liq yoziladi va tekshiriladi.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass, field
from pathlib import Path

from . import configio, prompts
from .config import AppConfig
from .llm import LLM, LLMError
from .media import IMAGE_MIME, _docx_text
from .playbooks import Skill
from .schemas import ConfigPatch, IntakePlan, VacancyBrief, VacancyD

log = logging.getLogger("recruiter.intake")
MAX_FILE = 10 * 1024 * 1024
MAX_VACANCIES = 8


@dataclass
class Proposal:
    patch: ConfigPatch
    config: AppConfig                 # patch qo'llangan (hali saqlanmagan) sozlama
    docs: dict[str, str]              # bilimlar bazasi fayllari
    changes: list[str]
    text: str                         # rahbarga ko'rsatiladigan tavsif
    files: list[str] = field(default_factory=list)


def _file_blocks(files: list[tuple[str, Path]]) -> list[dict]:
    blocks: list[dict] = []
    for name, path in files:
        ext = path.suffix.lower()
        if not path.exists() or path.stat().st_size > MAX_FILE:
            blocks.append({"type": "text", "text": f"[Fayl o'qilmadi: {name}]"})
            continue
        if ext == ".pdf":
            blocks.append({"type": "document", "title": name, "source": {
                "type": "base64", "media_type": "application/pdf",
                "data": base64.b64encode(path.read_bytes()).decode()}})
        elif ext in IMAGE_MIME:
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": IMAGE_MIME[ext],
                                                       "data": base64.b64encode(path.read_bytes()).decode()}})
        elif ext == ".docx":
            blocks.append({"type": "text", "text": f"# Fayl: {name}\n{_docx_text(path)[:40000]}"})
        elif ext in (".txt", ".md", ".csv", ".yaml", ".yml", ".json"):
            blocks.append({"type": "text",
                           "text": f"# Fayl: {name}\n{path.read_text(encoding='utf-8', errors='ignore')[:40000]}"})
        else:
            blocks.append({"type": "text", "text": f"[Bu turdagi fayl qo'llab-quvvatlanmaydi: {name}]"})
    return blocks


class Intake:
    def __init__(self, llm: LLM, skills: dict[str, Skill]):
        self.llm = llm
        self.skills = skills
        self.system = prompts.intake_system(skills)

    def _context(self, instruction: str, current: AppConfig | None, docs: dict[str, str],
                 files: list[tuple[str, Path]], company_name: str) -> list[dict]:
        content = _file_blocks(files)
        content.append({"type": "text", "text":
                        f"# Joriy sozlama\n{configio.config_json(current, docs)}\n\n"
                        + (f"# Kompaniya nomi\n{company_name}\n\n" if company_name and current is None else "")
                        + "# Rahbar ko'rsatmasi\n"
                        + (instruction.strip() or "(Ko'rsatma yo'q — yuklangan fayllar asosida sozla.)")})
        return content

    async def _vacancy(self, context: list[dict], plan: IntakePlan, b: VacancyBrief, current: AppConfig | None,
                       common_ids: set[str]) -> VacancyD:
        cur = current.vacancies.get(b.slug) if current else None
        task = (f"# 2-BOSQICH: bitta vakansiyani TO'LIQ yoz\nslug: {b.slug}\namal: {b.action}\nreja: {b.brief}\n"
                + (f"Joriy holati (o'zgarmagan maydonlarni aynan saqla):\n{cur.model_dump_json()}\n" if cur else "")
                + f"Umumiy (kompaniya) savollari id lari — vakansiyada TAKRORLAMA: {', '.join(sorted(common_ids)) or '—'}")
        messages = [{"role": "user", "content": [*context, {"type": "text", "text": task}]}]
        d = await self.llm.parse_long(system=self.system, messages=messages, schema=VacancyD, purpose="setup")
        err = configio.check_vacancy(d, common_ids)
        if err:  # bir marta tuzatish
            log.warning("Vakansiya %s tekshiruvdan o'tmadi: %s", b.slug, err)
            messages += [{"role": "assistant", "content": d.model_dump_json()},
                         {"role": "user", "content": f"Xato: {err}. Tuzatib, vakansiyani to'liq qayta yoz."}]
            d = await self.llm.parse_long(system=self.system, messages=messages, schema=VacancyD, purpose="setup")
            err = configio.check_vacancy(d, common_ids)
            if err:
                raise LLMError(f"'{b.slug}' vakansiyasini tuzib bo'lmadi: {err}")
        return d

    async def propose(self, instruction: str, current: AppConfig | None, docs: dict[str, str],
                      files: list[tuple[str, Path]] | None = None, company_name: str = "") -> Proposal:
        files = files or []
        context = self._context(instruction, current, docs, files, company_name)
        plan_msg = [{"role": "user", "content": [*context, {"type": "text", "text":
                     "# 1-BOSQICH: reja\nKompaniya darajasidagi o'zgarishlarni va yozilishi kerak bo'lgan vakansiyalar "
                     "ro'yxatini qaytar (vakansiyalarning o'zi keyingi bosqichda alohida yoziladi)."}]}]
        plan = await self.llm.parse_long(system=self.system, messages=plan_msg, schema=IntakePlan, purpose="setup")

        company_obj = plan.company
        base_company = current.company if current else None
        if company_obj is not None:
            common_ids = {r.id for r in company_obj.common_must_have} | {t.id for t in company_obj.common_screening}
        elif base_company is not None:
            common_ids = {r.id for r in base_company.common_must_have} | {t.id for t in base_company.common_screening}
        else:
            common_ids = set()
        common_ids = {configio.clean_id(i) for i in common_ids}

        briefs = plan.vacancies[:MAX_VACANCIES]
        vacs = await asyncio.gather(*(self._vacancy(context, plan, b, current, common_ids) for b in briefs))
        patch = ConfigPatch(summary=plan.summary, company=plan.company, sources=plan.sources,
                            vacancies_upsert=list(vacs), vacancies_remove=plan.vacancies_remove,
                            knowledge_upsert=plan.knowledge_upsert, knowledge_remove=plan.knowledge_remove,
                            open_questions=plan.open_questions, assumptions=plan.assumptions)
        try:
            cfg, new_docs, changes = configio.apply_patch(current, docs, patch, company_name or "Kompaniya")
        except ValueError as err:
            raise LLMError(f"Sozlamani tuzib bo'lmadi: {err}") from err
        if not cfg.vacancies and not patch.open_questions:
            patch.open_questions.append("Qaysi lavozimlarga xodim kerak? Har biri uchun maosh, grafik va asosiy talablarni yozing.")
        if len(plan.vacancies) > MAX_VACANCIES:
            patch.assumptions.append(f"Bir martada {MAX_VACANCIES} tadan ko'p vakansiya yozilmaydi — qolganlarini alohida yuboring.")
        return Proposal(patch=patch, config=cfg, docs=new_docs, changes=changes,
                        text=configio.describe(cfg, patch, changes), files=[n for n, _ in files])
