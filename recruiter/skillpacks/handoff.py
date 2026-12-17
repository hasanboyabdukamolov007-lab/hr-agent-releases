"""Promptni AI ilovalariga uzatish (ChatGPT, Claude, Gemini).

Agent hech narsani o'zi yubormaydi: panel havolani yangi oynada ochadi, prompt
maydonga yozilgan bo'ladi, «Yuborish»ni foydalanuvchi o'zi bosadi. Havolada
prompt qo'yib bo'lmaydigan ilovalar (Gemini) yoki juda uzun promptlar uchun
prompt nusxalanadi va ilova bo'sh ochiladi — foydalanuvchi joylab yuboradi.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

# URL'dagi promptning xavfsiz chegarasi (brauzer va server cheklovlari).
MAX_URL_PROMPT = 6000


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    home: str
    query: str = ""     # "?q=" kabi; bo'sh bo'lsa faqat nusxalash


TARGETS: dict[str, Target] = {
    "chatgpt": Target("chatgpt", "ChatGPT", "https://chatgpt.com/", "https://chatgpt.com/?q="),
    "claude": Target("claude", "Claude", "https://claude.ai/new", "https://claude.ai/new?q="),
    "gemini": Target("gemini", "Gemini", "https://gemini.google.com/app"),
}


def handoff(target: str, prompt: str) -> dict:
    """{"target","name","url","copy"}: copy=True bo'lsa avval promptni nusxalang."""
    t = TARGETS.get(target)
    if t is None:
        raise KeyError(target)
    prompt = (prompt or "").strip()
    if t.query and prompt and len(prompt) <= MAX_URL_PROMPT:
        return {"target": t.id, "name": t.name, "url": t.query + quote(prompt, safe=""), "copy": False}
    return {"target": t.id, "name": t.name, "url": t.home, "copy": bool(prompt)}


def targets() -> list[dict]:
    return [{"id": t.id, "name": t.name, "prefill": bool(t.query)} for t in TARGETS.values()]
