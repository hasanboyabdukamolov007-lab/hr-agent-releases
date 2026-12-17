"""AI provayderlar (3.0): Gemini, OpenAI, Anthropic, DeepSeek, Mistral, xAI, Groq, OpenRouter, o'z serveringiz.

- catalog.py — provayderlar va modellar ro'yxati, "provayder:model" nomlari
- openai_compat.py — OpenAI'ga mos Chat Completions (httpx)
- anthropic_backend.py — rasmiy anthropic SDK
- Gemini — recruiter/gemini.py (eski, o'zgarmagan)
- select.py — "auto": kaliti bor provayderlar ichidan vazifaga yetadigan eng arzon model
"""
from __future__ import annotations

from typing import Any, Callable

from .catalog import AUTO, MODELS, PROVIDERS, Model, Provider, model_info, split_model  # noqa: F401


def make_backend(provider_id: str, api_key: str | None, *, record: Callable[..., None] | None = None,
                 key_loader: Callable[[], str | None] | None = None, base_url: str | None = None,
                 rpm: int = 10) -> Any:
    """Provayder uchun backend (has_key / parse / text / run_tools)."""
    prov = PROVIDERS[provider_id]
    if prov.kind == "gemini":
        from ..gemini import GeminiBackend
        return GeminiBackend(api_key, rpm=rpm, record=record, key_loader=key_loader)
    if prov.kind == "anthropic":
        from .anthropic_backend import AnthropicBackend
        return AnthropicBackend(api_key, record=record, key_loader=key_loader)
    from .openai_compat import OpenAICompatBackend
    return OpenAICompatBackend(prov, api_key, base_url=base_url, record=record, key_loader=key_loader)


async def check_key(provider_id: str, key: str, *, base_url: str | None = None) -> dict:
    """Kalitni tekshirish (pul sarflamaydigan so'rov): {ok, code, detail, models}."""
    prov = PROVIDERS[provider_id]
    if prov.kind == "gemini":
        from ..gemini import check_key as gemini_check
        res = await gemini_check(key, ping=False)
        return {k: res.get(k) for k in ("ok", "code", "detail", "models")}
    if prov.kind == "anthropic":
        from .anthropic_backend import check_key as anthropic_check
        return await anthropic_check(key)
    from .openai_compat import check_key as openai_check
    return await openai_check(prov, key, base_url=base_url)
