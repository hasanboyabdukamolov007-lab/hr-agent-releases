"""Provayderlar uchun umumiy yordamchilar: JSON sxemani soddalashtirish, xabarlarni tekislash."""
from __future__ import annotations

import json
from typing import Any

# JSON Schema'ning ko'p provayder qabul qilmaydigan kalitlari (cheklov sifatida emas, faqat izoh sifatida kerak)
_DROP = {"title", "default", "examples", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
         "minLength", "maxLength", "pattern", "format", "minItems", "maxItems", "uniqueItems", "$schema"}


def inline_schema(schema: dict, *, strict_objects: bool = False) -> dict:
    """Pydantic JSON Schema → $ref'siz oddiy sxema. strict_objects — har bir obyektga additionalProperties=false
    (Anthropic structured output talabi)."""
    defs = schema.get("$defs") or schema.get("definitions") or {}

    def conv(s: Any, depth: int = 0) -> Any:
        if depth > 40 or not isinstance(s, dict):
            return s
        if "$ref" in s:
            ref = str(s["$ref"]).rsplit("/", 1)[-1]
            merged = {**defs.get(ref, {}), **{k: v for k, v in s.items() if k != "$ref"}}
            return conv(merged, depth + 1)
        out: dict[str, Any] = {}
        for k, v in s.items():
            if k in _DROP or k in ("$defs", "definitions"):
                continue
            if k == "properties" and isinstance(v, dict):
                out[k] = {pk: conv(pv, depth + 1) for pk, pv in v.items()}
            elif k in ("items", "additionalProperties") and isinstance(v, dict):
                out[k] = conv(v, depth + 1)
            elif k in ("anyOf", "oneOf", "allOf") and isinstance(v, list):
                out["anyOf" if k == "oneOf" else k] = [conv(x, depth + 1) for x in v]
            else:
                out[k] = v
        if len(out.get("allOf") or []) == 1:            # Pydantic: {"allOf": [{"$ref": ...}], "description": ...}
            out = {**out.pop("allOf")[0], **out}
        if strict_objects and out.get("type") == "object":
            out["additionalProperties"] = False
        return out

    return conv(schema)


def schema_instruction(schema: dict) -> str:
    """Sxemani tizim ko'rsatmasiga qo'shiladigan matn (json_schema rejimi bo'lmagan provayderlar uchun)."""
    return ("\n\nJavobni FAQAT quyidagi JSON sxemaga mos bitta JSON obyekt sifatida qaytaring — oldidan va keyin "
            "hech qanday izoh yoki ``` belgisisiz:\n" + json.dumps(inline_schema(schema), ensure_ascii=False))


def system_note(text: str) -> str:
    return f"<tizim_holati>\n{text}\n</tizim_holati>"


def blocks_of(content: Any) -> list[dict]:
    """Ichki format: content — str yoki bloklar ro'yxati (text / image / document, base64). Doim bloklar qaytaradi."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content.strip() else []
    out = []
    for b in content or []:
        if not isinstance(b, dict):
            b = b.model_dump() if hasattr(b, "model_dump") else {"type": "text", "text": str(b)}
        if b.get("type") == "text" and not str(b.get("text", "")).strip():
            continue
        out.append(b)
    return out


def normalize(messages: list[dict]) -> list[dict]:
    """system rolli xabarlar → foydalanuvchi matni (teg bilan); ketma-ket bir xil rollar birlashtiriladi;
    birinchi xabar doim foydalanuvchidan. Natija: [{"role": "user"|"assistant", "content": [bloklar]}]."""
    out: list[dict] = []
    for m in messages:
        role = "assistant" if m.get("role") == "assistant" else "user"
        if m.get("role") == "system":
            blocks = [{"type": "text", "text": system_note(str(m.get("content", "")))}]
        else:
            blocks = blocks_of(m.get("content"))
        if not blocks:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(Suhbat boshlanishi.)"}]})
    return out


def attachments(messages: list[dict]) -> set[str]:
    """Xabarlarda qanday ilovalar bor: {"image", "document"} — model imkoniyatini tanlash uchun."""
    kinds: set[str] = set()
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            for b in c:
                t = b.get("type") if isinstance(b, dict) else getattr(b, "type", None)
                if t in ("image", "document"):
                    kinds.add(t)
    return kinds


def rough_tokens(system: str, messages: list[dict]) -> int:
    """Narxni oldindan baholash uchun taxminiy kirish tokenlari (≈ 4 belgi = 1 token; rasm ≈ 1500, PDF ≈ 3000)."""
    chars = len(system or "")
    extra = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            chars += len(c)
            continue
        for b in c or []:
            b = b if isinstance(b, dict) else {"type": "text", "text": str(b)}
            if b.get("type") == "text":
                chars += len(str(b.get("text", "")))
            elif b.get("type") == "image":
                extra += 1500
            elif b.get("type") == "document":
                extra += 3000
    return chars // 4 + extra


def needs_from(messages: list[dict]) -> set[str]:
    """Vazifaga kerakli imkoniyatlar: rasm bo'lsa — "vision", PDF bo'lsa — "docs"."""
    return {"vision" if k == "image" else "docs" for k in attachments(messages)}
