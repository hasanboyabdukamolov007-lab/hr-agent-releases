"""3.8.0: Windows'da yordamchi dasturlar (ffmpeg, cloudflared, cscript...) qora oyna ochmasin.

Ilova oynali (.exe --noconsole) bo'lgani uchun har bir konsol dasturi ishga tushganda Windows unga yangi qora
oyna ochadi va u bir lahzada yopiladi. Bu yerda subprocess.Popen ga (asyncio ham shundan foydalanadi)
CREATE_NO_WINDOW bayrog'i standart qilib qo'yiladi. Ataylab alohida jarayon (DETACHED_PROCESS) yoki yangi
konsol (CREATE_NEW_CONSOLE) so'ralgan joylarga tegilmaydi — bu bayroqlar CREATE_NO_WINDOW bilan birga ishlamaydi.
"""
from __future__ import annotations

import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_CONSOLE = 0x00000010
_POSITIONAL_FLAGS = 13           # Popen(args, bufsize, ..., startupinfo, creationflags): 14-o'rindagi argument


def with_hidden_flag(flags: int | None) -> int:
    flags = int(flags or 0)
    if flags & (DETACHED_PROCESS | CREATE_NEW_CONSOLE):
        return flags
    return flags | CREATE_NO_WINDOW


def hide_console_windows(platform: str | None = None, popen=None) -> bool:
    """Bir marta chaqiriladi (ilova ishga tushganda). True — yoqildi (yoki avval yoqilgan)."""
    if (platform or sys.platform) != "win32":
        return False
    cls = popen or subprocess.Popen
    if getattr(cls, "_hra_no_window", False):
        return True
    orig = cls.__init__

    def __init__(self, *args, **kwargs):
        if len(args) <= _POSITIONAL_FLAGS:
            kwargs["creationflags"] = with_hidden_flag(kwargs.get("creationflags"))
        orig(self, *args, **kwargs)

    __init__.__wrapped__ = orig  # type: ignore[attr-defined]
    cls.__init__ = __init__
    cls._hra_no_window = True
    return True
