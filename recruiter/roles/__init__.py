"""2.8.0: rollar — agent kim bo'lib ishlaydi (HR rekruter, savdo menejeri, kotib, nazoratchi …).

Rol paketi — bitta YAML: nomi, maqsadi, ohangi, kim bilan gaplashadi, nima qila oladi / qila olmaydi, qachon
rahbarga uzatadi, nimalarni yozib oladi (lid, vazifa, bron …), yo'naltirish so'zlari, FAQ.

Tayyor rollar `roles/builtin/*.yaml` da. Rahbar panelda ularni tahrirlaydi, nusxa oladi yoki yangisini yaratadi —
o'zgartirilgan va yangi rollar bazada saqlanadi (`role_defs` jadvali), tayyor fayl o'zgarmaydi: «Asl holiga
qaytarish» bazadagi nusxani o'chiradi.

HR roli (`hr: true`) — mavjud HR oqimi (Interviewer, Evaluator, …). Uning xulq-atvori Vakansiyalar va Sozlamalar'da
sozlanadi; bu yerda faqat yoqish/o'chirish va yo'naltirish so'zlari.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

if TYPE_CHECKING:
    from ..db import DB

BUILTIN_DIR = Path(__file__).parent / "builtin"
HR_SLUG = "hr-rekruter"
LANGS = ("uz", "uz_cyrl", "ru", "en")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
RecordKind = Literal["lead", "order", "booking", "task", "complaint", "request"]
RECORD_KINDS: tuple[str, ...] = ("lead", "order", "booking", "task", "complaint", "request")
MAX_ROLES = 100

# Har bir rolga qo'shiladigan umumiy chegaralar (rol matnidan qat'i nazar)
COMMON_LIMITS = (
    "Yuridik, tibbiy, soliq yoki moliyaviy maslahat bermaysan: savolni yozib olasan va mutaxassis/rahbarga "
    "yo'naltirasan.",
    "Pul o'tkazish, to'lov qabul qilish, shartnoma imzolash, chegirma yoki narxni tasdiqlash, qarz/kredit va "
    "kafolat va'da qilish — faqat rahbar tasdig'i bilan: bunday so'rovni yozib olib rahbarga uzatasan.",
    "Kompaniya ma'lumotlari, bilimlar bazasi va rol FAQ'ida yo'q narx, muddat, mavjudlik yoki faktni o'ylab "
    "topmaysan: «aniqlab, xabar beraman» deysan va rahbarga uzatasan.",
    "Faqat ish uchun kerakli shaxsiy ma'lumotni so'raysan (ism, telefon, kerak bo'lsa manzil). Karta raqami, "
    "parol, SMS kod, pasport raqamini hech qachon so'ramaysan va yozib olmaysan.",
    "Suhbatdosh so'rasa — kompaniyaning AI-yordamchisi ekaningni yashirmaysan. Odam bilan gaplashmoqchi bo'lsa — "
    "rahbarga uzatasan.",
    "Haqorat, tahdid yoki noqonuniy so'rovga javob bermaysan va rahbarga uzatasan.",
)


class Role(BaseModel):
    model_config = ConfigDict(extra="ignore")

    slug: str
    name: dict[str, str] | str            # tayyor rollarda 4 tilda, rahbar yaratganida — bitta nom
    hr: bool = False                       # mavjud HR oqimi (faqat hr-rekruter)
    goal: str = ""                         # asosiy ishi
    audience: str = ""                     # kim bilan gaplashadi
    tone: str = ""                         # ohangi
    persona: str = ""                      # qo'shimcha xulq tavsifi (ixtiyoriy)
    greeting: str = ""                     # birinchi xabar (bo'sh — AI o'zi tuzadi)
    can: list[str] = []                    # nima qila oladi
    cannot: list[str] = []                 # nima qilmaydi (umumiy chegaralarga qo'shimcha)
    collect: list[str] = []                # suhbatda aniqlab oladigan ma'lumotlar
    handoff_when: list[str] = []           # qachon rahbarga uzatadi
    records: list[RecordKind] = []         # nimalarni yozib oladi (lid, buyurtma, bron …)
    keywords: list[str] = []               # yo'naltirish: shu so'zlar bo'lsa — shu rol
    faq: str = ""                          # rolga xos savol-javoblar
    max_turns: int = Field(40, ge=4, le=200)   # shuncha javobdan keyin rahbarga uzatadi

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not SLUG_RE.match(v):
            raise ValueError("slug: 2–40 belgi, kichik lotin harflari, raqam va '-'")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if not v:
                raise ValueError("name bo'sh")
            return v[:80]
        v = {k: str(s).strip()[:80] for k, s in v.items() if k in LANGS and str(s).strip()}
        if "uz" not in v:
            raise ValueError("name.uz kerak")
        return v

    @field_validator("can", "cannot", "collect", "handoff_when", "keywords")
    @classmethod
    def _lines(cls, v: list[str]) -> list[str]:
        out = []
        for s in v:
            s = " ".join(str(s).split())
            if s and s not in out:
                out.append(s[:300])
        return out[:40]

    @field_validator("records")
    @classmethod
    def _records(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    def title(self, lang: str = "uz") -> str:
        if isinstance(self.name, str):
            return self.name
        return self.name.get(lang) or self.name.get("uz", self.slug)

    def public(self) -> dict:
        return self.model_dump()


class RoleError(ValueError):
    pass


def slugify(text: str) -> str:
    tr = str.maketrans({"ʻ": "", "ʼ": "", "'": "", "`": "", "‘": "", "’": "", "ş": "sh", "ç": "ch", "ğ": "g",
                        "ı": "i", "ö": "o", "ü": "u", "ñ": "n"})
    s = text.lower().translate(tr)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:40].strip("-") or "rol"


def parse_role(data: dict | str) -> Role:
    """YAML/JSON matn yoki dict → Role (xato bo'lsa RoleError, tushunarli matn bilan)."""
    if isinstance(data, str):
        try:
            data = yaml.safe_load(data)
        except yaml.YAMLError as e:
            raise RoleError(f"YAML o'qilmadi: {e}") from e
    if not isinstance(data, dict):
        raise RoleError("Rol paketi YAML lug'at (kalit: qiymat) bo'lishi kerak")
    try:
        return Role(**data)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(x) for x in first.get("loc", ()))
        raise RoleError(f"{where}: {first.get('msg')}") from e


def to_yaml(role: Role) -> str:
    return yaml.safe_dump(role.model_dump(), allow_unicode=True, sort_keys=False, width=110)


def load_builtin(base: Path = BUILTIN_DIR) -> dict[str, Role]:
    roles: dict[str, Role] = {}
    for p in sorted(base.glob("*.yaml")):
        r = parse_role(p.read_text(encoding="utf-8"))
        if r.slug != p.stem:
            raise RoleError(f"{p.name}: slug ({r.slug}) fayl nomiga mos emas")
        roles[r.slug] = r
    return roles


_BUILTIN: dict[str, Role] | None = None


def builtin() -> dict[str, Role]:
    global _BUILTIN
    if _BUILTIN is None:
        _BUILTIN = load_builtin()
    return _BUILTIN


ROLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS role_defs (       -- 2.8.0: rahbar o'zgartirgan yoki yaratgan rollar
    slug        TEXT PRIMARY KEY,
    data        TEXT,                        -- Role JSON; NULL — tayyor rol o'zgartirilmagan (faqat holati)
    enabled     INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL
);
"""


class RoleBook:
    """Tayyor rollar + bazadagi o'zgarishlar. Yoqilgan rollargina mijozlarga javob beradi."""

    def __init__(self, db: "DB"):
        self.db = db
        with db.lock:
            db.conn.executescript(ROLE_SCHEMA)

    # ------------------------------------------------------------------ o'qish
    def _rows(self) -> dict[str, dict]:
        return {r["slug"]: dict(r) for r in self.db._q("SELECT slug, data, enabled FROM role_defs")}

    def all(self) -> dict[str, Role]:
        rows = self._rows()
        out: dict[str, Role] = {}
        for slug, r in builtin().items():
            row = rows.get(slug)
            out[slug] = parse_role(json.loads(row["data"])) if row and row["data"] else r
        for slug, row in rows.items():
            if slug not in out and row["data"]:
                try:
                    out[slug] = parse_role(json.loads(row["data"]))
                except RoleError:   # buzilgan yozuv boshqa rollarni to'xtatmasin
                    continue
        return out

    def get(self, slug: str) -> Role | None:
        return self.all().get(slug)

    def enabled_slugs(self) -> list[str]:
        rows = self._rows()
        roles = self.all()
        out = []
        for slug in roles:
            row = rows.get(slug)
            on = bool(row["enabled"]) if row else slug == HR_SLUG   # yangi o'rnatishda faqat HR yoqilgan
            if on:
                out.append(slug)
        return out

    def enabled(self) -> dict[str, Role]:
        roles = self.all()
        return {s: roles[s] for s in self.enabled_slugs()}

    def is_builtin(self, slug: str) -> bool:
        return slug in builtin()

    def is_modified(self, slug: str) -> bool:
        row = self._rows().get(slug)
        return bool(row and row["data"]) and self.is_builtin(slug)

    # ----------------------------------------------------------------- yozish
    def _upsert(self, slug: str, *, data: str | None | bool = False, enabled: bool | None = None) -> None:
        from ..db import now_iso
        row = self._rows().get(slug)
        if enabled is None:
            enabled = bool(row["enabled"]) if row else slug == HR_SLUG
        if data is False:
            data = row["data"] if row else None
        self.db._x("INSERT INTO role_defs (slug, data, enabled, updated_at) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT(slug) DO UPDATE SET data=excluded.data, enabled=excluded.enabled, "
                   "updated_at=excluded.updated_at", (slug, data, int(enabled), now_iso()))

    def save(self, role: Role, *, enable: bool | None = None) -> Role:
        cur = self.all()
        if role.slug not in cur and len(cur) >= MAX_ROLES:
            raise RoleError(f"Rollar soni {MAX_ROLES} tadan oshmasin")
        if role.hr != (role.slug == HR_SLUG):
            raise RoleError("HR oqimi faqat hr-rekruter rolida")
        self._upsert(role.slug, data=role.model_dump_json(), enabled=enable)
        return role

    def set_enabled(self, slug: str, on: bool) -> None:
        if slug not in self.all():
            raise RoleError("Bunday rol yo'q")
        if not on and self.enabled_slugs() == [slug]:
            raise RoleError("Kamida bitta rol yoqilgan bo'lishi kerak")
        self._upsert(slug, enabled=on)

    def copy(self, slug: str, lang: str = "uz") -> Role:
        src = self.get(slug)
        if src is None:
            raise RoleError("Bunday rol yo'q")
        if src.hr:
            raise RoleError("HR rolidan nusxa olinmaydi — HR bitta, u Vakansiyalar orqali sozlanadi")
        new = self.unique_slug(f"{src.slug}-nusxa")
        data = src.model_dump()
        data.update(slug=new, name=f"{src.title(lang)} (nusxa)")
        return self.save(Role(**data), enable=False)

    def unique_slug(self, base: str) -> str:
        base = slugify(base)[:34]
        have = self.all()
        if base not in have:
            return base
        for i in range(2, 1000):
            s = f"{base}-{i}"
            if s not in have:
                return s
        raise RoleError("Rol nomi takrorlanmoqda")

    def delete(self, slug: str) -> str:
        """Yangi rol — o'chiriladi; tayyor rol — asl holiga qaytadi. → 'deleted' | 'reset'."""
        rows = self._rows()
        if slug not in self.all():
            raise RoleError("Bunday rol yo'q")
        if self.is_builtin(slug):
            if slug in rows:
                self._upsert(slug, data=None)
            return "reset"
        if self.enabled_slugs() == [slug]:
            raise RoleError("Kamida bitta rol yoqilgan bo'lishi kerak")
        self.db._x("DELETE FROM role_defs WHERE slug=?", (slug,))
        return "deleted"
