"""24/7 rejim (Windows): Windows bilan birga fonda ishga tushish va ilova ishlab turganda kompyuterni uyquga
ketkizmaslik. Ikkalasi ham panelda (Sozlamalar → Hisobim → «24/7 ishlash») admin tomonidan yoqiladi.

- Avtoyuklash: HKCU\\...\\Run ga "HR-Agent.exe --background" yoziladi (administrator huquqi kerak emas, faqat shu
  Windows foydalanuvchisi uchun). Fon rejimida oyna ochilmaydi — agent ishlaydi, belgi soat yonida (tray) turadi.
- Uyqu: SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) — ekran o'chishi mumkin, lekin tizim uxlamaydi.
  Noutbuk qopqog'i yopilganda Windows sozlamasi ("qopqoq yopilganda: hech narsa qilma") alohida kerak.
Windows bo'lmagan tizimda (masalan, Linux server, `serve` rejimi) bu funksiyalar ishlamaydi — u yerda systemd.
"""
from __future__ import annotations

import logging
import sys
import threading
from typing import Callable

from . import instance
from .settings import get_store

log = logging.getLogger("recruiter.always_on")
GLOBAL = "_global"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = instance.app_name()   # 3.10.0: har o'rnatilgan nusxaning o'z qiymati (HR-Agent-<kod>)
KEEP_AWAKE = "keep_awake"
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

state_flags = {"tray": False, "background": False}   # desktop.py o'rnatadi (panelda ko'rsatish uchun)


def is_windows() -> bool:
    return sys.platform == "win32"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def launch_command() -> str:
    """Windows ishga tushganda bajariladigan buyruq."""
    if frozen():
        return f'"{sys.executable}" --background'
    return f'"{sys.executable}" -m recruiter --background'


# ------------------------------------------------------------------ avtoyuklash (registr)
def _winreg():
    import winreg  # type: ignore[import-not-found]
    return winreg


def autostart_enabled() -> bool:
    if not is_windows():
        return False
    try:
        wr = _winreg()
        with wr.OpenKey(wr.HKEY_CURRENT_USER, RUN_KEY, 0, wr.KEY_READ) as k:
            value, _ = wr.QueryValueEx(k, RUN_VALUE)
            return bool(str(value).strip())
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    if not is_windows():
        raise RuntimeError("not_windows")
    wr = _winreg()
    with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, RUN_KEY, 0, wr.KEY_SET_VALUE) as k:
        if on:
            wr.SetValueEx(k, RUN_VALUE, 0, wr.REG_SZ, launch_command())
        else:
            try:
                wr.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass
    log.info("Windows bilan birga ishga tushish: %s", "yoqildi" if on else "o'chirildi")


# ------------------------------------------------------------------ uyquga ketmaslik
def keep_awake_wanted() -> bool:
    return bool(get_store().get(GLOBAL, KEEP_AWAKE, False))


def set_keep_awake(on: bool) -> None:
    get_store().set(GLOBAL, KEEP_AWAKE, bool(on))
    _wake.set()


_wake = threading.Event()
_thread: threading.Thread | None = None


def _apply(on: bool, setter: Callable[[int], int] | None = None) -> None:
    if setter is None:
        if not is_windows():
            return
        import ctypes
        setter = ctypes.windll.kernel32.SetThreadExecutionState  # type: ignore[attr-defined]
    setter(ES_CONTINUOUS | ES_SYSTEM_REQUIRED if on else ES_CONTINUOUS)


def start_keep_awake_thread() -> None:
    """Holat oqimga bog'liq (Windows qoidasi), shuning uchun alohida doimiy oqim sozlamani kuzatib turadi."""
    global _thread
    if not is_windows() or (_thread and _thread.is_alive()):
        return

    def loop() -> None:
        last = None
        while True:
            try:
                want = keep_awake_wanted()
                if want != last:
                    _apply(want)
                    log.info("Kompyuter uyquga ketmasligi: %s", "yoqildi" if want else "o'chirildi")
                    last = want
            except Exception:  # noqa: BLE001
                log.exception("Uyqu sozlamasi qo'llanmadi")
            _wake.wait(60)
            _wake.clear()
    _thread = threading.Thread(target=loop, name="keep-awake", daemon=True)
    _thread.start()


def state() -> dict:
    return {"supported": is_windows(), "installed": frozen(), "autostart": autostart_enabled(),
            "keep_awake": keep_awake_wanted(), "tray": state_flags["tray"], "background": state_flags["background"]}
