"""Ish stoli rejimi: server orqa fonda, panel o'z oynasida (Windows'da WebView2).

- Ilova ikkinchi marta ochilsa — yangi server ko'tarilmaydi, mavjud panel oynasi ochiladi.
- Oyna yopilsa ham agent ishlashda davom etishi uchun «serve» rejimidan foydalaning (Windows xizmati/avtoyuklash).
- pywebview/WebView2 bo'lmasa — panel odatiy brauzerda ochiladi.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import threading
import time
import urllib.request
import webbrowser

from .settings import get_store

log = logging.getLogger("recruiter.desktop")
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
TITLE = "HR-Agent"


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def _is_ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/auth/state", timeout=2) as r:
            return r.status == 200 and b"setup" in r.read(400)
    except Exception:  # noqa: BLE001
        return False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _run_server(port: int, ready: threading.Event) -> None:
    from .__main__ import serve
    try:
        asyncio.run(serve(HOST, port, started=ready.set))
    except Exception:  # noqa: BLE001
        log.exception("Server to'xtadi")
        ready.set()
    _close_windows()   # server to'xtadi (masalan, yangilanish o'rnatilmoqda) → panel oynasi ham yopiladi


def _close_windows() -> None:
    try:
        import webview
        for w in list(webview.windows):
            w.destroy()
    except Exception:  # noqa: BLE001
        pass


def _open_window(url: str) -> bool:
    try:
        import webview  # pywebview
    except Exception:  # noqa: BLE001
        log.warning("pywebview yo'q — panel brauzerda ochiladi")
        return False
    try:
        webview.create_window(TITLE, url, width=1360, height=860, min_size=(1024, 640), text_select=True)
        webview.start(private_mode=False, storage_path=str(get_store().path.parent / "webview"))
        return True
    except Exception:  # noqa: BLE001
        log.exception("Oyna ochilmadi — brauzerga o'tamiz")
        return False


def main() -> int:
    store = get_store()
    port = int(store.get("_global", "port", DEFAULT_PORT) or DEFAULT_PORT)
    if not _port_free(port):
        if _is_ours(port):                       # ilova allaqachon ishlayapti — faqat oyna
            url = f"http://{HOST}:{port}/"
            if not _open_window(url):
                webbrowser.open(url)
            return 0
        port = _free_port()                       # port boshqa dastur bilan band
    ready = threading.Event()
    t = threading.Thread(target=_run_server, args=(port, ready), name="hr-agent-server", daemon=True)
    t.start()
    ready.wait(60)
    url = f"http://{HOST}:{port}/"
    if _open_window(url):
        return 0                                  # oyna yopildi → dastur tugaydi
    webbrowser.open(url)
    try:                                          # brauzer rejimi: server ishlab turadi
        while t.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    return 0
