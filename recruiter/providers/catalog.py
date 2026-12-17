"""AI provayderlar va modellar katalogi (3.0).

Har bir provayder — mijozning o'z API kaliti bilan ishlaydi. Kalit sozlamasi (app.db) — `key_setting`, maxfiy
saqlanadi (recruiter/store.py). Narxlar recruiter/pricing.py da ("provayder:model" kalitlari bilan).

Model nomi formati: "provayder:model" (masalan, "openai:gpt-6-luna"). Prefikssiz "gemini-..." — eski sozlamalar
bilan moslik uchun Gemini deb hisoblanadi. "auto" — kaliti bor provayderlar ichidan vazifaga yetadigan eng arzon model.

`verified` — imkoniyatlari (vositalar, JSON, rasm) provayderning rasmiy hujjatida tekshirilgan. "auto" faqat shunday
va narxi ma'lum modellarni tanlaydi; qolganlarini panelda qo'lda tanlash mumkin (ogohlantirish bilan).
"""
from __future__ import annotations

from dataclasses import dataclass

AUTO = "auto"
TIERS = ("lite", "standard", "pro")      # yengil (suhbat) → standart (baholash, reja) → kuchli


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    kind: str                 # gemini | openai (OpenAI'ga mos Chat Completions) | anthropic
    key_url: str              # kalit olinadigan sahifa
    pricing_url: str          # rasmiy narxlar sahifasi
    base_url: str = ""        # openai turidagilar uchun
    json_schema: bool = True  # response_format=json_schema qabul qiladimi (bo'lmasa json_object + sxema matnda)
    note: str = ""            # panelda ko'rsatiladigan qisqa izoh

    @property
    def key_setting(self) -> str:
        return f"{self.id}_api_key"

    @property
    def env(self) -> str:
        return f"{self.id.upper()}_API_KEY"


@dataclass(frozen=True)
class Model:
    provider: str
    name: str
    tier: str                 # lite | standard | pro
    vision: bool = False      # rasm (skrinshot, rezyume surati)
    docs: bool = False        # PDF hujjat to'g'ridan-to'g'ri
    tools: bool = True        # vositalarni chaqirish (function calling)
    verified: bool = True     # imkoniyatlari rasmiy hujjatda tekshirilgan

    @property
    def id(self) -> str:
        return self.name if self.provider == "gemini" else f"{self.provider}:{self.name}"


PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider("gemini", "Google Gemini", "gemini", key_url="https://aistudio.google.com/apikey",
             pricing_url="https://ai.google.dev/gemini-api/docs/pricing",
             note="Ovozli xabarlar, ovozli javob va jonli qo'ng'iroqlar hozircha faqat Gemini orqali ishlaydi."),
    Provider("openai", "OpenAI (ChatGPT)", "openai", base_url="https://api.openai.com/v1",
             key_url="https://platform.openai.com/api-keys",
             pricing_url="https://developers.openai.com/api/docs/pricing"),
    Provider("anthropic", "Anthropic (Claude)", "anthropic", key_url="https://platform.claude.com/settings/keys",
             pricing_url="https://platform.claude.com/docs/en/about-claude/pricing",
             note="API pullik: avval hisobga kredit sotib olinadi."),
    Provider("deepseek", "DeepSeek", "openai", base_url="https://api.deepseek.com",
             key_url="https://platform.deepseek.com/api_keys",
             pricing_url="https://api-docs.deepseek.com/quick_start/pricing", json_schema=False,
             note="Rasm va PDF'ni o'qimaydi."),
    Provider("mistral", "Mistral AI", "openai", base_url="https://api.mistral.ai/v1",
             key_url="https://console.mistral.ai/api-keys",
             pricing_url="https://docs.mistral.ai/inference/pricing"),
    Provider("xai", "xAI (Grok)", "openai", base_url="https://api.x.ai/v1",
             key_url="https://console.x.ai", pricing_url="https://docs.grok.com/developers/models"),
    Provider("groq", "Groq", "openai", base_url="https://api.groq.com/openai/v1",
             key_url="https://console.groq.com/keys", pricing_url="https://console.groq.com/docs/models"),
    Provider("openrouter", "OpenRouter", "openai", base_url="https://openrouter.ai/api/v1",
             key_url="https://openrouter.ai/settings/keys", pricing_url="https://openrouter.ai/models",
             note="Yuzlab modellarga bitta kalit. Narxlar modelga qarab — modelni qo'lda tanlang."),
    Provider("custom", "Boshqa (OpenAI'ga mos manzil)", "openai", key_url="", pricing_url="",
             note="O'z serveringiz yoki boshqa provayder: manzil (base URL) va model nomini kiriting."),
)}

MODELS: tuple[Model, ...] = (
    # Gemini — narxlari pricing.py da (Google)
    Model("gemini", "gemini-3.1-flash-lite", "lite", vision=True, docs=True),
    Model("gemini", "gemini-3.5-flash-lite", "lite", vision=True, docs=True),
    Model("gemini", "gemini-3.8-flash", "standard", vision=True, docs=True),
    # OpenAI — Chat Completions; vositalar faqat reasoning_effort="none" bilan (rasmiy hujjat)
    Model("openai", "gpt-6-luna", "lite", vision=True, docs=True),
    Model("openai", "gpt-6.1-terra", "standard", vision=True, docs=True),
    Model("openai", "gpt-6.2-sol", "pro", vision=True, docs=True),
    # Anthropic
    Model("anthropic", "claude-haiku-5-5", "lite", vision=True, docs=True),
    Model("anthropic", "claude-sonnet-5-5", "standard", vision=True, docs=True),
    Model("anthropic", "claude-opus-5-5", "pro", vision=True, docs=True),
    # DeepSeek — matn, JSON va vositalar
    Model("deepseek", "deepseek-flash", "lite"),
    Model("deepseek", "deepseek-v4-pro", "standard"),
    # Mistral — Large 4: vositalar, structured output, rasm (rasmiy hujjat)
    Model("mistral", "mistral-large-4-0", "standard", vision=True),
    # Imkoniyatlari narx sahifasida ko'rsatilmagan — faqat qo'lda tanlash
    Model("xai", "grok-4.3", "standard", verified=False),
    Model("xai", "grok-4.7", "pro", verified=False),
    Model("groq", "openai/gpt-oss-20b", "lite", verified=False),
    Model("groq", "openai/gpt-oss-120b", "standard", verified=False),
)


def split_model(model_id: str) -> tuple[str, str]:
    """"openai:gpt-6-luna" → ("openai", "gpt-6-luna"); "gemini-3.8-flash" → ("gemini", "gemini-3.8-flash").
    Noma'lum provayder prefiksi xato emas — model nomida ":" bo'lishi mumkin (masalan, OpenRouter)."""
    m = (model_id or "").strip()
    head, sep, rest = m.partition(":")
    if sep and head in PROVIDERS:
        return head, rest
    return "gemini", m


def model_info(model_id: str) -> Model | None:
    prov, name = split_model(model_id)
    return next((m for m in MODELS if m.provider == prov and m.name == name), None)


def tier_rank(tier: str) -> int:
    return TIERS.index(tier) if tier in TIERS else 1
