"""Rekruting skillari (metodika qo'llanmalari): recruiter/skills/<nom>/SKILL.md.

Format — Agent Skills (skill-creator) bilan bir xil: YAML frontmatter (name, description) + markdown.
Kompaniyaga xos skillar workspaces/<kompaniya>/skills/<nom>/SKILL.md da yoziladi va bir xil nomdagi
standart skilldan ustun turadi.

Kim qaysi qismdan foydalanadi (progressive disclosure — promptga faqat keraklisi tushadi):
  sozlash ustasi  — barcha skillarning to'liq matni (vakansiya yaratishda)
  suhbatdosh      — "Suhbat texnikasi", "Suhbatda chuqurlashtirish", "Qizil bayroqlar"
  baholovchi      — "Baholash tamoyillari", "Rubrika langarlari", "Qizil bayroqlar"
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

BUILTIN_DIR = Path(__file__).resolve().parent / "skills"
CORE = "strukturali-intervyu"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    path: Path

    def sections(self, *titles: str) -> str:
        """Faqat ko'rsatilgan "## Sarlavha" bo'limlarini qaytaradi."""
        wanted = {t.lower() for t in titles}
        out, keep = [], False
        for line in self.body.splitlines():
            if line.startswith("## "):
                keep = line[3:].strip().lower() in wanted
            if keep:
                out.append(line)
        return "\n".join(out).strip()


def _parse(path: Path) -> Skill | None:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        return None
    meta = yaml.safe_load(m.group(1)) or {}
    name = str(meta.get("name") or path.parent.name).strip()
    return Skill(name=name, description=str(meta.get("description") or "").strip(), body=m.group(2).strip(), path=path)


def load_skills(extra_dir: Path | None = None) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for base in (BUILTIN_DIR, extra_dir):
        if base and base.is_dir():
            for p in sorted(base.glob("*/SKILL.md")):
                s = _parse(p)
                if s:
                    skills[s.name] = s
    return skills


def catalog(skills: dict[str, Skill]) -> str:
    return "\n".join(f"- {s.name}: {s.description}" for s in skills.values())


def for_interviewer(skills: dict[str, Skill], names: list[str]) -> str:
    parts = []
    core = skills.get(CORE)
    if core:
        parts.append(core.sections("Suhbat texnikasi"))
    for n in dict.fromkeys(names):
        s = skills.get(n)
        if s and n != CORE:
            sec = s.sections("Suhbatda chuqurlashtirish", "Qizil bayroqlar")
            if sec:
                parts.append(f"### {s.name}\n{sec}")
    return "\n\n".join(p for p in parts if p)


def for_evaluator(skills: dict[str, Skill], name: str) -> str:
    parts = []
    core = skills.get(CORE)
    if core:
        parts.append(core.sections("Baholash tamoyillari", "Qizil bayroqlar"))
    s = skills.get(name)
    if s and name != CORE:
        parts.append(f"### {s.name}\n" + s.sections("Rubrika langarlari", "Qizil bayroqlar"))
    return "\n\n".join(p for p in parts if p)


def full_text(skills: dict[str, Skill]) -> str:
    return "\n\n".join(f"<skill name=\"{s.name}\">\n{s.body}\n</skill>" for s in skills.values())
