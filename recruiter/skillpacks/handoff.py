"""Promptni AI ilovalariga uzatish (ChatGPT, Claude, Gemini).

Agent hech narsani o'zi yubormaydi: prompt maydonga yozilgan holda ochiladi,
«Yuborish»/Enter'ni foydalanuvchi o'zi bosadi. Hech qanday tugma avtomatik bosilmaydi.

3.9.2: kompyuterga o'rnatilgan ilova birinchi o'rinda.
- Claude Desktop — rasmiy `claude://claude.ai/new?q=...` havolasi promptni maydonga yozib ochadi
  (Anthropic: «Open Claude Desktop with a link», Windows/macOS/Linux, ~14 000 belgigacha, o'zi yubormaydi).
- ChatGPT ilovasi — rasmiy `codex://threads/new?prompt=...` havolasi (OpenAI: ChatGPT desktop app → Commands,
  «sets the initial composer text, doesn't send»).
- Gemini (Windows ilovasi) — havola orqali prompt berib bo'lmaydi: prompt nusxalanadi, ilova Alt+Space bilan ochiladi.
Ilova topilmasa — brauzer (eski xatti-harakat).

Panel shu kompyuterning o'zida ochilgan bo'lsa (127.0.0.1, tunnel emas), ilovani server ochadi (`os.startfile`) —
WebView2 oynasidan maxsus havola ochish ishonchsiz va brauzerga «yashirin» chiqib ketardi. Internet (tunnel) orqali
kirilganda server hech narsa ochmaydi: panel foydalanuvchining o'z kompyuterida bosiladigan havolalarni ko'rsatadi.
"""
from __future__ import annotations

import os
import sys
import webbrowser
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote

# Brauzer havolasidagi promptning xavfsiz chegarasi (brauzer va server cheklovlari).
MAX_URL_PROMPT = 6000
# Ilova havolasi: Claude Desktop ~14 000 belgidan keyin kesadi; Windows buyruq satri 32 767 belgi.
MAX_APP_PROMPT = 14000
MAX_APP_URL = 30000


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    home: str
    query: str = ""         # "?q=" kabi; bo'sh bo'lsa faqat nusxalash
    app_name: str = ""      # kompyuterdagi ilova nomi
    protocol: str = ""      # Windows'da ro'yxatdan o'tgan havola sxemasi ("claude", "codex")
    app_new: str = ""       # ilovada bo'sh yangi suhbat
    app_query: str = ""     # ilovada prompt yozilgan yangi suhbat
    app_hint: str = ""      # havolasi yo'q ilovani qanday ochish ("alt_space")


TARGETS: dict[str, Target] = {
    "chatgpt": Target("chatgpt", "ChatGPT", "https://chatgpt.com/", "https://chatgpt.com/?q=",
                      app_name="ChatGPT", protocol="codex", app_new="codex://threads/new",
                      app_query="codex://threads/new?prompt="),
    "claude": Target("claude", "Claude", "https://claude.ai/new", "https://claude.ai/new?q=",
                     app_name="Claude", protocol="claude", app_new="claude://claude.ai/new",
                     app_query="claude://claude.ai/new?q="),
    "gemini": Target("gemini", "Gemini", "https://gemini.google.com/app", app_name="Gemini", app_hint="alt_space"),
}


def _web(t: Target, prompt: str) -> tuple[str, bool]:
    if t.query and prompt and len(prompt) <= MAX_URL_PROMPT:
        return t.query + quote(prompt, safe=""), False
    return t.home, bool(prompt)


def _app(t: Target, prompt: str) -> tuple[str, bool]:
    """(havola, nusxalash kerakmi). Havolasi yo'q ilova uchun ("", nusxalash)."""
    if not t.app_query:
        return "", bool(prompt)
    if prompt and len(prompt) <= MAX_APP_PROMPT:
        url = t.app_query + quote(prompt, safe="")
        if len(url) <= MAX_APP_URL:
            return url, False
    return t.app_new, bool(prompt)


def handoff(target: str, prompt: str) -> dict:
    """{"target","name","url","copy","app"}.

    url/copy — brauzer uchun (copy=True bo'lsa avval promptni nusxalang).
    app — kompyuterdagi ilova: {"name","url","copy","hint"}; url bo'sh bo'lsa ilovani havola bilan ochib bo'lmaydi.
    """
    t = TARGETS.get(target)
    if t is None:
        raise KeyError(target)
    prompt = (prompt or "").strip()
    url, copy = _web(t, prompt)
    app_url, app_copy = _app(t, prompt)
    return {"target": t.id, "name": t.name, "url": url, "copy": copy,
            "app": {"name": t.app_name, "url": app_url, "copy": app_copy, "hint": t.app_hint}}


def targets() -> list[dict]:
    return [{"id": t.id, "name": t.name, "prefill": bool(t.query), "app_prefill": bool(t.app_query)}
            for t in TARGETS.values()]


# --------------------------------------------------------------------------- Windows: ilova bormi, ochish
def _assoc_found(proto: str) -> bool:
    """Shell'ning o'zidan so'raydi — oddiy va Microsoft Store (MSIX) ilovalar sxemalarini ham taniydi."""
    import ctypes  # noqa: PLC0415 — faqat Windows
    from ctypes import wintypes  # noqa: PLC0415
    fn = ctypes.windll.shlwapi.AssocQueryStringW
    fn.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
                   ctypes.POINTER(wintypes.DWORD)]
    fn.restype = ctypes.c_long
    assocf_is_protocol = 0x00001000
    # ASSOCSTR_COMMAND=1, ASSOCSTR_DELEGATEEXECUTE=18 (Store ilovalari), ASSOCSTR_APPID=21
    for what in (1, 18, 21):
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if fn(assocf_is_protocol, what, proto, None, buf, ctypes.byref(size)) == 0 and buf.value.strip():
            return True
    return False


def _registry_found(proto: str) -> bool:
    import winreg  # noqa: PLC0415 — faqat Windows
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, proto) as k:
            winreg.QueryValueEx(k, "URL Protocol")
            return True
    except OSError:
        return False


def _detect(proto: str) -> bool | None:
    """True/False — Windows'da topildi/topilmadi; None — aniqlab bo'lmaydi (Windows emas)."""
    if sys.platform != "win32":
        return None
    try:
        if _assoc_found(proto):
            return True
    except Exception:  # noqa: BLE001  (shlwapi chaqiruvi muvaffaqiyatsiz — reyestrga qaraymiz)
        pass
    try:
        return _registry_found(proto)
    except Exception:  # noqa: BLE001
        return None


def _start(url: str) -> None:
    os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606 — faqat TARGETS'dagi rasmiy ilova havolalari


# Testlarda almashtiriladi.
DETECT: Callable[[str], bool | None] = _detect
START: Callable[[str], None] = _start
BROWSER: Callable[[str], object] = webbrowser.open


def installed(target: str) -> bool | None:
    """Kompyuterda shu nishonning ilovasi bormi. Havola sxemasi yo'q ilova (Gemini) yoki Windows emas — None."""
    t = TARGETS[target]
    if not t.protocol:
        return None
    return DETECT(t.protocol)


def _allowed(url: str) -> bool:
    """Faqat o'zimiz tuzgan rasmiy havolalar ochiladi."""
    for t in TARGETS.values():
        for prefix in (t.app_query, t.app_new, t.query, t.home):
            if prefix and (url == prefix or (prefix.endswith("=") and url.startswith(prefix))):
                return True
    return False


def open_on_pc(target: str, prompt: str, where: str = "auto") -> str | None:
    """Panel shu kompyuterda ochilganda: ilovani (yoki brauzerni) server ochadi.

    Qaytaradi: "app" | "browser" | None (hech narsa ochilmadi). Hech narsa yuborilmaydi — Enter foydalanuvchida.
    where: "auto" — ilova bo'lsa ilova, bo'lmasa brauzer; "app" — faqat ilova; "browser" — faqat brauzer.
    """
    h = handoff(target, prompt)
    app_url = h["app"]["url"]
    if where in ("auto", "app") and app_url and _allowed(app_url) and installed(target):
        try:
            START(app_url)
            return "app"
        except OSError:
            pass
    if where in ("auto", "browser") and _allowed(h["url"]):
        try:
            return "browser" if BROWSER(h["url"]) is not False else None
        except Exception:  # noqa: BLE001
            return None
    return None
