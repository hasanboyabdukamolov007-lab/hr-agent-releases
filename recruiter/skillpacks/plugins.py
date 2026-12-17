"""2.9.0: plaginlar — rollar va skillarni bitta `.hrplugin` faylida ulashish.

Fayl — zip arxiv:
    plugin.yaml            nomi, versiyasi, tavsifi, muallifi, skillar qaysi rollarga ulanadi
    roles/<slug>.yaml      rol paketlari (2.8.0 formati)
    skills/<slug>/...      skillar (ichida SKILL.md; template.yaml bo'lsa — shablon rejimi)

Import ikki bosqichda: avval «sinab ko'rish» (hech narsa yozilmaydi, nima qo'shilishi ko'rsatiladi), keyin
rahbar tasdiqlaydi. Import qilingan rollar O'CHIQ, skillar TASDIQLANMAGAN holda tushadi — rahbar ko'rib
chiqmaguncha mijozlarga javob bermaydi. Mavjud rol yoki skill ustidan yozilmaydi: nomi band bo'lsa yangi nom
beriladi. HR roli plagin orqali kelmaydi.
"""
from __future__ import annotations

import io
import re
import stat
import zipfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from ..roles import HR_SLUG, SLUG_RE, Role, RoleError, parse_role, to_yaml
from . import MAX_UNPACKED_BYTES, MAX_ZIP_BYTES, SkillError, _safe_name, unpack_zip, zip_folder

if TYPE_CHECKING:
    from ..roles import RoleBook
    from . import SkillBook

EXT = ".hrplugin"
MAX_PLUGIN_ROLES = 30
MAX_PLUGIN_SKILLS = 50
MAX_PLUGIN_FILES = 1000


class PluginError(ValueError):
    pass


class PluginSkill(BaseModel):
    model_config = ConfigDict(extra="ignore")
    slug: str
    roles: list[str] = []


class PluginMeta(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    app: str = ""                       # qaysi HR-Agent versiyasida yaratilgan
    roles: list[str] = []
    skills: list[PluginSkill] = []

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        v = str(v or "").strip()
        if not v or len(v) > 80:
            raise ValueError("name 1–80 belgi bo'lsin")
        return v

    @field_validator("description", "author", "version", "app", mode="before")
    @classmethod
    def _short(cls, v):
        return str(v or "").strip()[:500]

    @field_validator("skills", mode="before")
    @classmethod
    def _skills(cls, v):
        return [{"slug": x} if isinstance(x, str) else x for x in (v or [])]


@dataclass
class Plugin:
    meta: PluginMeta
    roles: list[Role]
    skills: dict[str, dict[str, bytes]]          # slug → {yo'l: baytlar}
    warnings: list[str] = field(default_factory=list)


def _zip_of(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, blob in files.items():
            zf.writestr(name, blob)
    return buf.getvalue()


def read_plugin(data: bytes) -> Plugin:
    """Arxivni tekshiradi va o'qiydi. Hech narsa yozmaydi."""
    if len(data) > MAX_ZIP_BYTES:
        raise PluginError(f"Fayl juda katta (ko'pi bilan {MAX_ZIP_BYTES // (1024 * 1024)} MB)")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise PluginError("Fayl plagin arxivi emas yoki buzilgan") from e
    files: dict[str, bytes] = {}
    total = 0
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > MAX_PLUGIN_FILES:
        raise PluginError("Plaginda fayllar juda ko'p")
    for info in infos:
        if (info.external_attr >> 16) & 0o170000 == stat.S_IFLNK:
            raise PluginError(f"Plaginda simvolik havola bor: {info.filename}")
        p = _safe_name(info.filename)
        if p is None:
            if "__MACOSX" in info.filename:
                continue
            raise PluginError(f"Plaginda xavfli yo'l: {info.filename}")
        total += info.file_size
        if total > MAX_UNPACKED_BYTES:
            raise PluginError("Plagin ochilganda juda katta bo'ladi")
        with zf.open(info) as f:
            blob = f.read(info.file_size + 1)
        if len(blob) > info.file_size:
            raise PluginError(f"Plagindagi fayl hajmi noto'g'ri: {info.filename}")
        files[p.as_posix()] = blob
    # bitta papka ichiga o'ralgan bo'lsa — ochamiz
    if "plugin.yaml" not in files:
        tops = {k.split("/", 1)[0] for k in files}
        if len(tops) == 1:
            top = tops.pop() + "/"
            files = {k[len(top):]: v for k, v in files.items() if k.startswith(top)}
    if "plugin.yaml" not in files:
        raise PluginError("plugin.yaml topilmadi")
    try:
        raw = yaml.safe_load(files["plugin.yaml"].decode("utf-8", errors="replace"))
        if not isinstance(raw, dict):
            raise PluginError("plugin.yaml lug'at (kalit: qiymat) bo'lishi kerak")
        meta = PluginMeta(**raw)
    except yaml.YAMLError as e:
        raise PluginError(f"plugin.yaml o'qilmadi: {e}") from e
    except ValidationError as e:
        first = e.errors()[0]
        raise PluginError(f"plugin.yaml: {'.'.join(map(str, first.get('loc', ())))}: {first.get('msg')}") from e

    warnings: list[str] = []
    roles: list[Role] = []
    for name in sorted(k for k in files if re.fullmatch(r"roles/[^/]+\.ya?ml", k)):
        try:
            r = parse_role(files[name].decode("utf-8", errors="replace"))
        except RoleError as e:
            raise PluginError(f"{name}: {e}") from e
        if r.hr or r.slug == HR_SLUG:
            warnings.append("hr_skipped")
            continue
        roles.append(r)
    if len(roles) > MAX_PLUGIN_ROLES:
        raise PluginError(f"Plaginda rollar juda ko'p (ko'pi bilan {MAX_PLUGIN_ROLES})")

    skills: dict[str, dict[str, bytes]] = {}
    for name, blob in files.items():
        m = re.fullmatch(r"skills/([^/]+)/(.+)", name)
        if m:
            skills.setdefault(m.group(1), {})[m.group(2)] = blob
    for slug in list(skills):
        if not SLUG_RE.match(slug) or "SKILL.md" not in skills[slug]:
            raise PluginError(f"skills/{slug}: SKILL.md yo'q yoki papka nomi noto'g'ri")
    if len(skills) > MAX_PLUGIN_SKILLS:
        raise PluginError(f"Plaginda skillar juda ko'p (ko'pi bilan {MAX_PLUGIN_SKILLS})")
    if not roles and not skills:
        raise PluginError("Plaginda rol ham, skill ham yo'q")
    return Plugin(meta=meta, roles=roles, skills=skills, warnings=warnings)


def import_plugin(data: bytes, rolebook: "RoleBook", skillbook: "SkillBook", *, dry_run: bool = True) -> dict:
    """Natija: {"plugin": {...}, "roles": [{slug, title, as, renamed}], "skills": [...], "warnings": [...]}.

    dry_run=True — faqat tekshiradi. False — yozadi (rollar o'chiq, skillar tasdiqlanmagan).
    """
    pl = read_plugin(data)
    have_roles = set(rolebook.all())
    taken_roles: set[str] = set()
    role_map: dict[str, str] = {}
    out_roles = []
    for r in pl.roles:
        new = r.slug
        if new in have_roles or new in taken_roles:
            base = rolebook.unique_slug(r.slug)
            new, i = base, 2
            while new in taken_roles:
                new, i = f"{base}-{i}", i + 1
        taken_roles.add(new)
        role_map[r.slug] = new
        out_roles.append({"slug": r.slug, "as": new, "title": r.title("uz"), "renamed": new != r.slug})

    have_skills = set(skillbook.all())
    known_roles = have_roles | set(role_map.values())
    wiring = {s.slug: s.roles for s in pl.meta.skills}
    checked: dict[str, object] = {}
    out_skills = []
    taken_sk: set[str] = set()
    for slug, files in sorted(pl.skills.items()):
        try:
            up = unpack_zip(_zip_of(files))
        except SkillError as e:
            raise PluginError(f"skills/{slug}: {e}") from e
        checked[slug] = up
        new = slug
        if new in have_skills or new in taken_sk:
            base = skillbook.unique_slug(slug)
            new, i = base, 2
            while new in taken_sk:
                new, i = f"{base}-{i}", i + 1
        taken_sk.add(new)
        roles = ["*"] if "*" in wiring.get(slug, []) else \
            [role_map.get(x, x) for x in wiring.get(slug, []) if role_map.get(x, x) in known_roles]
        out_skills.append({"slug": slug, "as": new, "renamed": new != slug, "roles": roles,
                           "template": any(k in up.files for k in ("template.yaml", "template.yml")),
                           "scripts": up.renamed, "skipped": up.skipped})

    if not dry_run:
        for r in pl.roles:
            data_ = r.model_dump()
            data_["slug"] = role_map[r.slug]
            rolebook.save(Role(**data_), enable=False)
        for item in out_skills:
            sk = skillbook.install(checked[item["slug"]], source="plugin", slug=item["as"])  # type: ignore[arg-type]
            if item["roles"]:
                skillbook.set_roles(sk.slug, item["roles"], set(rolebook.all()))

    return {"plugin": pl.meta.model_dump(exclude={"skills", "roles"}), "roles": out_roles, "skills": out_skills,
            "warnings": pl.warnings, "applied": not dry_run}


def export_plugin(meta: dict, role_slugs: list[str], skill_slugs: list[str], rolebook: "RoleBook",
                  skillbook: "SkillBook", *, app_version: str = "") -> bytes:
    roles = rolebook.all()
    skills = skillbook.all()
    picked_roles = [roles[s] for s in dict.fromkeys(role_slugs) if s in roles and not roles[s].hr]
    picked_skills = [skills[s] for s in dict.fromkeys(skill_slugs) if s in skills]
    if not picked_roles and not picked_skills:
        raise PluginError("Plagin uchun kamida bitta rol yoki skill tanlang")
    role_set = {r.slug for r in picked_roles}
    pm = PluginMeta(name=meta.get("name") or "Plagin", version=meta.get("version") or "1.0.0",
                    description=meta.get("description") or "", author=meta.get("author") or "", app=app_version,
                    roles=sorted(role_set),
                    skills=[{"slug": s.slug, "roles": [r for r in s.roles if r == "*" or r in role_set]}
                            for s in picked_skills])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("plugin.yaml", yaml.safe_dump(pm.model_dump(), allow_unicode=True, sort_keys=False))
        for r in picked_roles:
            zf.writestr(f"roles/{r.slug}.yaml", to_yaml(r))
        for s in picked_skills:
            with zipfile.ZipFile(io.BytesIO(zip_folder(s.path))) as inner:
                for info in inner.infolist():
                    zf.writestr(f"skills/{s.slug}/{info.filename}", inner.read(info))
    return buf.getvalue()
